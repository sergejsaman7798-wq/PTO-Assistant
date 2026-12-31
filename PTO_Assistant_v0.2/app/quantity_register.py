"""Структурированный реестр договорных и ежемесячных объёмов.

Все количества хранятся десятичными строками, а не float. В накопительный
итог попадают только строки утверждённых отчётов. Каждая строка обязана
содержать ссылку на исходный документ и место в нём.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation, localcontext
import unicodedata
import re
import sqlite3

from . import database as db


class QuantityRegisterError(Exception):
    """Ошибка данных или операции с реестром объёмов."""


class DuplicateQuantityLineError(QuantityRegisterError):
    """Такая строка источника уже добавлена в месячный отчёт."""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _decimal_text(number):
    """Форматирует Decimal без округления контекстом по умолчанию."""
    result = format(number, "f")
    if "." in result:
        result = result.rstrip("0").rstrip(".")
    return result or "0"


def _quantity(value, field_name="Количество"):
    raw = str(value or "").strip()
    # Accept only ordinary decimal notation. Decimal() also accepts exponent
    # notation and underscores, which are too easy to enter accidentally in
    # construction quantities and are not accepted by the document parsers.
    if not re.fullmatch(r"[+-]?[0-9]+(?:[.,][0-9]+)?", raw):
        raise QuantityRegisterError(f"{field_name}: укажи корректное число.")
    try:
        number = Decimal(raw.replace(",", "."))
    except (InvalidOperation, ValueError, TypeError):
        raise QuantityRegisterError(f"{field_name}: укажи корректное число.")
    if not number.is_finite() or number <= 0:
        raise QuantityRegisterError(f"{field_name}: значение должно быть больше нуля.")
    return _decimal_text(number)


def _required(value, label):
    result = str(value or "").strip()
    if not result:
        raise QuantityRegisterError(f"Не заполнено обязательное поле: {label}.")
    return result


def ensure_schema():
    """Создаёт таблицы модуля без изменения или удаления старых данных."""
    with db.connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS quantity_contracts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            contract_number TEXT NOT NULL,
            title TEXT NOT NULL,
            source_document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            UNIQUE(project_id, contract_number)
        );
        CREATE TABLE IF NOT EXISTS quantity_contract_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contract_id INTEGER NOT NULL REFERENCES quantity_contracts(id) ON DELETE CASCADE,
            item_code TEXT NOT NULL,
            description TEXT NOT NULL,
            unit TEXT NOT NULL,
            contract_quantity TEXT NOT NULL,
            source_document_id INTEGER NOT NULL REFERENCES documents(id),
            source_locator TEXT NOT NULL,
            evidence TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(contract_id, item_code)
        );
        CREATE TABLE IF NOT EXISTS quantity_monthly_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contract_id INTEGER NOT NULL REFERENCES quantity_contracts(id) ON DELETE CASCADE,
            period TEXT NOT NULL,
            report_number TEXT NOT NULL,
            source_document_id INTEGER NOT NULL REFERENCES documents(id),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK(status IN ('draft','approved','rejected')),
            created_at TEXT NOT NULL,
            approved_at TEXT,
            UNIQUE(contract_id, report_number)
        );
        CREATE TABLE IF NOT EXISTS quantity_monthly_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_id INTEGER NOT NULL REFERENCES quantity_monthly_reports(id) ON DELETE CASCADE,
            contract_item_id INTEGER NOT NULL REFERENCES quantity_contract_items(id),
            quantity TEXT NOT NULL,
            source_document_id INTEGER NOT NULL REFERENCES documents(id),
            source_locator TEXT NOT NULL,
            evidence TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(report_id, contract_item_id, source_document_id, source_locator)
        );
        CREATE INDEX IF NOT EXISTS ix_quantity_contract_items_contract
            ON quantity_contract_items(contract_id);
        CREATE INDEX IF NOT EXISTS ix_quantity_reports_contract_status
            ON quantity_monthly_reports(contract_id, status);
        CREATE INDEX IF NOT EXISTS ix_quantity_lines_report
            ON quantity_monthly_lines(report_id);
        """)
        con.commit()


def _document_belongs_to_project(con, document_id, project_id, label):
    row = con.execute(
        "SELECT id FROM documents WHERE id=? AND project_id=?",
        (document_id, project_id),
    ).fetchone()
    if row is None:
        raise QuantityRegisterError(
            f"{label}: документ не найден в выбранном строительном объекте."
        )


def create_contract(project_id, contract_number, title, source_document_id=None):
    ensure_schema()
    number = _required(contract_number, "Номер договора")
    name = _required(title, "Наименование договора")
    with db.connect() as con:
        project = con.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone()
        if project is None:
            raise QuantityRegisterError("Строительный объект не найден.")
        if source_document_id is not None:
            _document_belongs_to_project(con, source_document_id, project_id, "Договор")
        try:
            cur = con.execute(
                """INSERT INTO quantity_contracts
                   (project_id, contract_number, title, source_document_id, created_at)
                   VALUES(?,?,?,?,?)""",
                (project_id, number, name, source_document_id, _now()),
            )
        except sqlite3.IntegrityError as exc:
            raise QuantityRegisterError(
                "Договор с таким номером уже зарегистрирован в этом объекте."
            ) from exc
        return cur.lastrowid



def update_contract(contract_id, contract_number, title, source_document_id=None):
    """Редактирует реквизиты договора, не меняя его ID и связанные отчёты."""
    ensure_schema()
    number = _required(contract_number, "Номер договора")
    name = _required(title, "Наименование договора")
    with db.connect() as con:
        contract = con.execute(
            "SELECT project_id FROM quantity_contracts WHERE id=?", (contract_id,)
        ).fetchone()
        if contract is None:
            raise QuantityRegisterError("Договор не найден.")
        if source_document_id is not None:
            _document_belongs_to_project(
                con, source_document_id, contract["project_id"], "Договор"
            )
        try:
            cur = con.execute(
                """UPDATE quantity_contracts
                   SET contract_number=?, title=?, source_document_id=?
                   WHERE id=?""",
                (number, name, source_document_id, contract_id),
            )
        except sqlite3.IntegrityError as exc:
            raise QuantityRegisterError(
                "Другой договор с таким номером уже зарегистрирован в этом объекте."
            ) from exc
        if cur.rowcount != 1:
            raise QuantityRegisterError("Не удалось обновить договор.")


def _add_contract_item_in_connection(con, contract_id, item_code, description,
                                      unit, contract_quantity, source_document_id,
                                      source_locator, evidence):
    code = _required(item_code, "Шифр позиции")
    name = _required(description, "Наименование позиции")
    measure = _required(unit, "Единица измерения")
    amount = _quantity(contract_quantity, "Договорное количество")
    locator = _required(source_locator, "Место в исходном документе")
    proof = _required(evidence, "Фрагмент-основание")
    contract = con.execute(
        "SELECT project_id FROM quantity_contracts WHERE id=?", (contract_id,)
    ).fetchone()
    if contract is None:
        raise QuantityRegisterError("Договор не найден.")
    _document_belongs_to_project(
        con, source_document_id, contract["project_id"], "Источник договорной позиции"
    )
    # Normalize Unicode compatibility forms and whitespace for code identity.
    # Preserve case: engineering codes may be case-sensitive.
    code_key = " ".join(unicodedata.normalize("NFKC", code).split())
    existing_codes = con.execute(
        "SELECT item_code FROM quantity_contract_items WHERE contract_id=?",
        (contract_id,),
    ).fetchall()
    if any(
        " ".join(unicodedata.normalize("NFKC", str(row["item_code"])).split()) == code_key
        for row in existing_codes
    ):
        raise QuantityRegisterError(
            "Позиция с таким шифром уже есть в этом договоре "
            "(с учётом Unicode-форм и пробелов)."
        )
    try:
        cur = con.execute(
            """INSERT INTO quantity_contract_items
               (contract_id,item_code,description,unit,contract_quantity,
                source_document_id,source_locator,evidence,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (contract_id, code, name, measure, amount, source_document_id,
             locator, proof, _now()),
        )
    except sqlite3.IntegrityError as exc:
        raise QuantityRegisterError(
            "Позиция с таким шифром уже есть в этом договоре."
        ) from exc
    return cur.lastrowid


def add_contract_item(contract_id, item_code, description, unit, contract_quantity,
                      source_document_id, source_locator, evidence):
    ensure_schema()
    with db.connect() as con:
        return _add_contract_item_in_connection(
            con, contract_id, item_code, description, unit, contract_quantity,
            source_document_id, source_locator, evidence,
        )



def update_contract_item(item_id, item_code, description, unit, contract_quantity,
                         source_document_id, source_locator, evidence):
    """Редактирует позицию только до появления любых строк месячного учёта."""
    ensure_schema()
    code = _required(item_code, "Шифр позиции")
    name = _required(description, "Наименование позиции")
    measure = _required(unit, "Единица измерения")
    amount = _quantity(contract_quantity, "Договорное количество")
    locator = _required(source_locator, "Место в исходном документе")
    proof = _required(evidence, "Фрагмент-основание")
    with db.connect() as con:
        item = con.execute(
            """SELECT i.contract_id, c.project_id
               FROM quantity_contract_items i
               JOIN quantity_contracts c ON c.id=i.contract_id
               WHERE i.id=?""",
            (item_id,),
        ).fetchone()
        if item is None:
            raise QuantityRegisterError("Позиция договора не найдена.")
        linked = con.execute(
            "SELECT 1 FROM quantity_monthly_lines WHERE contract_item_id=? LIMIT 1",
            (item_id,),
        ).fetchone()
        if linked is not None:
            raise QuantityRegisterError(
                "Позиция уже использована в месячном учёте и защищена от перезаписи. "
                "Исторические объёмы и утверждённые отчёты не изменены. "
                "Для изменения такой позиции нужна отдельная процедура ревизии с историей."
            )
        _document_belongs_to_project(
            con, source_document_id, item["project_id"], "Источник договорной позиции"
        )
        code_key = " ".join(unicodedata.normalize("NFKC", code).split())
        existing_codes = con.execute(
            """SELECT id, item_code FROM quantity_contract_items
               WHERE contract_id=? AND id<>?""",
            (item["contract_id"], item_id),
        ).fetchall()
        if any(
            " ".join(unicodedata.normalize("NFKC", str(row["item_code"])).split()) == code_key
            for row in existing_codes
        ):
            raise QuantityRegisterError(
                "Позиция с таким шифром уже есть в этом договоре "
                "(с учётом Unicode-форм и пробелов)."
            )
        try:
            cur = con.execute(
                """UPDATE quantity_contract_items
                   SET item_code=?, description=?, unit=?, contract_quantity=?,
                       source_document_id=?, source_locator=?, evidence=?
                   WHERE id=?""",
                (code, name, measure, amount, source_document_id, locator, proof, item_id),
            )
        except sqlite3.IntegrityError as exc:
            raise QuantityRegisterError(
                "Позиция с таким шифром уже есть в этом договоре."
            ) from exc
        if cur.rowcount != 1:
            raise QuantityRegisterError("Не удалось обновить позицию договора.")


def add_contract_items(contract_id, items):
    """Добавляет пакет договорных позиций одной транзакцией или откатывает его целиком."""
    ensure_schema()
    batch = list(items or [])
    if not batch:
        raise QuantityRegisterError("Не выбраны позиции для импорта.")
    inserted = []
    with db.connect() as con:
        for item in batch:
            inserted.append(_add_contract_item_in_connection(
                con, contract_id, item["item_code"], item["description"],
                item["unit"], item["contract_quantity"],
                item["source_document_id"], item["source_locator"],
                item["evidence"],
            ))
    return inserted


def create_monthly_report(contract_id, period, report_number, source_document_id):
    ensure_schema()
    period_value = _required(period, "Отчётный месяц")
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", period_value):
        raise QuantityRegisterError("Месяц укажи в формате ГГГГ-ММ, например 2026-03.")
    number = _required(report_number, "Номер КС-2 / отчёта")
    number_key = " ".join(unicodedata.normalize("NFKC", number).split())
    with db.connect() as con:
        contract = con.execute(
            "SELECT project_id FROM quantity_contracts WHERE id=?", (contract_id,)
        ).fetchone()
        if contract is None:
            raise QuantityRegisterError("Договор не найден.")
        existing_numbers = con.execute(
            "SELECT report_number FROM quantity_monthly_reports WHERE contract_id=?",
            (contract_id,),
        ).fetchall()
        if any(
            " ".join(unicodedata.normalize("NFKC", row["report_number"]).split()) == number_key
            for row in existing_numbers
        ):
            raise QuantityRegisterError(
                "Отчёт с таким номером уже зарегистрирован по этому договору "
                "(с учётом пробелов и Unicode-форм)."
            )
        _document_belongs_to_project(
            con, source_document_id, contract["project_id"], "Месячный отчёт"
        )
        try:
            cur = con.execute(
                """INSERT INTO quantity_monthly_reports
                   (contract_id,period,report_number,source_document_id,status,created_at)
                   VALUES(?,?,?,?, 'draft', ?)""",
                (contract_id, period_value, number, source_document_id, _now()),
            )
        except sqlite3.IntegrityError as exc:
            raise QuantityRegisterError(
                "Отчёт с таким номером уже зарегистрирован по этому договору."
            ) from exc
        return cur.lastrowid


def _add_monthly_line_in_connection(con, report_id, contract_item_id, quantity,
                                   source_document_id, source_locator, evidence, source_unit):
    amount = _quantity(quantity, "Месячный объём")
    locator = _required(source_locator, "Место в КС-2 / исходном документе")
    proof = _required(evidence, "Фрагмент-основание")
    source_measure = _required(source_unit, "Единица измерения КС-2")
    report = con.execute(
        """SELECT r.status, r.source_document_id, r.contract_id, c.project_id
           FROM quantity_monthly_reports r
           JOIN quantity_contracts c ON c.id=r.contract_id
           WHERE r.id=?""",
        (report_id,),
    ).fetchone()
    if report is None:
        raise QuantityRegisterError("Месячный отчёт не найден.")
    if report["status"] != "draft":
        raise QuantityRegisterError("Изменять можно только черновик месячного отчёта.")
    item = con.execute(
        "SELECT contract_id, unit FROM quantity_contract_items WHERE id=?",
        (contract_item_id,),
    ).fetchone()
    if item is None:
        raise QuantityRegisterError("Позиция договора не найдена.")
    if item["contract_id"] != report["contract_id"]:
        raise QuantityRegisterError(
            "Нельзя привязать объём к позиции другого договора."
        )
    source_unit_key = " ".join(unicodedata.normalize("NFKC", source_measure).casefold().split())
    contract_unit_key = " ".join(unicodedata.normalize("NFKC", str(item["unit"])).casefold().split())
    if source_unit_key != contract_unit_key:
        raise QuantityRegisterError(
            "Единица измерения КС-2 не совпадает с единицей договорной позиции. "
            "Проверь позицию и единицу вручную; автоматическое преобразование запрещено."
        )
    if source_document_id != report["source_document_id"]:
        raise QuantityRegisterError(
            "Источник строки не совпадает с документом, указанным в месячном отчёте."
        )
    _document_belongs_to_project(
        con, source_document_id, report["project_id"], "Источник месячного объёма"
    )
    # Normalize Unicode compatibility forms, case and whitespace so visually
    # equivalent references cannot bypass duplicate-source protection.
    # Preserve the engineer-entered locator for display and traceability.
    locator_key = " ".join(unicodedata.normalize("NFKC", locator).casefold().split())
    existing_locators = con.execute(
        """SELECT l.source_locator
           FROM quantity_monthly_lines l
           JOIN quantity_monthly_reports r ON r.id=l.report_id
           WHERE r.contract_id=? AND l.source_document_id=?
             AND r.status IN ('draft', 'approved')""",
        (report["contract_id"], source_document_id),
    ).fetchall()
    duplicate = any(
        " ".join(
            unicodedata.normalize("NFKC", str(row["source_locator"])).casefold().split()
        ) == locator_key
        for row in existing_locators
    )
    if duplicate:
        raise DuplicateQuantityLineError(
            "Эта позиция из этого места исходного документа уже учтена по договору."
        )
    try:
        cur = con.execute(
            """INSERT INTO quantity_monthly_lines
               (report_id,contract_item_id,quantity,source_document_id,
                source_locator,evidence,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (report_id, contract_item_id, amount, source_document_id,
             locator, proof, _now()),
        )
    except sqlite3.IntegrityError as exc:
        raise DuplicateQuantityLineError(
            "Эта позиция из этого же места исходного документа уже добавлена в отчёт."
        ) from exc
    return cur.lastrowid


def add_monthly_line(report_id, contract_item_id, quantity, source_document_id,
                     source_locator, evidence, source_unit):
    ensure_schema()
    with db.connect() as con:
        return _add_monthly_line_in_connection(
            con, report_id, contract_item_id, quantity, source_document_id,
            source_locator, evidence, source_unit,
        )


def add_monthly_lines(report_id, lines):
    """Добавляет пакет строк одной транзакцией: ошибка отменяет весь пакет."""
    ensure_schema()
    batch = list(lines or [])
    if not batch:
        raise QuantityRegisterError("Не выбраны строки для импорта.")
    inserted = []
    with db.connect() as con:
        for line in batch:
            inserted.append(_add_monthly_line_in_connection(
                con, report_id, line["contract_item_id"], line["quantity"],
                line["source_document_id"], line["source_locator"],
                line["evidence"], line["source_unit"],
            ))
    return inserted

def approve_monthly_report(report_id):
    """Подтверждает отчёт; в накопительный итог попадут его строки целиком."""
    ensure_schema()

    # Read and close the database connection before document verification.
    # Legacy verification may need to persist a newly established hash baseline.
    with db.connect() as con:
        report = con.execute(
            "SELECT status, source_document_id FROM quantity_monthly_reports WHERE id=?",
            (report_id,),
        ).fetchone()
        if report is None:
            raise QuantityRegisterError("Месячный отчёт не найден.")
        if report["status"] != "draft":
            raise QuantityRegisterError("Подтвердить можно только черновик отчёта.")
        count = con.execute(
            "SELECT COUNT(*) FROM quantity_monthly_lines WHERE report_id=?",
            (report_id,),
        ).fetchone()[0]
        if count == 0:
            raise QuantityRegisterError("Нельзя подтвердить пустой отчёт без строк объёмов.")
        source_document_id = report["source_document_id"]

    # Recheck the bound source at the approval boundary. It may have been
    # changed or removed after rows were imported or entered manually.
    # This verifies file presence/hash/size only; scanned or unsupported
    # formats do not need to be text-extracted to approve a reviewed report.
    from . import document_processing
    try:
        document_processing.verify_stored_document(source_document_id)
    except document_processing.DocumentProcessingError as exc:
        raise QuantityRegisterError(
            "Нельзя утвердить отчёт: исходный файл КС-2 не прошёл проверку "
            "целостности. Исправь или восстанови исходный документ и повтори "
            "проверку.\n" + str(exc)
        ) from exc

    # Recheck state after the filesystem operation so a concurrent UI action
    # cannot approve an already rejected or otherwise changed report.
    with db.connect() as con:
        current = con.execute(
            "SELECT status, source_document_id FROM quantity_monthly_reports WHERE id=?",
            (report_id,),
        ).fetchone()
        if current is None or current["status"] != "draft":
            raise QuantityRegisterError(
                "Статус отчёта изменился во время проверки. Обнови реестр и повтори операцию."
            )
        if current["source_document_id"] != source_document_id:
            raise QuantityRegisterError(
                "Исходный документ отчёта изменился во время проверки. Обнови реестр."
            )
        count = con.execute(
            "SELECT COUNT(*) FROM quantity_monthly_lines WHERE report_id=?",
            (report_id,),
        ).fetchone()[0]
        if count == 0:
            raise QuantityRegisterError("Нельзя подтвердить пустой отчёт без строк объёмов.")
        con.execute(
            "UPDATE quantity_monthly_reports SET status='approved', approved_at=? WHERE id=?",
            (_now(), report_id),
        )


def reject_monthly_report(report_id):
    """Помечает черновик отклонённым; его объёмы не участвуют в накопительном итоге."""
    ensure_schema()
    with db.connect() as con:
        cur = con.execute(
            "UPDATE quantity_monthly_reports SET status='rejected' "
            "WHERE id=? AND status='draft'",
            (report_id,),
        )
        if cur.rowcount != 1:
            raise QuantityRegisterError(
                "Отклонить можно только существующий черновик месячного отчёта."
            )


def get_contract_register(contract_id):
    """Возвращает позиции договора с утверждённым, черновым и остаточным объёмом."""
    ensure_schema()
    with db.connect() as con:
        contract = con.execute(
            "SELECT * FROM quantity_contracts WHERE id=?", (contract_id,)
        ).fetchone()
        if contract is None:
            raise QuantityRegisterError("Договор не найден.")
        items = con.execute(
            """SELECT * FROM quantity_contract_items
               WHERE contract_id=? ORDER BY id""",
            (contract_id,),
        ).fetchall()
        reports = con.execute(
            """SELECT id,period,report_number,status,source_document_id
               FROM quantity_monthly_reports WHERE contract_id=?
               ORDER BY period, id""",
            (contract_id,),
        ).fetchall()
        rows = []
        for item in items:
            lines = con.execute(
                """SELECT l.quantity, r.status
                   FROM quantity_monthly_lines l
                   JOIN quantity_monthly_reports r ON r.id=l.report_id
                   WHERE r.contract_id=? AND l.contract_item_id=?""",
                (contract_id, item["id"]),
            ).fetchall()
            planned = Decimal(item["contract_quantity"])
            approved_values = [
                Decimal(row["quantity"]) for row in lines
                if row["status"] == "approved"
            ]
            draft_values = [
                Decimal(row["quantity"]) for row in lines
                if row["status"] == "draft"
            ]
            # Decimal arithmetic uses the active context (28 digits by default).
            # Size it to the full exponent span so sums and the remaining balance
            # never silently round valid source quantities.
            operands = [planned, *approved_values, *draft_values]
            max_adjusted = max((value.adjusted() for value in operands), default=0)
            min_exponent = min((value.as_tuple().exponent for value in operands), default=0)
            precision = max(28, max_adjusted - min_exponent + len(str(len(operands))) + 2)
            with localcontext() as context:
                context.prec = precision
                approved = sum(approved_values, Decimal("0"))
                draft = sum(draft_values, Decimal("0"))
                remaining = planned - approved
            rows.append({
                "item_id": item["id"],
                "item_code": item["item_code"],
                "description": item["description"],
                "unit": item["unit"],
                "contract_quantity": _decimal_text(planned),
                "approved_quantity": _decimal_text(approved),
                "draft_quantity": _decimal_text(draft),
                "remaining_quantity": _decimal_text(remaining),
                "over_contract": approved > planned,
                "source_document_id": item["source_document_id"],
                "source_locator": item["source_locator"],
                "evidence": item["evidence"],
            })
        return {
            "contract": dict(contract),
            "items": rows,
            "reports": [dict(row) for row in reports],
        }


def list_monthly_lines(report_id):
    """Возвращает строки выбранного отчёта для проверки и привязки к чертежам."""
    ensure_schema()
    with db.connect() as con:
        rows = con.execute(
            """SELECT l.id, l.report_id, l.contract_item_id, l.quantity,
                      l.source_document_id, l.source_locator, l.evidence,
                      l.created_at, d.original_name AS source_document_name,
                      i.item_code, i.description, i.unit,
                      r.status AS report_status
               FROM quantity_monthly_lines l
               JOIN quantity_contract_items i ON i.id=l.contract_item_id
               JOIN quantity_monthly_reports r ON r.id=l.report_id
               JOIN documents d ON d.id=l.source_document_id
               WHERE l.report_id=?
               ORDER BY l.id""",
            (report_id,),
        ).fetchall()
        return [dict(row) for row in rows]

def list_contracts(project_id):
    """Возвращает договоры выбранного объекта для интерфейса реестра."""
    ensure_schema()
    with db.connect() as con:
        rows = con.execute(
            """SELECT c.*, d.original_name AS source_document_name,
                      (SELECT COUNT(*) FROM quantity_contract_items i
                       WHERE i.contract_id=c.id) AS item_count
               FROM quantity_contracts c
               LEFT JOIN documents d ON d.id=c.source_document_id
               WHERE c.project_id=?
               ORDER BY c.created_at, c.id""",
            (project_id,),
        ).fetchall()
        return [dict(row) for row in rows]
