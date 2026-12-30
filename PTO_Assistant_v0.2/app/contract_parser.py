"""Консервативное извлечение позиций договора/сметы в кандидаты для проверки.

Парсер ничего не записывает в реестр: сохраняет фрагмент и локатор источника.
Любая позиция должна быть проверена и подтверждена инженером.
"""
from .ks2_parser import parse_quantity
import re


_CODE_RE = re.compile(r"^(?:[0-9]+(?:[./-][0-9]+)+|[A-Za-zА-Яа-яЁё]+[-/][0-9]+(?:[./-][0-9]+)*)$")


def _norm(value):
    return " ".join(re.findall(r"[0-9a-zа-яё]+", str(value or "").casefold()))


_HEADER_ALIASES = {
    "code": ("шифр", "код позиции", "код"),
    "description": ("наименование", "вид работ", "работы"),
    "unit": ("ед изм", "единица измерения", "единица"),
    "quantity": ("количество", "кол во", "объем", "объём", "количество по договору", "количество по смете"),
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
    # Одна фраза вроде «работы по устройству» в обычной строке
    # не должна блокировать таблицу. Признаки заголовка — несколько
    # разных типов полей либо дублирование кандидатов одного поля.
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
    required = {"description", "unit", "quantity"}
    if not required.issubset(result):
        return None
    # Один и тот же столбец не может одновременно быть, например,
    # наименованием и единицей измерения.
    if len(set(result.values())) != len(result):
        return None
    return result


def parse_contract_segments(segments, source_document_id):
    """Возвращает позиции договора как кандидаты; не создаёт записи в БД."""
    if not source_document_id:
        raise ValueError("Не указан исходный документ договора или сметы.")
    candidates = []
    seen = set()
    headers_by_group = {}
    invalid_header_groups = set()
    for segment in segments or []:
        locator = str(segment.get("locator") or "").strip()
        raw_text = str(segment.get("text") or "")
        if not locator or not raw_text:
            continue
        group = re.sub(r",\s*строка\s+\d+$", "", locator, flags=re.IGNORECASE)
        if group == locator and re.fullmatch(r"строка\s+\d+", locator, flags=re.IGNORECASE):
            group = "default"
        for line in (raw_text.splitlines() if "\n" in raw_text else [raw_text]):
            cells = [part.strip() for part in line.split("|")]
            # Сначала распознаём заголовок независимо от числа ячеек:
            # объединённый/сокращённый заголовок из двух столбцов тоже
            # может быть неоднозначным и должен блокировать fallback.
            mapping = _header_map(cells)
            if mapping:
                headers_by_group[group] = mapping
                invalid_header_groups.discard(group)
                continue
            if _looks_like_header(cells):
                # Неоднозначный заголовок блокирует fallback-разбор строк
                # этой таблицы: иначе заголовок мог бы быть проигнорирован,
                # а данные ошибочно разобраны по позиции столбцов.
                invalid_header_groups.add(group)
                headers_by_group.pop(group, None)
                continue
            if len(cells) < 3:
                continue
            if group in invalid_header_groups:
                continue
            header = headers_by_group.get(group)
            if header:
                code_index = header.get("code")
                code = cells[code_index].strip() if code_index is not None and code_index < len(cells) else ""
                desc_index = header["description"]
                unit_index = header["unit"]
                qty_index = header["quantity"]
                description = cells[desc_index].strip() if desc_index < len(cells) else ""
                unit = cells[unit_index].strip() if unit_index < len(cells) else ""
                quantity_raw = cells[qty_index].strip() if qty_index < len(cells) else ""
            elif len(cells) == 4:
                # Без заголовка безопасно разбираем только известную четырёхколоночную
                # структуру. При дополнительных колонках назначение полей неоднозначно.
                code = cells[0] if _CODE_RE.fullmatch(cells[0]) else ""
                description, unit, quantity_raw = cells[1], cells[2], cells[3]
            elif len(cells) == 3:
                code = ""
                description, unit, quantity_raw = cells
            else:
                continue
            quantity = parse_quantity(quantity_raw)
            if not description or not unit or quantity is None:
                continue
            normalized_description = _norm(description)
            if any(normalized_description == label or normalized_description.startswith(label + " ")
                   for label in ("итого", "всего", "в том числе", "справочно")):
                continue
            if code and not _CODE_RE.fullmatch(code):
                code = ""
            evidence = line.strip()
            key = (source_document_id, locator, evidence)
            if key in seen:
                continue
            seen.add(key)
            candidates.append({
                "source_document_id": source_document_id,
                "source_locator": locator,
                "item_code": code,
                "description": description,
                "unit": unit,
                "quantity": quantity,
                "evidence": evidence,
                "status": "needs_review",
                "review_required": True,
            })
    return candidates
