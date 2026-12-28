import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import ks2_duplicate_detector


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

    def test_short_document_is_not_fingerprinted(self):
        self.assertIsNone(
            ks2_duplicate_detector.fingerprint_ks2_segments(
                [{"locator": "страница 1", "text": "КС-2 № 1"}], "КС-2.pdf"
            )
        )


if __name__ == "__main__":
    unittest.main()
