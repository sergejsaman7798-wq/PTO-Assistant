"""Проверяемые связи строк объёмов с листами и фрагментами проектной документации.

Модуль хранит только явные ссылки на источник. Автоматическое сопоставление
чертежа с объёмом не выполняется; каждая связь требует проверки инженером.
"""
from datetime import datetime

from . import database as db


class DrawingReferenceError(ValueError):
    """Ошибка создания или проверки связи с проектным чертежом."""


FACT_TYPES = {"axis", "elevation", "detail", "sheet", "zone", "manual_note"}
CONFIDENCE_LEVELS = {"low", "medium", "high"}


def _required(value, label):
    result = str(value or "").strip()
    if not result:
        raise DrawingReferenceError(f"Не заполнено обязательное поле: {label}.")
    return result


def ensure_schema():
    """Создаёт таблицу связей без изменения существующих данных."""
    with db.connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS quantity_drawing_references (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            monthly_line_id INTEGER NOT NULL
                REFERENCES quantity_monthly_lines(id) ON DELETE CASCADE,
            drawing_document_id INTEGER NOT NULL
                REFERENCES documents(id) ON DELETE CASCADE,
            drawing_locator TEXT NOT NULL,
            fact_type TEXT NOT NULL
                CHECK(fact_type IN ('axis','elevation','detail','sheet','zone','manual_note')),
            fact_value TEXT NOT NULL,
            evidence TEXT NOT NULL,
            confidence TEXT NOT NULL DEFAULT 'low'
                CHECK(confidence IN ('low','medium','high')),
            status TEXT NOT NULL DEFAULT 'needs_review'
                CHECK(status IN ('needs_review','confirmed','rejected')),
            created_at TEXT NOT NULL,
            reviewed_at TEXT,
            UNIQUE(monthly_line_id, drawing_document_id, drawing_locator, fact_type, fact_value)
        );
        CREATE INDEX IF NOT EXISTS ix_quantity_drawing_refs_line
            ON quantity_drawing_references(monthly_line_id);
        CREATE INDEX IF NOT EXISTS ix_quantity_drawing_refs_document
            ON quantity_drawing_references(drawing_document_id);
        """)
        con.commit()


def create_reference(monthly_line_id, drawing_document_id, drawing_locator,
                     fact_type, fact_value, evidence, confidence="low"):
    """Создаёт неподтверждённую связь объёма с конкретным местом чертежа."""
    ensure_schema()
    locator = _required(drawing_locator, "Лист / место в чертеже")
    value = _required(fact_value, "Ось, отметка или описание привязки")
    proof = _required(evidence, "Фрагмент-основание")
    kind = _required(fact_type, "Тип привязки").casefold()
    level = _required(confidence, "Уровень уверенности").casefold()
    if kind not in FACT_TYPES:
        raise DrawingReferenceError("Недопустимый тип привязки к чертежу.")
    if level not in CONFIDENCE_LEVELS:
        raise DrawingReferenceError("Уровень уверенности должен быть low, medium или high.")

    with db.connect() as con:
        line = con.execute(
            """SELECT c.project_id
               FROM quantity_monthly_lines l
               JOIN quantity_monthly_reports r ON r.id=l.report_id
               JOIN quantity_contracts c ON c.id=r.contract_id
               WHERE l.id=?""",
            (monthly_line_id,),
        ).fetchone()
        if line is None:
            raise DrawingReferenceError("Строка месячного объёма не найдена.")
        drawing = con.execute(
            "SELECT id FROM documents WHERE id=? AND project_id=?",
            (drawing_document_id, line["project_id"]),
        ).fetchone()
        if drawing is None:
            raise DrawingReferenceError(
                "Чертёж должен быть загружен в тот же строительный объект, что и объём."
            )
        try:
            cur = con.execute(
                """INSERT INTO quantity_drawing_references
                   (monthly_line_id, drawing_document_id, drawing_locator,
                    fact_type, fact_value, evidence, confidence, status, created_at)
                   VALUES(?,?,?,?,?,?,?,'needs_review',?)""",
                (monthly_line_id, drawing_document_id, locator, kind, value,
                 proof, level, datetime.now().isoformat(timespec="seconds")),
            )
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise DrawingReferenceError(
                    "Такая привязка к этому месту чертежа уже зарегистрирована."
                ) from exc
            raise
        return cur.lastrowid


def review_reference(reference_id, decision):
    """Подтверждает или отклоняет связь; решение нельзя незаметно перезаписать."""
    ensure_schema()
    choice = str(decision or "").strip().casefold()
    if choice not in {"confirmed", "rejected"}:
        raise DrawingReferenceError("Решение должно быть confirmed или rejected.")
    with db.connect() as con:
        cur = con.execute(
            """UPDATE quantity_drawing_references
               SET status=?, reviewed_at=?
               WHERE id=? AND status='needs_review'""",
            (choice, datetime.now().isoformat(timespec="seconds"), reference_id),
        )
        if cur.rowcount != 1:
            raise DrawingReferenceError(
                "Связь не найдена или уже проверена; повторное изменение запрещено."
            )
    return choice


def list_references(monthly_line_id):
    """Возвращает привязки с именем чертежа и исходным доказательством."""
    ensure_schema()
    with db.connect() as con:
        rows = con.execute(
            """SELECT r.*, d.original_name AS drawing_name
               FROM quantity_drawing_references r
               JOIN documents d ON d.id=r.drawing_document_id
               WHERE r.monthly_line_id=?
               ORDER BY r.id""",
            (monthly_line_id,),
        ).fetchall()
        return [dict(row) for row in rows]
