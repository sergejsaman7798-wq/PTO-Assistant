import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import ks2_duplicate_detector
from app.document_processing import DocumentProcessingError


class KS2DuplicateDetectorTests(unittest.TestCase):
    def setUp(self):
        self.text = (
            "Акт о приёмке выполненных работ КС-2 № 17 от 30.11.2026. "
            "Подрядчик ООО Строитель, заказчик ООО Заказчик. "
            "Объект строительства: производственный корпус. "
            "Устройство бетонной подготовки, объём выполненных работ 125,50 м3. "
            "Работы выполнены в соответствии с проектной документацией и условиями договора."
        )

    def test_pdf_metadata_and_filename_do_not_affect_text_fingerprint(self):
        first = [{"locator": "страница 1", "text": self.text}]
        second = [{"locator": "page 9 / table 3", "text": self.text.replace("  ", "   ")}]
        self.assertEqual(
            ks2_duplicate_detector.fingerprint_ks2_segments(first, "КС-2.pdf"),
            ks2_duplicate_detector.fingerprint_ks2_segments(second, "scan_final_copy.pdf"),
        )

    def test_normalization_ignores_unicode_compatibility_and_punctuation(self):
        first = [{"locator": "строка 1", "text": self.text}]
        second = [{"locator": "строка 99", "text": self.text.replace("№ 17", "№ 17").replace(",", ", ")}]
        self.assertEqual(
            ks2_duplicate_detector.fingerprint_ks2_segments(first),
            ks2_duplicate_detector.fingerprint_ks2_segments(second),
        )

    def test_different_ks2_content_has_different_fingerprint(self):
        first = [{"locator": "страница 1", "text": self.text}]
        changed = self.text.replace("125,50", "126,50")
        second = [{"locator": "страница 1", "text": changed}]
        self.assertNotEqual(
            ks2_duplicate_detector.fingerprint_ks2_segments(first),
            ks2_duplicate_detector.fingerprint_ks2_segments(second),
        )

    def test_non_ks2_document_is_not_fingerprinted(self):
        ordinary = [{"locator": "страница 1", "text": self.text.replace("КС-2", "Счёт-фактура").replace("Акт о приёмке выполненных работ", "Счёт-фактура")}]
        self.assertIsNone(ks2_duplicate_detector.fingerprint_ks2_segments(ordinary, "invoice.pdf"))

    def test_filename_ks2_marker_does_not_classify_unrelated_content(self):
        ordinary = [{
            "locator": "страница 1",
            "text": (
                "Счёт на оплату № 17 от 30.11.2026. "
                "Поставщик ООО Поставщик, покупатель ООО Покупатель. "
                "Оплата поставки строительных материалов по договору подряда."
            ),
        }]
        self.assertIsNone(
            ks2_duplicate_detector.fingerprint_ks2_segments(
                ordinary, "КС-2_скан.pdf"
            )
        )

    def test_logical_duplicate_check_fails_when_stored_document_integrity_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "incoming.pdf"
            source.write_bytes(b"incoming file")
            stored = Path(temp_dir) / "stored.pdf"
            stored.write_bytes(b"stored file")
            row = {
                "id": 42,
                "stored_path": str(stored),
                "original_name": "КС-2.pdf",
            }
            segments = [{"locator": "страница 1", "text": self.text}]
            with (
                patch.object(ks2_duplicate_detector.document_processing,
                             "supports_text_extraction", return_value=True),
                patch.object(ks2_duplicate_detector.document_processing,
                             "extract_document", return_value=segments),
                patch.object(ks2_duplicate_detector.document_processing,
                             "extract_stored_document",
                             side_effect=DocumentProcessingError("checksum mismatch")) as verify,
                patch.object(ks2_duplicate_detector.db, "list_documents",
                             return_value=[row]),
            ):
                with self.assertRaisesRegex(DocumentProcessingError, "checksum mismatch"):
                    ks2_duplicate_detector.find_logical_duplicates(1, source)
            verify.assert_called_once_with(42)

    def test_logical_duplicate_check_fails_when_stored_document_is_missing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "incoming.pdf"
            source.write_bytes(b"incoming file")
            missing = Path(temp_dir) / "missing.pdf"
            row = {
                "id": 43,
                "stored_path": str(missing),
                "original_name": "КС-2.pdf",
            }
            segments = [{"locator": "страница 1", "text": self.text}]
            with (
                patch.object(ks2_duplicate_detector.document_processing,
                             "supports_text_extraction", return_value=True),
                patch.object(ks2_duplicate_detector.document_processing,
                             "extract_document", return_value=segments),
                patch.object(ks2_duplicate_detector.db, "list_documents",
                             return_value=[row]),
            ):
                with self.assertRaisesRegex(DocumentProcessingError, "ID 43"):
                    ks2_duplicate_detector.find_logical_duplicates(1, source)

    def test_logical_duplicate_check_fails_for_unsupported_source_format(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "incoming.bin"
            source.write_bytes(b"ordinary attachment")
            with patch.object(
                ks2_duplicate_detector.document_processing,
                "supports_text_extraction",
                return_value=False,
            ):
                with self.assertRaisesRegex(
                    DocumentProcessingError, "не поддерживает извлечение текста"
                ):
                    ks2_duplicate_detector.find_logical_duplicates(1, source)

    def test_logical_duplicate_check_fails_for_unsupported_stored_document(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "incoming.pdf"
            source.write_bytes(b"incoming file")
            stored = Path(temp_dir) / "legacy.bin"
            stored.write_bytes(b"opaque stored attachment")
            with sqlite3.connect(":memory:") as connection:
                connection.row_factory = sqlite3.Row
                connection.execute(
                    "CREATE TABLE documents (id INTEGER, stored_path TEXT, original_name TEXT)"
                )
                connection.execute(
                    "INSERT INTO documents VALUES (?, ?, ?)",
                    (44, str(stored), "legacy_attachment.bin"),
                )
                row = connection.execute("SELECT * FROM documents").fetchone()
            segments = [{"locator": "страница 1", "text": self.text}]

            def supports(path):
                return Path(path).suffix.lower() == ".pdf"

            with (
                patch.object(ks2_duplicate_detector.document_processing,
                             "supports_text_extraction", side_effect=supports),
                patch.object(ks2_duplicate_detector.document_processing,
                             "extract_document", return_value=segments),
                patch.object(ks2_duplicate_detector.document_processing,
                             "extract_stored_document") as verify,
                patch.object(ks2_duplicate_detector.db, "list_documents",
                             return_value=[row]),
            ):
                with self.assertRaisesRegex(
                    DocumentProcessingError, "ID 44.*не поддерживает извлечение текста"
                ):
                    ks2_duplicate_detector.find_logical_duplicates(1, source)
            verify.assert_not_called()

    def test_logical_duplicate_check_fails_when_source_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "incoming.pdf"
            source.write_bytes(b"incoming file")
            with (
                patch.object(ks2_duplicate_detector.document_processing,
                             "supports_text_extraction", return_value=True),
                patch.object(ks2_duplicate_detector.document_processing,
                             "extract_document",
                             side_effect=DocumentProcessingError("source read error")),
            ):
                with self.assertRaisesRegex(DocumentProcessingError, "source read error"):
                    ks2_duplicate_detector.find_logical_duplicates(1, source)

    def test_short_document_is_not_fingerprinted(self):
        self.assertIsNone(
            ks2_duplicate_detector.fingerprint_ks2_segments(
                [{"locator": "страница 1", "text": "КС-2 № 1"}], "КС-2.pdf"
            )
        )


if __name__ == "__main__":
    unittest.main()
