import os
import hashlib
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app import database as db
from app import document_processing
from app import contract_parser


class DocumentProcessingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_values = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = self.root / "app-data"
        db.FILES_DIR = db.APP_DIR / "Файлы объектов"
        db.DB_PATH = db.APP_DIR / "pto_assistant.sqlite3"
        db.init_db()
        self.project_id = db.add_project("Объект для анализа")
        self.docs_dir = db.FILES_DIR / "project"
        self.docs_dir.mkdir(parents=True)

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old_values
        self.temp.cleanup()

    def _add_document(self, path):
        content = path.read_bytes()
        return db.add_document(
            self.project_id, path.name, path,
            sha256=hashlib.sha256(content).hexdigest(),
            file_size=len(content),
            file_extension=path.suffix,
        )

    def test_txt_extraction_keeps_line_locations(self):
        path = self.docs_dir / "акт.txt"
        path.write_text("Первый раздел\nАОСР на бетонные работы\n", encoding="utf-8")
        parts = document_processing.extract_document(path)
        self.assertEqual(parts[1]["locator"], "строка 2")
        self.assertIn("АОСР", parts[1]["text"])

    def test_docx_extracts_paragraphs_and_tables(self):
        from docx import Document
        path = self.docs_dir / "проект.docx"
        doc = Document()
        doc.add_paragraph("Шифр проекта ABC-123")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Бетон"
        table.cell(0, 1).text = "В25"
        doc.save(path)
        parts = document_processing.extract_document(path)
        self.assertTrue(any("ABC-123" in part["text"] for part in parts))
        self.assertTrue(any("Бетон" in part["text"] and "В25" in part["text"] for part in parts))

    def test_xlsx_extracts_sheet_and_row(self):
        from openpyxl import Workbook
        path = self.docs_dir / "объёмы.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Ведомость"
        sheet.append(["Наименование", "Количество"])
        sheet.append(["Арматура А500С", 125.5])
        workbook.save(path)
        parts = document_processing.extract_document(path)
        found = next(part for part in parts if "А500С" in part["text"])
        self.assertEqual(found["locator"], "лист «Ведомость», строка 2")
        self.assertIn("125.5", found["text"])

    def test_xlsx_contract_table_preserves_empty_interior_columns(self):
        from openpyxl import Workbook
        path = self.docs_dir / "смета-с-пустой-колонкой.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Смета"
        sheet.append(["Шифр позиции", "Наименование работ", "Примечание",
                      "Ед. изм.", "Количество по договору"])
        sheet.append(["1.2", "Устройство бетонной подготовки", None, "м3", 15.5])
        workbook.save(path)

        segments = document_processing.extract_document(path)
        row = next(part for part in segments if "Устройство бетонной подготовки" in part["text"])
        self.assertIn(" | | ", row["text"])

        candidates = contract_parser.parse_contract_segments(segments, 42)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["item_code"], "1.2")
        self.assertEqual(candidates[0]["description"], "Устройство бетонной подготовки")
        self.assertEqual(candidates[0]["unit"], "м3")
        self.assertEqual(candidates[0]["quantity"], "15.5")
        self.assertEqual(candidates[0]["source_locator"], "лист «Смета», строка 2")

    def test_index_and_project_search_return_source_location(self):
        path = self.docs_dir / "акт.txt"
        path.write_text("Скрытые работы: устройство монолитного фундамента", encoding="utf-8")
        document_id = self._add_document(path)
        result = document_processing.index_document(document_id)
        self.assertEqual(result["segments"], 1)
        matches = document_processing.search_project_documents(self.project_id, "монолитного фундамента")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["original_name"], "акт.txt")
        self.assertEqual(matches[0]["locator"], "строка 1")

    def test_image_ocr_returns_source_locator(self):
        from PIL import Image
        path = self.docs_dir / "scan.png"
        Image.new("RGB", (20, 20), "white").save(path)
        with patch("app.document_processing._ocr_image", return_value="АОСР бетонные работы"):
            parts = document_processing.extract_document(path)
        self.assertEqual(parts[0]["locator"], "изображение")
        self.assertIn("АОСР", parts[0]["text"])

    def test_multipage_tiff_ocr_preserves_frame_locations(self):
        from PIL import Image
        path = self.docs_dir / "scans.tiff"
        first = Image.new("RGB", (20, 20), "white")
        second = Image.new("RGB", (20, 20), "white")
        first.save(path, save_all=True, append_images=[second])
        with patch("app.document_processing._ocr_image", side_effect=["Первая страница", "Вторая страница"]):
            parts = document_processing.extract_document(path)
        self.assertEqual([part["locator"] for part in parts], ["кадр 1", "кадр 2"])

    def test_scanned_pdf_page_uses_local_ocr(self):
        from pypdf import PdfWriter
        path = self.docs_dir / "scan.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        with path.open("wb") as stream:
            writer.write(stream)
        with patch("app.document_processing._ocr_pdf_page", return_value="Исполнительная схема"):
            parts = document_processing.extract_document(path)
        self.assertEqual(parts[0]["locator"], "страница 1")
        self.assertIn("Исполнительная схема", parts[0]["text"])

    def test_ocr_uses_bundled_engine_and_russian_language(self):
        from PIL import Image
        path = self.docs_dir / "scan.png"
        Image.new("RGB", (20, 20), "white").save(path)
        engine = self.root / "Tesseract-OCR" / "tesseract.exe"
        engine.parent.mkdir(parents=True)
        engine.write_bytes(b"test executable placeholder")
        tessdata = engine.parent / "tessdata"
        tessdata.mkdir()
        with patch("app.document_processing._tesseract_paths", return_value=(engine, tessdata)), \
             patch("pytesseract.get_languages", return_value=["eng", "rus"]), \
             patch("pytesseract.image_to_string", return_value="Тест OCR") as recognize:
            text = document_processing._ocr_image(path)
        self.assertEqual(text, "Тест OCR")
        self.assertEqual(recognize.call_args.kwargs["lang"], "rus+eng")
        self.assertEqual(os.environ.get("TESSDATA_PREFIX"), str(tessdata))
        self.assertEqual(recognize.call_args.kwargs["config"], "")

    def test_real_tesseract_ocr_when_engine_is_available(self):
        from PIL import Image, ImageDraw
        import pytesseract
        try:
            executable, tessdata = document_processing._tesseract_paths()
            # A previous mocked OCR test may have left pytesseract's global
            # executable pointed at a temporary fixture; restore the real engine.
            pytesseract.pytesseract.tesseract_cmd = str(executable)
            if tessdata:
                os.environ["TESSDATA_PREFIX"] = str(tessdata)
            config = ""
            languages = pytesseract.get_languages(config=config)
        except Exception as exc:
            self.skipTest(f"Tesseract OCR is not installed: {exc}")
        if "rus" not in languages or "eng" not in languages:
            self.skipTest("Russian and English Tesseract models are required for integration test")
        path = self.docs_dir / "ocr-smoke.png"
        image = Image.new("RGB", (500, 100), "white")
        ImageDraw.Draw(image).text((12, 25), "ACT 123", fill="black")
        image.save(path)
        recognized = document_processing._ocr_image(path).upper()
        self.assertIn("123", recognized)

    def test_pdf_page_renderer_passes_bitmap_to_ocr(self):
        from PIL import Image
        class Bitmap:
            def to_pil(self):
                return Image.new("RGB", (10, 10), "white")
        class Page:
            def render(self, scale):
                self.assert_scale = scale
                return Bitmap()
        with patch("app.document_processing._ocr_image", return_value="Распознанная страница") as recognize:
            text = document_processing._ocr_pdf_page(Page())
        self.assertEqual(text, "Распознанная страница")
        self.assertEqual(recognize.call_count, 1)

    def test_text_extraction_format_support_is_case_insensitive(self):
        self.assertTrue(document_processing.supports_text_extraction("Смета.PDF"))
        self.assertTrue(document_processing.supports_text_extraction("паспорт.docx"))
        self.assertFalse(document_processing.supports_text_extraction("чертёж.dwg"))
        self.assertFalse(document_processing.supports_text_extraction("архив"))

    def test_unsupported_format_is_rejected(self):
        path = self.docs_dir / "drawing.dwg"
        path.write_bytes(b"image")
        with self.assertRaises(document_processing.DocumentProcessingError):
            document_processing.extract_document(path)


    def test_verify_stored_document_rejects_modified_file(self):
        import hashlib
        path = self.docs_dir / "ручной-источник-изменён.txt"
        path.write_text("Исходный документ", encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        document_id = db.add_document(
            self.project_id, path.name, path,
            sha256=digest, file_size=path.stat().st_size,
            file_extension=path.suffix,
        )
        path.write_text("Изменённый документ", encoding="utf-8")

        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "(?i)(размер файла|контрольная сумма)"
        ):
            document_processing.verify_stored_document(document_id)

    def test_verify_stored_document_requires_review_for_legacy_file_without_hash(self):
        path = self.docs_dir / "старый-документ-без-хеша.txt"
        path.write_text("Содержимое старого исходного документа", encoding="utf-8")
        document_id = db.add_document(
            self.project_id, path.name, path, file_extension=path.suffix
        )

        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "(?i)контрольная сумма ранее не сохранялась"
        ):
            document_processing.verify_stored_document(document_id)

        with db.connect() as con:
            row = con.execute(
                "SELECT sha256, file_size FROM documents WHERE id=?", (document_id,)
            ).fetchone()
        self.assertEqual(row["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(row["file_size"], path.stat().st_size)

        # Once the engineer has compared the legacy file with the original,
        # subsequent checks can verify it against the newly recorded baseline.
        self.assertEqual(document_processing.verify_stored_document(document_id), path)

    def test_verify_stored_document_rejects_missing_file(self):
        path = self.docs_dir / "ручной-источник-отсутствует.txt"
        path.write_text("Исходный документ", encoding="utf-8")
        document_id = self._add_document(path)
        path.unlink()

        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "не найден"
        ):
            document_processing.verify_stored_document(document_id)

    def test_verify_stored_document_accepts_intact_unsupported_format(self):
        import hashlib
        path = self.docs_dir / "чертёж.dwg"
        path.write_bytes(b"valid stored drawing bytes")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        document_id = db.add_document(
            self.project_id, path.name, path,
            sha256=digest, file_size=path.stat().st_size,
            file_extension=path.suffix,
        )

        verified_path = document_processing.verify_stored_document(document_id)

        self.assertEqual(verified_path, path)
        self.assertTrue(verified_path.is_file())
        self.assertFalse(document_processing.supports_text_extraction(verified_path))

    def test_stored_document_extraction_rejects_modified_file(self):
        import hashlib
        path = self.docs_dir / "изменённый-источник.txt"
        path.write_text("Исходное содержимое КС-2", encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        document_id = db.add_document(
            self.project_id, path.name, path,
            sha256=digest, file_size=path.stat().st_size,
            file_extension=".txt",
        )
        path.write_text("Подменённое содержимое КС-2", encoding="utf-8")

        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "(?i)(размер файла|контрольная сумма)"
        ):
            document_processing.extract_stored_document(document_id)

    def test_stored_document_extraction_rejects_missing_file(self):
        path = self.docs_dir / "отсутствующий-источник.txt"
        path.write_text("Исходное содержимое", encoding="utf-8")
        document_id = self._add_document(path)
        path.unlink()

        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "не найден"
        ):
            document_processing.extract_stored_document(document_id)

    def test_stored_document_extraction_preserves_source_locator(self):
        path = self.docs_dir / "проверенный-источник.txt"
        path.write_text("Первая строка\nСтрока КС-2", encoding="utf-8")
        document_id = self._add_document(path)

        segments = document_processing.extract_stored_document(document_id)

        self.assertEqual(segments[1]["locator"], "строка 2")
        self.assertEqual(segments[1]["text"], "Строка КС-2")

    def test_index_rejects_file_hash_mismatch_and_preserves_previous_index(self):
        import hashlib
        path = self.docs_dir / "проверка-хеша.txt"
        original = "Подтверждённое содержимое документа"
        path.write_text(original, encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        document_id = db.add_document(
            self.project_id, path.name, path,
            sha256=digest, file_size=path.stat().st_size,
            file_extension=".txt",
        )
        document_processing.index_document(document_id)

        path.write_text("Подменённое содержимое документа", encoding="utf-8")
        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "Контрольная сумма"
        ):
            document_processing.index_document(document_id)

        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "изменился после индексации"
        ):
            document_processing.search_project_documents(
                self.project_id, "подтверждённое содержимое"
            )

    def test_index_rejects_missing_stored_file(self):
        path = self.docs_dir / "missing.txt"
        path.write_text("Документ для проверки", encoding="utf-8")
        document_id = self._add_document(path)
        path.unlink()

        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "не найден"
        ):
            document_processing.index_document(document_id)

    def test_failed_reindex_preserves_previous_search_index(self):
        path = self.docs_dir / "акт.txt"
        path.write_text("Исходный текст исполнительной документации", encoding="utf-8")
        document_id = self._add_document(path)
        document_processing.index_document(document_id)

        path.write_text("", encoding="utf-8")
        with self.assertRaises(document_processing.DocumentProcessingError):
            document_processing.index_document(document_id)

        # Search must refuse a changed source instead of exposing stale indexed text.
        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "изменился после индексации|изменился"
        ):
            document_processing.search_project_documents(
                self.project_id, "исходный исполнительной"
            )

        # A failed reindex must nevertheless leave the previous index intact.
        with db.connect() as con:
            indexed = con.execute(
                "SELECT text FROM document_text WHERE document_id=? ORDER BY id",
                (document_id,),
            ).fetchall()
        self.assertEqual(
            [row["text"] for row in indexed],
            ["Исходный текст исполнительной документации"],
        )

    def test_search_is_case_insensitive_and_scoped_to_project(self):
        own_path = self.docs_dir / "own.txt"
        own_path.write_text("АОСР БЕТОННЫЕ РАБОТЫ", encoding="utf-8")
        own_id = self._add_document(own_path)
        document_processing.index_document(own_id)

        other_project_id = db.add_project("Другой объект")
        other_path = self.docs_dir / "other.txt"
        other_path.write_text("АОСР БЕТОННЫЕ РАБОТЫ", encoding="utf-8")
        other_id = db.add_document(
            other_project_id, other_path.name, other_path, file_extension=".txt"
        )
        document_processing.index_document(other_id)

        matches = document_processing.search_project_documents(
            self.project_id, "аоср бетонные"
        )
        self.assertEqual([row["document_id"] for row in matches], [own_id])
        self.assertEqual(
            document_processing.search_project_documents(other_project_id, "АОСР"),
            [dict(row) for row in document_processing.search_project_documents(
                other_project_id, "аоср"
            )]
        )

    def test_search_rejects_stale_index_when_stored_file_changes(self):
        path = self.docs_dir / "изменённый.txt"
        path.write_text("Первоначальный текст документа", encoding="utf-8")
        import hashlib
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        document_id = db.add_document(
            self.project_id, path.name, path,
            sha256=digest, file_size=path.stat().st_size,
            file_extension=".txt",
        )
        document_processing.index_document(document_id)

        path.write_text("Новое содержимое документа", encoding="utf-8")

        with self.assertRaisesRegex(
            document_processing.DocumentProcessingError, "изменился после индексации"
        ):
            document_processing.search_project_documents(
                self.project_id, "первоначальный текст"
            )

    def test_document_deletion_cascades_to_search_index(self):
        path = self.docs_dir / "удаляемый.txt"
        path.write_text("Документ для проверки очистки индекса", encoding="utf-8")
        document_id = self._add_document(path)
        document_processing.index_document(document_id)
        self.assertTrue(
            document_processing.search_project_documents(self.project_id, "очистки")
        )

        with db.connect() as con:
            con.execute("DELETE FROM documents WHERE id=?", (document_id,))

        self.assertEqual(
            document_processing.search_project_documents(self.project_id, "очистки"),
            []
        )
        with db.connect() as con:
            count = con.execute(
                "SELECT COUNT(*) FROM document_text WHERE document_id=?",
                (document_id,)
            ).fetchone()[0]
        self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
