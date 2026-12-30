"""Консервативный разбор строк КС-2 в кандидаты для проверки инженером.

Парсер не утверждает объёмы и не записывает их в реестр. Он сохраняет
исходный фрагмент и адрес источника; неоднозначные строки пропускает.
"""
from decimal import Decimal, InvalidOperation
import re
import unicodedata

class KS2ParseError(ValueError):
    """Ошибка входных данных парсера КС-2."""

_NUMBER_RE = re.compile(r"^[+-]?(?:[0-9]{1,3}(?:[ \u00a0][0-9]{3})+|[0-9]+)(?:[,.][0-9]+)?$")
_CODE_RE = re.compile(r"^(?:[0-9]+(?:[.\-/][0-9]+)+|[A-Za-zА-Яа-яЁё]+[-/][0-9]+(?:[.\-/][0-9]+)*)$")

def parse_quantity(value):
    """Разбирает только однозначную положительную запись количества."""
    raw = str(value or "").strip().replace("\u00a0", " ")
    raw = re.sub(r"\s+", " ", raw)
    if not raw or not _NUMBER_RE.fullmatch(raw):
        return None
    normalized = raw.replace(" ", "").replace(",", ".")
    try:
        number = Decimal(normalized)
    except InvalidOperation:
        return None
    if not number.is_finite() or number <= 0:
        return None
    result = format(number, "f")
    if "." in result:
        result = result.rstrip("0").rstrip(".")
    return result or "0"

def _norm(value):
    # NFKC keeps equivalent unit spellings comparable without collapsing
    # distinct powers such as м² and м³ into the same token.
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join(re.findall(r"[0-9a-zа-яё]+", normalized))

_HEADER_ALIASES = {
    "code": ("шифр", "код позиции", "код", "номер позиции"),
    "description": ("наименование", "вид работ", "работы"),
    "unit": ("ед изм", "единица измерения", "единица"),
    "quantity": ("количество", "объем", "объём"),
}


def _looks_like_header(cells):
    normalized = [_norm(cell) for cell in cells]
    matched_fields = set()
    duplicated_field = False
    for field, terms in _HEADER_ALIASES.items():
        matches = [
            index for index, cell in enumerate(normalized)
            if any(_norm(term) in cell for term in terms)
        ]
        if matches:
            matched_fields.add(field)
        if len(matches) > 1:
            duplicated_field = True
    return len(matched_fields) >= 2 or duplicated_field


def _header_map(cells):
    normalized = [_norm(cell) for cell in cells]
    result = {}
    for field, terms in _HEADER_ALIASES.items():
        matches = [
            index for index, cell in enumerate(normalized)
            if any(_norm(term) in cell for term in terms)
        ]
        if len(matches) > 1:
            return None
        if matches:
            result[field] = matches[0]
    if not {"description", "unit", "quantity"}.issubset(result):
        return None
    if len(set(result.values())) != len(result):
        return None
    return result

def _cell(cells, mapping, field):
    index = mapping.get(field)
    return cells[index].strip() if index is not None and index < len(cells) else ""

def _match_item(code, description, unit, contract_items):
    if not contract_items:
        return {"suggested_item_id": None, "match": "not_checked", "match_reason": "Позиции договора не переданы для сопоставления."}
    code_key = _norm(code)
    desc_key = _norm(description)
    unit_key = _norm(unit)
    exact_code = [item for item in contract_items if code_key and _norm(item.get("item_code")) == code_key]
    if len(exact_code) == 1:
        item = exact_code[0]
        if _norm(item.get("unit")) == unit_key:
            return {"suggested_item_id": item.get("item_id", item.get("id")), "match": "exact_code_and_unit", "match_reason": "Совпали шифр позиции и единица измерения; требуется подтверждение инженера."}
        return {"suggested_item_id": None, "match": "unit_mismatch", "match_reason": "Шифр совпал, но единица измерения отличается."}
    if len(exact_code) > 1:
        return {"suggested_item_id": None, "match": "ambiguous_code", "match_reason": "Найдено несколько позиций договора с таким шифром."}
    if code_key and not exact_code:
        return {
            "suggested_item_id": None,
            "match": "code_not_found",
            "match_reason": "Шифр КС-2 не найден среди позиций договора; совпадение только по наименованию не предлагается.",
        }
    exact_description = [
        item for item in contract_items
        if desc_key and _norm(item.get("description")) == desc_key
        and _norm(item.get("unit")) == unit_key
    ]
    if len(exact_description) == 1:
        item = exact_description[0]
        return {"suggested_item_id": item.get("item_id", item.get("id")), "match": "exact_description_and_unit", "match_reason": "Совпали наименование и единица измерения; требуется подтверждение инженера."}
    if len(exact_description) > 1:
        return {"suggested_item_id": None, "match": "ambiguous_description", "match_reason": "Найдено несколько одинаковых позиций договора."}
    return {"suggested_item_id": None, "match": "no_match", "match_reason": "Надёжного точного совпадения с позицией договора нет."}

def parse_ks2_segments(segments, source_document_id, contract_items=None):
    """Возвращает только структурно распознанные строки, без записи в БД."""
    if not source_document_id:
        raise KS2ParseError("Не указан исходный документ КС-2.")
    candidates = []
    seen = set()
    headers_by_group = {}
    invalid_header_groups = set()
    for segment in segments or []:
        locator = str(segment.get("locator") or "").strip()
        text = str(segment.get("text") or "")
        if not locator or not text:
            continue
        # XLSX/CSV extractors often return one row per segment. Keep the
        # column map between rows, but reset it for a new sheet/table.
        group = re.sub(r",\s*строка\s+\d+$", "", locator, flags=re.IGNORECASE)
        if group == locator and re.fullmatch(r"строка\s+\d+", locator, flags=re.IGNORECASE):
            group = "default"
        lines = text.splitlines() if "\n" in text else [text]
        invalid_header_in_segment = False
        for line in lines:
            if invalid_header_in_segment:
                continue
            cells = [part.strip() for part in line.split("|")]
            # Header recognition must run even for a two-cell row: a merged
            # header such as "Наименование / единица измерения" is ambiguous
            # and must invalidate positional fallback for the following rows.
            possible_header = _header_map(cells)
            if possible_header:
                headers_by_group[group] = possible_header
                invalid_header_groups.discard(group)
                continue
            if _looks_like_header(cells):
                invalid_header_groups.add(group)
                headers_by_group.pop(group, None)
                # If an ambiguous header and its data rows share one extracted
                # segment, do not reinterpret those rows using positional rules.
                invalid_header_in_segment = True
                continue
            if group in invalid_header_groups:
                continue
            if len(cells) < 3:
                continue
            header = headers_by_group.get(group)
            if header:
                code = _cell(cells, header, "code")
                description = _cell(cells, header, "description")
                unit = _cell(cells, header, "unit")
                quantity_raw = _cell(cells, header, "quantity")
            else:
                # Без заголовка допускается либо полная строка с шифром,
                # либо трёхколоночная строка «наименование | ед. изм. | количество».
                # Второй формат распространён в КС-2; сопоставление остаётся
                # только предложением и требует ручной проверки.
                code = cells[0] if _CODE_RE.fullmatch(cells[0]) else ""
                if code and len(cells) >= 4:
                    description, unit, quantity_raw = cells[1], cells[-2], cells[-1]
                elif len(cells) == 3:
                    code = ""
                    description, unit, quantity_raw = cells
                else:
                    continue
            quantity = parse_quantity(quantity_raw)
            if not description or not unit or quantity is None:
                continue
            description_key = _norm(description)
            # Итоговые/справочные строки смет и КС-2 не являются объёмами работ.
            if any(
                description_key == label or description_key.startswith(label + " ")
                for label in ("итого", "всего", "в том числе", "справочно")
            ):
                continue
            evidence = line.strip()
            key = (source_document_id, locator, evidence)
            if key in seen:
                continue
            seen.add(key)
            candidate = {
                "source_document_id": source_document_id,
                "source_locator": locator,
                "item_code": code,
                "description": description,
                "unit": unit,
                "quantity": quantity,
                "evidence": evidence,
                "status": "needs_review",
                "review_required": True,
            }
            candidate.update(_match_item(code, description, unit, contract_items))
            candidates.append(candidate)
    return candidates
