"""Консервативное извлечение реквизитов отдельных листов проектной документации.

Результаты являются кандидатами с исходным фрагментом и локатором страницы.
Модуль не подтверждает обозначения и не пытается определять геометрию листа.
"""
import re


_PAGE_RE = re.compile(r"(?i)\bстраница\s+([0-9]+)\b")
_FRAME_RE = re.compile(r"(?i)\bкадр\s+([0-9]+)\b")
_SHEET_RE = re.compile(
    r"(?i)(?:обозначение\s+листа|шифр\s+листа|лист\s*(?:№|no\.?)?)"
    r"\b\s*[:№]?\s*([А-ЯA-Z0-9][А-ЯA-Z0-9./_-]{0,39})"
)
_TITLE_RE = re.compile(
    r"(?i)(?:наименование\s+листа|название\s+листа|наименование\s+чертежа)"
    r"\s*[:—-]\s*([^;|]{3,160}?)(?=(?:\.\s*)?(?:масштаб\b|изм(?:енение)?\.?\b|rev(?:ision)?\.?\b)|[;|]|$)"
)
_SCALE_RE = re.compile(
    r"(?i)(?:масштаб\s*[:.]?\s*|\bм\s*)(1\s*:\s*[0-9]+(?:\s*[,./]\s*[0-9]+)?)"
)
_REVISION_RE = re.compile(
    r"(?i)(?:изм(?:енение)?\.?|rev(?:ision)?\.?)\s*[:№]?\s*([0-9A-ZА-Я]{1,8})"
)
_AXIS_RE = re.compile(
    r"(?i)ос(?:и|ях)\s*((?:[А-ЯA-Z]{1,2}\s*[-–]\s*[А-ЯA-Z]{1,2}"
    r"(?:\s*/\s*[0-9]{1,3}\s*[-–]\s*[0-9]{1,3})?)"
    r"|(?:[0-9]{1,3}\s*[-–]\s*[0-9]{1,3})"
    r"|(?:[А-ЯA-Z]{1,2}\s*[-–]?\s*[0-9]{1,3}))"
)
_ELEVATION_RE = re.compile(
    r"(?i)(?:отм\.?|отметка)\s*([+−-]?[0-9]+(?:[.,][0-9]+)?)"
)


class DrawingIndexError(ValueError):
    """Ошибка подготовки индекса проектных листов."""


def _fact(kind, value, locator, evidence, confidence):
    return {
        "type": kind,
        "value": value,
        "source_locator": locator,
        "evidence": evidence[:500],
        "confidence": confidence,
        "status": "needs_review",
    }


def _add_fact(facts, seen, kind, value, locator, evidence, confidence):
    value = " ".join(str(value or "").split()).strip(" .,:;")
    if not value:
        return
    key = (kind, value.casefold())
    if key in seen:
        return
    seen.add(key)
    facts.append(_fact(kind, value, locator, evidence, confidence))


_TABLE_LABELS = {
    "обозначение листа": "sheet_number",
    "шифр листа": "sheet_number",
    "номер листа": "sheet_number",
    "наименование листа": "title",
    "название листа": "title",
    "наименование чертежа": "title",
    "масштаб": "scale",
    "изм": "revision",
    "изменение": "revision",
    "revision": "revision",
}


def _table_cell_facts(text):
    """Извлекает только явные пары «подпись | значение» из строк таблиц."""
    cells = [re.sub(r"\s+", " ", cell).strip(" .:№") for cell in str(text).split("|")]
    facts = []
    for index in range(len(cells) - 1):
        label = cells[index].casefold()
        value = cells[index + 1].strip()
        kind = _TABLE_LABELS.get(label)
        if not kind or not value or value.casefold() in _TABLE_LABELS:
            continue
        if kind == "sheet_number" and not re.fullmatch(
            r"[А-ЯA-Z0-9][А-ЯA-Z0-9./_-]{0,39}", value
        ):
            continue
        if kind == "scale" and not re.fullmatch(
            r"1\s*:\s*[0-9]+(?:\s*[,./]\s*[0-9]+)?", value
        ):
            continue
        if kind == "revision" and not re.fullmatch(r"[0-9A-ZА-Я]{1,8}", value, re.I):
            continue
        if kind == "title" and len(value) < 3:
            continue
        facts.append((kind, value))
    return facts


def analyze_drawing_segments(segments):
    """Группирует PDF-фрагменты по страницам и извлекает явные реквизиты."""
    if not segments:
        raise DrawingIndexError("Нет фрагментов документа для анализа.")

    pages = {}
    for part in segments:
        if not isinstance(part, dict):
            continue
        locator = str(part.get("locator") or "").strip()
        text = str(part.get("text") or "").strip()
        page_match = _PAGE_RE.search(locator)
        frame_match = _FRAME_RE.search(locator)
        if page_match:
            page_number = int(page_match.group(1))
        elif frame_match:
            page_number = int(frame_match.group(1))
        elif locator.casefold() == "изображение":
            page_number = 1
        else:
            continue
        if not text:
            continue
        if page_number < 1:
            continue
        page = pages.setdefault(page_number, {"page_number": page_number, "facts": []})
        seen = page.setdefault("_seen", set())

        patterns = (
            ("sheet_number", _SHEET_RE, "medium"),
            ("title", _TITLE_RE, "medium"),
            ("scale", _SCALE_RE, "high"),
            ("revision", _REVISION_RE, "medium"),
            ("axis", _AXIS_RE, "low"),
            ("elevation", _ELEVATION_RE, "high"),
        )
        for kind, pattern, confidence in patterns:
            for match in pattern.finditer(text):
                value = match.group(1)
                _add_fact(page["facts"], seen, kind, value, locator, text, confidence)
        if "таблица" in locator.casefold():
            for kind, value in _table_cell_facts(text):
                confidence = "medium" if kind in {"sheet_number", "title"} else "high"
                _add_fact(page["facts"], seen, kind, value, locator, text, confidence)

    result_pages = []
    for page_number in sorted(pages):
        page = pages[page_number]
        page.pop("_seen", None)
        result_pages.append(page)

    return {
        "schema_version": 1,
        "pages": result_pages,
        "notice": (
            "Найденные реквизиты являются кандидатами. Проверь их по изображению "
            "листа и основной надписи; автоматическое подтверждение не выполняется."
        ),
    }

def analyze_stored_drawing(document_id):
    """Анализирует PDF или растровый скан и сохраняет индекс листов/кадров."""
    import json
    from . import database as db
    from . import document_processing

    with db.connect() as con:
        document = con.execute(
            "SELECT id, original_name, stored_path FROM documents WHERE id=?",
            (document_id,),
        ).fetchone()
    if not document:
        raise DrawingIndexError("Документ не найден.")
    from pathlib import Path
    extension = Path(document["stored_path"]).suffix.lower()
    from .drawing_regions import DRAWING_IMAGE_FORMATS
    if extension != ".pdf" and extension not in DRAWING_IMAGE_FORMATS:
        raise DrawingIndexError(
            "Анализ доступен для PDF и растровых сканов (PNG, JPG, TIFF, BMP)."
        )
    segments = document_processing.extract_stored_document(document_id)
    result = analyze_drawing_segments(segments)
    payload = json.dumps(result, ensure_ascii=False)
    with db.connect() as con:
        con.execute(
            """INSERT INTO drawing_page_analysis(document_id, schema_version, result_json, analyzed_at)
               VALUES(?, 1, ?, datetime('now'))
               ON CONFLICT(document_id) DO UPDATE SET
                 schema_version=excluded.schema_version,
                 result_json=excluded.result_json,
                 analyzed_at=excluded.analyzed_at""",
            (document_id, payload),
        )
    result["document_name"] = document["original_name"]
    return result


def analyze_stored_pdf(document_id):
    """Совместимость со старым вызовом анализа PDF."""
    return analyze_stored_drawing(document_id)


def get_saved_analysis(document_id):
    """Возвращает последний сохранённый индекс листов или None."""
    import json
    from . import database as db
    with db.connect() as con:
        row = con.execute(
            "SELECT result_json FROM drawing_page_analysis WHERE document_id=?",
            (document_id,),
        ).fetchone()
    return json.loads(row["result_json"]) if row else None
