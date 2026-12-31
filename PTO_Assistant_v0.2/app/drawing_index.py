"""Консервативное извлечение реквизитов отдельных листов проектной документации.

Результаты являются кандидатами с исходным фрагментом и локатором страницы.
Модуль не подтверждает обозначения и не пытается определять геометрию листа.
"""
import re


_PAGE_RE = re.compile(r"(?i)\\bстраница\\s+([0-9]+)\\b")
_SHEET_RE = re.compile(
    r"(?i)(?:обозначение\\s+листа|шифр\\s+листа|лист\\s*(?:№|no\\.?)?)"
    r"\\s*[:№]?\\s*([А-ЯA-Z0-9][А-ЯA-Z0-9./_-]{0,39})"
)
_TITLE_RE = re.compile(
    r"(?i)(?:наименование\\s+листа|название\\s+листа|наименование\\s+чертежа)"
    r"\\s*[:—-]\\s*([^;|]{3,160})"
)
_SCALE_RE = re.compile(
    r"(?i)(?:масштаб\\s*[:.]?\\s*|\\bм\\s*)(1\\s*:\\s*[0-9]+(?:\\s*[,./]\\s*[0-9]+)?)"
)
_REVISION_RE = re.compile(
    r"(?i)(?:изм(?:енение)?\\.?|rev(?:ision)?\\.?)\\s*[:№]?\\s*([0-9A-ZА-Я]{1,8})"
)
_AXIS_RE = re.compile(
    r"(?i)оси?\\s*((?:[А-ЯA-Z]{1,2}\\s*[-–]\\s*[А-ЯA-Z]{1,2}"
    r"(?:\\s*/\\s*[0-9]{1,3}\\s*[-–]\\s*[0-9]{1,3})?)"
    r"|(?:[0-9]{1,3}\\s*[-–]\\s*[0-9]{1,3})"
    r"|(?:[А-ЯA-Z]{1,2}\\s*[-–]?\\s*[0-9]{1,3}))"
)
_ELEVATION_RE = re.compile(
    r"(?i)(?:отм\\.?|отметка)\\s*([+−-]?[0-9]+(?:[.,][0-9]+)?)"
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
        if not page_match or not text:
            continue
        page_number = int(page_match.group(1))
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
