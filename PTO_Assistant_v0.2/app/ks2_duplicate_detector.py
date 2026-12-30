"""Консервативное обнаружение логических дублей актов КС-2.

Сравнивается извлечённый текст, а не имя файла, PDF metadata или бинарный
хеш. Совпадение только предупреждает инженера и никогда не связывает записи
и не заменяет документ автоматически.
"""
import hashlib
import re
import unicodedata
from pathlib import Path

from . import database as db
from . import document_processing


_KS2_MARKER = re.compile(
    r"кс\s*[-–—]?\s*2|акт\s+о\s+при[её]мке\s+выполненных\s+работ",
    re.IGNORECASE,
)


def normalize_extracted_text(segments):
    """Нормализует текстовые фрагменты, игнорируя адреса страниц и форматирование."""
    parts = []
    for segment in segments or []:
        value = unicodedata.normalize("NFKC", str(segment.get("text") or ""))
        value = value.casefold()
        value = re.sub(r"[^0-9a-zа-яё]+", " ", value)
        value = " ".join(value.split())
        if value:
            parts.append(value)
    return " ".join(parts)


def fingerprint_ks2_segments(segments, filename=""):
    """Возвращает fingerprint только для достаточно содержательных документов КС-2.

    Имя файла намеренно не используется для классификации: оно не является
    доказательством того, что содержимое документа относится к КС-2.
    """
    normalized = normalize_extracted_text(segments)
    if not _KS2_MARKER.search(normalized) or len(normalized) < 80:
        return None
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def find_logical_duplicates(project_id, source_path):
    """Находит документы объекта с тем же извлечённым содержимым КС-2."""
    source = Path(source_path)
    if not source.is_file():
        raise document_processing.DocumentProcessingError(
            f"Исходный документ для проверки повторов не найден: {source}"
        )
    if not document_processing.supports_text_extraction(source):
        raise document_processing.DocumentProcessingError(
            f"Формат исходного документа не поддерживает извлечение текста: {source.suffix or 'без расширения'}. "
            "Автоматическая проверка повторов КС-2 невозможна; требуется ручная проверка."
        )
    try:
        source_segments = document_processing.extract_document(source)
    except Exception as exc:
        raise document_processing.DocumentProcessingError(
            f"Не удалось прочитать исходный документ для проверки повторов: {exc}"
        ) from exc
    fingerprint = fingerprint_ks2_segments(source_segments, source.name)
    if not fingerprint:
        return []

    matches = []
    for row in db.list_documents(project_id):
        stored = Path(row["stored_path"])
        if not stored.is_file():
            raise document_processing.DocumentProcessingError(
                f"Не найден сохранённый документ объекта (ID {row['id']}): {stored}. "
                "Автоматическая проверка повторов не может считаться полной."
            )
        if not document_processing.supports_text_extraction(stored):
            raise document_processing.DocumentProcessingError(
                f"Невозможно проверить сохранённый документ ID {row['id']} "
                f"«{row.get('original_name') or stored.name}»: формат "
                f"{stored.suffix or 'без расширения'} не поддерживает извлечение текста. "
                "Проверка повторов КС-2 неполная; требуется ручная проверка."
            )
        # Stored content is trusted only after its checksum and size have
        # been verified against the document record. Integrity/read errors
        # must reach the UI so the engineer is asked to perform a manual check.
        try:
            segments = document_processing.extract_stored_document(row["id"])
        except Exception as exc:
            raise document_processing.DocumentProcessingError(
                f"Не удалось проверить сохранённый документ ID {row['id']}: {exc}"
            ) from exc
        existing_fingerprint = fingerprint_ks2_segments(
            segments, row["original_name"]
        )
        if existing_fingerprint and existing_fingerprint == fingerprint:
            matches.append(row)
    return matches
