import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.ocr_table_extraction import rows_from_tesseract_data
from app.ks2_parser import parse_ks2_segments


def tsv(words):
    data = {key: [] for key in (
        "text", "left", "top", "width", "height",
        "block_num", "par_num", "line_num",
    )}
    for line, tokens in enumerate(words, 1):
        for token, left, width in tokens:
            data["text"].append(token)
            data["left"].append(left)
            data["top"].append(line * 30)
            data["width"].append(width)
            data["height"].append(14)
            data["block_num"].append(1)
            data["par_num"].append(1)
            data["line_num"].append(line)
    return data


class OCRTableExtractionTests(unittest.TestCase):
    def test_geometry_reconstructs_header_and_data_row(self):
        data = tsv([
            [("Шифр", 10, 28), ("Наименование", 110, 82),
             ("Ед. изм.", 310, 42), ("Количество", 410, 70)],
            [("5.3.1", 10, 32), ("Устройство", 110, 65),
             ("покрытия", 180, 62), ("м2", 310, 16), ("45", 410, 15)],
        ])
        segments = rows_from_tesseract_data(data, 4)
        parsed = parse_ks2_segments(segments, 700)

        self.assertEqual(len(segments), 2)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["item_code"], "5.3.1")
        self.assertEqual(parsed[0]["description"], "Устройство покрытия")
        self.assertEqual(parsed[0]["quantity"], "45")
        self.assertEqual(parsed[0]["source_locator"], "страница 4, таблица OCR, строка 2")
        self.assertTrue(parsed[0]["review_required"])

    def test_normal_word_spacing_is_not_split_into_columns(self):
        data = tsv([
            [("Устройство", 10, 65), ("бетонной", 82, 55),
             ("подготовки", 145, 75)],
        ])
        self.assertEqual(rows_from_tesseract_data(data, 1), [])

    def test_missing_coordinates_are_rejected(self):
        self.assertEqual(rows_from_tesseract_data({"text": ["тест"]}, 1), [])

    def test_rows_with_too_few_columns_are_rejected(self):
        data = tsv([[("5.1.1", 10, 30), ("Бетон", 110, 35), ("м3", 310, 15)]])
        self.assertEqual(rows_from_tesseract_data(data, 1), [])


if __name__ == "__main__":
    unittest.main()
