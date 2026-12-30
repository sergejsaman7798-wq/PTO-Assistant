"""Реестр писем и согласований по строительному объекту.

Письма и ответы хранятся как отдельные записи и не переписывают договор,
позиции объёмов или проектные решения. История переписки и решений добавляется
только новыми строками.
"""
from datetime import date, datetime
import re
import sqlite3

from . import database as db


class CorrespondenceError(Exception):
    """Ошибка данных или операции с реестром писем и согласований."""


STATUSES = (
    "draft", "sent", "awaiting_response", "approved",
    "approved_with_conditions", "rejected", "withdrawn",
)
KINDS = ("extension", "material_substitution", "other")
DIRECTIONS = ("outgoing", "incoming", "internal")

# Допустимые переходы: статус согласования движется только вперёд.
# Из draft допускаются внутреннее решение и завершение/отзыв без отправки.
STATUS_TRANSITIONS = {
    "draft": {"sent", "approved", "approved_with_conditions", "rejected", "withdrawn"},
    "sent": {"awaiting_response", "approved", "approved_with_conditions", "rejected", "withdrawn"},
    "awaiting_response": {"approved", "approved_with_conditions", "rejected", "withdrawn"},
    "approved_with_conditions": {"approved"},
    "approved": set(),
    "rejected": set(),
    "withdrawn": set(),
}


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _required(value, label):
    result = str(value or "").strip()
    if not result:
        raise CorrespondenceError(f"Не заполнено обязательное поле: {label}.")
    return result


def _optional_date(value, label):
    result = str(value or "").strip()
    if not result:
        return None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", result):
        raise CorrespondenceError(f"{label}: используй формат ГГГГ-ММ-ДД.")
    try:
        date.fromisoformat(result)
    except ValueError as exc:
        raise CorrespondenceError(f"{label}: используй формат ГГГГ-ММ-ДД.") from exc
    return result


def ensure_schema():
    """Безопасно создаёт таблицы реестра, не изменяя существующие записи."""
    with db.connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS project_correspondence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            contract_id INTEGER REFERENCES quantity_contracts(id) ON DELETE SET NULL,
            contract_item_id INTEGER REFERENCES quantity_contract_items(id) ON DELETE SET NULL,
            kind TEXT NOT NULL CHECK(kind IN ('extension','material_substitution','other')),
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK(status IN ('draft','sent','awaiting_response','approved',
                                 'approved_with_conditions','rejected','withdrawn')),
            requested_deadline TEXT,
            approved_deadline TEXT,
            original_material TEXT NOT NULL DEFAULT '',
            proposed_material TEXT NOT NULL DEFAULT '',
            approved_material TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS correspondence_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            correspondence_id INTEGER NOT NULL
                REFERENCES project_correspondence(id) ON DELETE CASCADE,
            direction TEXT NOT NULL CHECK(direction IN ('outgoing','incoming','internal')),
            document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
            document_number TEXT NOT NULL DEFAULT '',
            document_date TEXT,
            sender TEXT NOT NULL DEFAULT '',
            recipient TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS correspondence_status_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            correspondence_id INTEGER NOT NULL
                REFERENCES project_correspondence(id) ON DELETE CASCADE,
            old_status TEXT NOT NULL,
            new_status TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_project_correspondence_project
            ON project_correspondence(project_id, status);
        CREATE INDEX IF NOT EXISTS ix_correspondence_entries_parent
            ON correspondence_entries(correspondence_id, created_at);
        """)
        con.commit()


def create_correspondence(project_id, kind, title, contract_id=None,
                          contract_item_id=None, requested_deadline=None,
                          original_material="", proposed_material="", reason=""):
    ensure_schema()
    if kind not in KINDS:
        raise CorrespondenceError("Неизвестный вид согласования.")
    title_value = _required(title, "Тема письма / согласования")
    deadline = _optional_date(requested_deadline, "Запрашиваемый срок")
    with db.connect() as con:
        if con.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone() is None:
            raise CorrespondenceError("Строительный объект не найден.")
        if contract_id is not None:
            contract = con.execute(
                "SELECT project_id FROM quantity_contracts WHERE id=?", (contract_id,)
            ).fetchone()
            if contract is None or contract["project_id"] != project_id:
                raise CorrespondenceError("Договор не относится к выбранному объекту.")
        if contract_item_id is not None:
            item = con.execute(
                """SELECT i.contract_id, c.project_id
                   FROM quantity_contract_items i
                   JOIN quantity_contracts c ON c.id=i.contract_id
                   WHERE i.id=?""", (contract_item_id,)
            ).fetchone()
            if item is None or item["project_id"] != project_id:
                raise CorrespondenceError("Позиция договора не относится к выбранному объекту.")
            if contract_id is not None and item["contract_id"] != contract_id:
                raise CorrespondenceError("Позиция относится к другому договору.")
            contract_id = item["contract_id"]
        if kind == "extension" and deadline is None:
            raise CorrespondenceError("Для запроса продления укажи запрашиваемую дату.")
        if kind == "material_substitution":
            _required(original_material, "Материал по РД")
            _required(proposed_material, "Предлагаемый материал")
        stamp = _now()
        cur = con.execute(
            """INSERT INTO project_correspondence
               (project_id,contract_id,contract_item_id,kind,title,status,
                requested_deadline,original_material,proposed_material,reason,
                created_at,updated_at)
               VALUES(?,?,?,?,?,'draft',?,?,?,?,?,?)""",
            (project_id, contract_id, contract_item_id, kind, title_value, deadline,
             str(original_material or "").strip(), str(proposed_material or "").strip(),
             str(reason or "").strip(), stamp, stamp),
        )
        return cur.lastrowid


def add_entry(correspondence_id, direction, summary, document_id=None,
              document_number="", document_date=None, sender="", recipient=""):
    ensure_schema()
    if direction not in DIRECTIONS:
        raise CorrespondenceError("Неизвестное направление переписки.")
    summary_value = _required(summary, "Содержание / краткое описание переписки")
    date_value = _optional_date(document_date, "Дата письма")
    with db.connect() as con:
        parent = con.execute(
            "SELECT project_id FROM project_correspondence WHERE id=?",
            (correspondence_id,),
        ).fetchone()
        if parent is None:
            raise CorrespondenceError("Запись согласования не найдена.")
        if document_id is not None:
            document = con.execute(
                "SELECT id FROM documents WHERE id=? AND project_id=?",
                (document_id, parent["project_id"]),
            ).fetchone()
            if document is None:
                raise CorrespondenceError("Документ не относится к выбранному объекту.")
        cur = con.execute(
            """INSERT INTO correspondence_entries
               (correspondence_id,direction,document_id,document_number,document_date,
                sender,recipient,summary,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (correspondence_id, direction, document_id,
             str(document_number or "").strip(), date_value,
             str(sender or "").strip(), str(recipient or "").strip(),
             summary_value, _now()),
        )
        con.execute(
            "UPDATE project_correspondence SET updated_at=? WHERE id=?",
            (_now(), correspondence_id),
        )
        return cur.lastrowid


def set_status(correspondence_id, new_status, note="",
               approved_deadline=None, approved_material=None):
    ensure_schema()
    if new_status not in STATUSES:
        raise CorrespondenceError("Неизвестный статус согласования.")
    deadline = _optional_date(approved_deadline, "Согласованный срок")
    with db.connect() as con:
        row = con.execute(
            "SELECT * FROM project_correspondence WHERE id=?", (correspondence_id,)
        ).fetchone()
        if row is None:
            raise CorrespondenceError("Запись согласования не найдена.")
        if row["status"] in ("approved", "rejected", "withdrawn"):
            raise CorrespondenceError(
                "Завершённое согласование нельзя переоткрыть или изменить; "
                "для нового решения создай отдельную запись."
            )
        if row["status"] == "approved_with_conditions" and new_status != "approved":
            raise CorrespondenceError(
                "Согласование с условиями можно только окончательно подтвердить; "
                "для другого решения создай отдельную запись."
            )
        if row["status"] == new_status:
            raise CorrespondenceError("Этот статус уже установлен.")
        if new_status not in STATUS_TRANSITIONS[row["status"]]:
            raise CorrespondenceError(
                "Недопустимый переход статуса: согласование нельзя вернуть на предыдущий этап. "
                "Проверь текущий статус или создай отдельную запись."
            )
        if new_status not in ("approved", "approved_with_conditions"):
            if deadline is not None or (
                approved_material is not None and str(approved_material).strip()
            ):
                raise CorrespondenceError(
                    "Согласованные срок и материал можно записывать только при фиксации "
                    "подтверждённого решения."
                )
        if row["kind"] == "extension" and new_status in ("approved", "approved_with_conditions"):
            if deadline is None and not row["approved_deadline"]:
                raise CorrespondenceError("Для согласованного продления укажи подтверждённую дату.")
        if row["kind"] == "material_substitution" and new_status in ("approved", "approved_with_conditions"):
            if not str(approved_material or row["approved_material"] or "").strip():
                raise CorrespondenceError("Укажи материал, фактически согласованный к применению.")
        if new_status in ("approved", "approved_with_conditions") and not str(note or "").strip():
            raise CorrespondenceError(
                "Для подтверждения решения укажи документальное или внутреннее основание "
                "в комментарии к истории согласования."
            )
        stamp = _now()
        con.execute(
            """UPDATE project_correspondence
               SET status=?, approved_deadline=COALESCE(?,approved_deadline),
                   approved_material=COALESCE(?,approved_material), updated_at=?
               WHERE id=?""",
            (new_status, deadline,
             (str(approved_material).strip() or None) if approved_material is not None else None,
             stamp, correspondence_id),
        )
        con.execute(
            """INSERT INTO correspondence_status_history
               (correspondence_id,old_status,new_status,note,created_at)
               VALUES(?,?,?,?,?)""",
            (correspondence_id, row["status"], new_status,
             str(note or "").strip(), stamp),
        )


def list_correspondence(project_id):
    ensure_schema()
    with db.connect() as con:
        return con.execute(
            """SELECT x.*, c.contract_number,
                      i.item_code, i.description AS item_description
               FROM project_correspondence x
               LEFT JOIN quantity_contracts c ON c.id=x.contract_id
               LEFT JOIN quantity_contract_items i ON i.id=x.contract_item_id
               WHERE x.project_id=? ORDER BY x.updated_at DESC, x.id DESC""",
            (project_id,),
        ).fetchall()


def get_correspondence(correspondence_id):
    ensure_schema()
    with db.connect() as con:
        record = con.execute(
            """SELECT x.*, c.contract_number,
                      i.item_code, i.description AS item_description
               FROM project_correspondence x
               LEFT JOIN quantity_contracts c ON c.id=x.contract_id
               LEFT JOIN quantity_contract_items i ON i.id=x.contract_item_id
               WHERE x.id=?""", (correspondence_id,)
        ).fetchone()
        if record is None:
            raise CorrespondenceError("Запись согласования не найдена.")
        entries = con.execute(
            "SELECT * FROM correspondence_entries WHERE correspondence_id=? ORDER BY id",
            (correspondence_id,),
        ).fetchall()
        history = con.execute(
            """SELECT * FROM correspondence_status_history
               WHERE correspondence_id=? ORDER BY id""", (correspondence_id,)
        ).fetchall()
        return {"record": record, "entries": entries, "history": history}
