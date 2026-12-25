"""Извлечение текста из документов проекта и локальный поиск по содержимому."""
from pathlib import Path
import csv

from . import database as db


class DocumentProcessingError(Exception):
    """Понятная ошибка чтения или индексации документа."""


SUPPORTED_FORMATS = {".pdf", ".docx", ".xlsx", ".txt", ".csv"}


def _segment(locator, text):
    value = " ".join(str(text or "").split()).strip()
    if value:
        return {"locator": str(locator), "text": value}
    return None


def extract_document(path):
    """Возвращает фрагменты текста с адресами страниц, абзацев, строк или листов."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Документ не найден: {source}")
    ext = source.suffix.lower()
    if ext not in SUPPORTED_FORMATS:
        raise DocumentProcessingError(
            f"Формат {ext or '(без расширения)'} пока не поддерживается для извлечения текста. "
            "Изображения и сканы потребуют отдельного OCR-модуля."
        )

    result = []
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(source))
            for number, page in enumerate(reader.pages, 1):
                item = _segment(f"страница {number}", page.extract_text() or "")
                if item:
                    result.append(item)

        elif ext == ".docx":
            from docx import Document
            document = Document(str(source))
            for number, paragraph in enumerate(document.paragraphs, 1):
                item = _segment(f"абзац {number}", paragraph.text)
                if item:
                    result.append(item)
            for table_number, table in enumerate(document.tables, 1):
                for row_number, row in enumerate(table.rows, 1):
                    values = [cell.text for cell in row.cells]
                    item = _segment(f"таблица {table_number}, строка {row_number}", " | ".join(values))
                    if item:
                        result.append(item)

        elif ext == ".xlsx":
            from openpyxl import load_workbook
            workbook = load_workbook(source, read_only=True, data_only=True)
            try:
                for sheet in workbook.worksheets:
                    for row_number, row in enumerate(sheet.iter_rows(values_only=True), 1):
                        values = [str(value) for value in row if value is not None and str(value).strip()]
                        item = _segment(f"лист «{sheet.title}», строка {row_number}", " | ".join(values))
                        if item:
                            result.append(item)
            finally:
                workbook.close()

        elif ext == ".txt":
            text = source.read_text(encoding="utf-8-sig")
            for number, line in enumerate(text.splitlines(), 1):
                item = _segment(f"строка {number}", line)
                if item:
                    result.append(item)

        elif ext == ".csv":
            with source.open("r", encoding="utf-8-sig", newline="") as stream:
                for number, row in enumerate(csv.reader(stream), 1):
                    item = _segment(f"строка {number}", " | ".join(row))
                    if item:
                        result.append(item)

    except DocumentProcessingError:
        raise
    except Exception as exc:
        raise DocumentProcessingError(f"Не удалось прочитать «{source.name}»: {exc}") from exc

    if not result:
        raise DocumentProcessingError(
            "Текст не найден. Возможно, документ состоит из сканов или изображений; для него понадобится OCR."
        )
    return result


def index_document(document_id):
    """Извлекает текст и атомарно заменяет локальный поисковый индекс документа."""
    with db.connect() as con:
        row = con.execute(
            "SELECT id, stored_path, original_name FROM documents WHERE id=?",
            (document_id,),
        ).fetchone()
    if not row:
        raise DocumentProcessingError("Документ не найден в выбранном объекте.")

    segments = extract_document(row["stored_path"])
    with db.connect() as con:
        con.execute("DELETE FROM document_text WHERE document_id=?", (document_id,))
        con.executemany(
            "INSERT INTO document_text(document_id, locator, text) VALUES(?,?,?)",
            [(document_id, part["locator"], part["text"]) for part in segments],
        )
    return {"document_id": document_id, "name": row["original_name"], "segments": len(segments)}


def search_project_documents(project_id, query, limit=100):
    """Ищет слова по индексированным фрагментам с указанием исходного файла и места."""
    terms = [term.strip() for term in str(query or "").split() if term.strip()]
    if not terms:
        return []
    maximum = max(1, min(int(limit), 500))
    with db.connect() as con:
        rows = con.execute(
            """SELECT d.id AS document_id, d.original_name, t.locator, t.text
               FROM document_text t
               JOIN documents d ON d.id=t.document_id
               WHERE d.project_id=?
               ORDER BY d.original_name, t.id""",
            (project_id,),
        ).fetchall()
    # Python casefold корректно обрабатывает кириллицу; SQLite LOWER этого не гарантирует.
    matches = []
    for row in rows:
        normalized = row["text"].casefold()
        if all(term.casefold() in normalized for term in terms):
            matches.append(dict(row))
            if len(matches) >= maximum:
                break
    return matches
