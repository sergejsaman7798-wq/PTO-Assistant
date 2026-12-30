"""Извлечение текста из документов проекта и локальный поиск по содержимому."""
from pathlib import Path
from contextlib import contextmanager
import csv
import os
import shutil
import sys

from . import database as db
from . import document_storage
from .ocr_table_extraction import rows_from_tesseract_data


class DocumentProcessingError(Exception):
    """Понятная ошибка чтения или индексации документа."""


SUPPORTED_FORMATS = {".pdf", ".docx", ".xlsx", ".txt", ".csv", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}


def supports_text_extraction(path):
    """Возвращает True, если формат поддерживается извлечением текста/OCR."""
    return Path(path).suffix.lower() in SUPPORTED_FORMATS


def _segment(locator, text):
    value = " ".join(str(text or "").split()).strip()
    if value:
        return {"locator": str(locator), "text": value}
    return None


def _pdf_table_segments(page_number, tables):
    """Преобразует найденные pdfplumber таблицы в строки с адресом ячейки."""
    segments = []
    for table_number, table in enumerate(tables or [], 1):
        for row_number, row in enumerate(table or [], 1):
            values = [str(value).strip() if value is not None else "" for value in row]
            if not any(values):
                continue
            item = _segment(
                f"страница {page_number}, таблица {table_number}, строка {row_number}",
                " | ".join(values),
            )
            if item:
                segments.append(item)
    return segments


def _extract_pdf_tables(page):
    """Ищет таблицы сначала по линиям, затем по текстовой геометрии."""
    tables = page.extract_tables() or []
    if any(any(any(str(cell or "").strip() for cell in (row or [])) for row in (table or [])) for table in tables):
        return tables
    # В сметах и КС-2 часто нет нарисованных границ ячеек.
    # Стратегия text пытается восстановить колонки по выравниванию текста.
    try:
        text_tables = page.extract_tables(table_settings={
            "vertical_strategy": "text",
            "horizontal_strategy": "text",
            "min_words_vertical": 2,
            "min_words_horizontal": 1,
        }) or []
    except Exception:
        return tables
    return text_tables if any(
        any(any(str(cell or "").strip() for cell in (row or [])) for row in (table or []))
        for table in text_tables
    ) else tables



def _tesseract_paths():
    """Находит движок OCR и языковые данные в комплекте приложения или системе."""
    candidates = []
    configured = os.environ.get("TESSERACT_CMD")
    if configured:
        candidates.append(Path(configured))
    if getattr(sys, "frozen", False):
        candidates.extend([
            Path(getattr(sys, "_MEIPASS", "")) / "Tesseract-OCR" / "tesseract.exe",
            Path(sys.executable).parent / "Tesseract-OCR" / "tesseract.exe",
        ])
    candidates.extend([
        Path(__file__).resolve().parents[1] / "Tesseract-OCR" / "tesseract.exe",
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tesseract-OCR" / "tesseract.exe",
    ])
    executable = next((p for p in candidates if p.is_file()), None)
    if executable is None:
        located = shutil.which("tesseract")
        executable = Path(located) if located else None

    tessdata_candidates = []
    configured_data = os.environ.get("TESSDATA_PREFIX")
    if configured_data:
        configured_path = Path(configured_data)
        nested_tessdata = configured_path / "tessdata"
        tessdata_candidates.append(nested_tessdata if nested_tessdata.is_dir() else configured_path)
    if executable:
        tessdata_candidates.append(executable.parent / "tessdata")
    if getattr(sys, "frozen", False):
        tessdata_candidates.append(Path(getattr(sys, "_MEIPASS", "")) / "Tesseract-OCR" / "tessdata")
    tessdata = next((p for p in tessdata_candidates if p.is_dir()), None)
    if executable is None:
        raise DocumentProcessingError(
            "Движок OCR не найден. В комплекте программы он должен находиться в папке Tesseract-OCR."
        )
    return executable, tessdata


def _ocr_image(image):
    """Распознаёт изображение локально; языковые модели не загружаются из интернета."""
    try:
        import pytesseract
        from PIL import Image, ImageOps
        executable, tessdata = _tesseract_paths()
        pytesseract.pytesseract.tesseract_cmd = str(executable)
        # На Windows кавычки в --tessdata-dir могут попасть в путь,
        # и Tesseract пытается открыть каталог с буквальными кавычками.
        # Передаём каталог через переменную окружения вместо аргумента CLI.
        if tessdata:
            os.environ["TESSDATA_PREFIX"] = str(tessdata)
        config = ""
        image_context = Image.open(image) if isinstance(image, (str, Path)) else _image_context(image)
        with image_context as opened:
            prepared = ImageOps.exif_transpose(opened).convert("RGB")
            languages = pytesseract.get_languages(config=config)
            if "rus" in languages and "eng" in languages:
                language = "rus+eng"
            elif "rus" in languages:
                language = "rus"
            else:
                raise DocumentProcessingError(
                    "Не найдена русская языковая модель OCR. Добавьте rus.traineddata в папку tessdata."
                )
            return pytesseract.image_to_string(prepared, lang=language, config=config)
    except DocumentProcessingError:
        raise
    except Exception as exc:
        raise DocumentProcessingError(f"Ошибка локального OCR: {exc}") from exc



@contextmanager
def _image_context(image):
    yield image


def _ocr_pdf_table_segments(page, page_number):
    """Восстанавливает кандидаты строк таблицы из координат OCR-слов сканированной страницы."""
    try:
        import pytesseract
        executable, tessdata = _tesseract_paths()
        pytesseract.pytesseract.tesseract_cmd = str(executable)
        if tessdata:
            os.environ["TESSDATA_PREFIX"] = str(tessdata)
        languages = pytesseract.get_languages(config="")
        if "rus" not in languages:
            return []
        language = "rus+eng" if "eng" in languages else "rus"
        bitmap = page.render(scale=3.0)
        with bitmap.to_pil() as image:
            data = pytesseract.image_to_data(
                image, lang=language, config="",
                output_type=pytesseract.Output.DICT,
            )
        return rows_from_tesseract_data(data, page_number)
    except DocumentProcessingError:
        raise
    except Exception as exc:
        raise DocumentProcessingError(
            f"Не удалось восстановить таблицу OCR на странице {page_number}: {exc}"
        ) from exc


def _ocr_pdf_page(page):
    """Преобразует страницу PDF в изображение и распознаёт её."""
    try:
        bitmap = page.render(scale=3.0)
        return _ocr_image(bitmap.to_pil())
    except DocumentProcessingError:
        raise
    except Exception as exc:
        raise DocumentProcessingError(f"Не удалось распознать страницу PDF: {exc}") from exc


def extract_document(path):
    """Возвращает фрагменты текста с адресами страниц, абзацев, строк или листов."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Документ не найден: {source}")
    ext = source.suffix.lower()
    if ext not in SUPPORTED_FORMATS:
        raise DocumentProcessingError(
            f"Формат {ext or '(без расширения)'} пока не поддерживается для извлечения текста. "
            "OCR доступен для поддерживаемых изображений и сканированных PDF."
        )

    result = []
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            import pdfplumber
            reader = PdfReader(str(source))
            pdf_document = None
            try:
                with pdfplumber.open(str(source)) as layout_pdf:
                    for number, page in enumerate(reader.pages, 1):
                        page_text = page.extract_text() or ""
                        is_scanned_page = not page_text.strip()
                        if is_scanned_page:
                            try:
                                if pdf_document is None:
                                    import pypdfium2 as pdfium
                                    pdf_document = pdfium.PdfDocument(str(source))
                                page_text = _ocr_pdf_page(pdf_document[number - 1])
                                result.extend(_ocr_pdf_table_segments(pdf_document[number - 1], number))
                            except DocumentProcessingError:
                                raise
                            except Exception as exc:
                                raise DocumentProcessingError(
                                    f"Не удалось выполнить OCR страницы {number}: {exc}"
                                ) from exc
                        item = _segment(f"страница {number}", page_text)
                        if item:
                            result.append(item)

                        # Таблицы pdfplumber извлекаются только из текстовых PDF.
                        # Для сканов используем отдельное восстановление строк по
                        # координатам OCR-слов, не смешивая два способа извлечения.
                        if not is_scanned_page and number <= len(layout_pdf.pages):
                            tables = _extract_pdf_tables(layout_pdf.pages[number - 1])
                            result.extend(_pdf_table_segments(number, tables))
            finally:
                if pdf_document is not None:
                    pdf_document.close()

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
                        # Keep empty cells between populated columns: contract and
                        # estimate parsers rely on stable column positions. Trim only
                        # trailing empty cells, which carry no tabular information.
                        values = [str(value) if value is not None else "" for value in row]
                        while values and not values[-1].strip():
                            values.pop()
                        if any(value.strip() for value in values):
                            item = _segment(
                                f"лист «{sheet.title}», строка {row_number}",
                                " | ".join(values),
                            )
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
                sample = stream.read(8192)
                stream.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
                except csv.Error:
                    dialect = csv.excel
                for number, row in enumerate(csv.reader(stream, dialect), 1):
                    item = _segment(f"строка {number}", " | ".join(row))
                    if item:
                        result.append(item)

        elif ext in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}:
            from PIL import Image
            with Image.open(source) as image:
                frame_count = getattr(image, "n_frames", 1)
                for frame_number in range(frame_count):
                    image.seek(frame_number)
                    recognized = _ocr_image(image.copy())
                    locator = "изображение" if frame_count == 1 else f"кадр {frame_number + 1}"
                    item = _segment(locator, recognized)
                    if item:
                        result.append(item)

    except DocumentProcessingError:
        raise
    except Exception as exc:
        raise DocumentProcessingError(f"Не удалось прочитать «{source.name}»: {exc}") from exc

    if not result:
        raise DocumentProcessingError(
            "Текст не найден. Возможно, документ пустой, изображение низкого качества или текст не удалось распознать."
        )
    return result



def verify_stored_document(document_id):
    """Проверяет наличие и неизменность файла в хранилище без извлечения текста."""
    with db.connect() as con:
        row = con.execute(
            "SELECT id, stored_path, original_name, sha256, file_size "
            "FROM documents WHERE id=?",
            (document_id,),
        ).fetchone()
    if row is None:
        raise DocumentProcessingError("Документ не найден в выбранном объекте.")

    stored_file = Path(row["stored_path"])
    if not stored_file.is_file():
        raise DocumentProcessingError(
            f"Сохранённый файл «{row['original_name']}» не найден. Проверка не выполнена."
        )
    actual_size = stored_file.stat().st_size
    if row["file_size"] is not None and actual_size != row["file_size"]:
        raise DocumentProcessingError(
            f"Размер файла «{row['original_name']}» не совпадает с базой данных. "
            "Файл мог быть изменён или повреждён. Проверка не выполнена."
        )

    if not row["sha256"]:
        # Older application versions did not persist a content hash. Establish
        # a baseline once, but do not claim the legacy file is verified: the
        # current bytes must first be compared by the engineer with the original.
        actual_hash = document_storage.calculate_sha256(stored_file)
        with db.connect() as con:
            con.execute(
                "UPDATE documents SET sha256=?, file_size=COALESCE(file_size, ?) "
                "WHERE id=? AND sha256 IS NULL",
                (actual_hash, actual_size, document_id),
            )
        raise DocumentProcessingError(
            f"Контрольная сумма ранее не сохранялась для старого документа "
            f"«{row['original_name']}». Текущий файл зарегистрирован как контрольный экземпляр, "
            "но его неизменность за прошлый период подтвердить невозможно. "
            "Сверь файл с исходным экземпляром; после проверки повтори операцию."
        )

    actual_hash = document_storage.calculate_sha256(stored_file)
    if actual_hash.lower() != str(row["sha256"]).lower():
        raise DocumentProcessingError(
            f"Контрольная сумма файла «{row['original_name']}» не совпадает с базой данных. "
            "Файл мог быть изменён или повреждён. Проверка не выполнена."
        )
    return stored_file


def extract_stored_document(document_id):
    """Извлекает документ из хранилища только после проверки его целостности."""
    stored_file = verify_stored_document(document_id)
    return extract_document(stored_file)


def index_document(document_id):
    """Извлекает текст и атомарно заменяет локальный поисковый индекс документа."""
    with db.connect() as con:
        row = con.execute(
            "SELECT id, stored_path, original_name, sha256, file_size "
            "FROM documents WHERE id=?",
            (document_id,),
        ).fetchone()
    if not row:
        raise DocumentProcessingError("Документ не найден в выбранном объекте.")

    stored_file = Path(row["stored_path"])
    if not stored_file.is_file():
        raise DocumentProcessingError(
            "Сохранённый файл документа не найден. Индекс не изменён."
        )
    if row["sha256"]:
        actual_hash = document_storage.calculate_sha256(stored_file)
        if actual_hash.lower() != str(row["sha256"]).lower():
            raise DocumentProcessingError(
                "Контрольная сумма сохранённого файла не совпадает с базой данных. "
                "Возможно, файл был изменён или повреждён. Индекс не изменён."
            )
    if row["file_size"] is not None and stored_file.stat().st_size != row["file_size"]:
        raise DocumentProcessingError(
            "Размер сохранённого файла не совпадает с базой данных. Индекс не изменён."
        )

    segments = extract_document(stored_file)
    with db.connect() as con:
        con.execute("DELETE FROM document_text WHERE document_id=?", (document_id,))
        con.executemany(
            "INSERT INTO document_text(document_id, locator, text) VALUES(?,?,?)",
            [(document_id, part["locator"], part["text"]) for part in segments],
        )
    return {"document_id": document_id, "name": row["original_name"], "segments": len(segments)}


def search_project_documents(project_id, query, limit=100):
    """Ищет только по актуальному индексу документов выбранного объекта."""
    terms = [term.strip() for term in str(query or "").split() if term.strip()]
    if not terms:
        return []
    maximum = max(1, min(int(limit), 500))
    with db.connect() as con:
        documents = con.execute(
            "SELECT id, stored_path, original_name, sha256, file_size "
            "FROM documents WHERE project_id=? ORDER BY id",
            (project_id,),
        ).fetchall()
        rows = con.execute(
            """SELECT d.id AS document_id, d.original_name, t.locator, t.text
               FROM document_text t
               JOIN documents d ON d.id=t.document_id
               WHERE d.project_id=?
               ORDER BY d.original_name, t.id""",
            (project_id,),
        ).fetchall()

    # Не выдаём старые фрагменты, если сохранённый файл изменился или исчез.
    # Для старых записей без SHA-256 сохраняем обратную совместимость.
    for document in documents:
        stored_file = Path(document["stored_path"])
        if not stored_file.is_file():
            raise DocumentProcessingError(
                f"Файл «{document['original_name']}» не найден. "
                "Поиск остановлен, чтобы не показывать устаревшие сведения."
            )
        if document["sha256"]:
            actual_hash = document_storage.calculate_sha256(stored_file)
            if actual_hash.lower() != str(document["sha256"]).lower():
                raise DocumentProcessingError(
                    f"Файл «{document['original_name']}» изменился после индексации. "
                    "Повтори извлечение текста перед поиском."
                )
        if (document["file_size"] is not None
                and stored_file.stat().st_size != document["file_size"]):
            raise DocumentProcessingError(
                f"Размер файла «{document['original_name']}» изменился после индексации. "
                "Повтори извлечение текста перед поиском."
            )
    # Python casefold корректно обрабатывает кириллицу; SQLite LOWER этого не гарантирует.
    matches = []
    for row in rows:
        normalized = row["text"].casefold()
        if all(term.casefold() in normalized for term in terms):
            matches.append(dict(row))
            if len(matches) >= maximum:
                break
    return matches
