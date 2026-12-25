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

    def test_exact_contract_match_remains_unapproved(self):
        data = tsv([
            [("Шифр", 10, 28), ("Наименование", 110, 82),
             ("Ед. изм.", 310, 42), ("Количество", 410, 70)],
            [("5.3.1", 10, 32), ("Устройство", 110, 65),
             ("покрытия", 180, 62), ("м2", 310, 16), ("45", 410, 15)],
        ])
        segments = rows_from_tesseract_data(data, 7)
        contract_items = [{
            "item_id": 91,
            "item_code": "5.3.1",
            "description": "Устройство покрытия",
            "unit": "м2",
        }]

        rows = parse_ks2_segments(segments, 701, contract_items)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["suggested_item_id"], 91)
        self.assertEqual(rows[0]["match"], "exact_code_and_unit")
        self.assertEqual(rows[0]["status"], "needs_review")
        self.assertTrue(rows[0]["review_required"])

    def test_unit_mismatch_does_not_suggest_contract_position(self):
        data = tsv([
            [("Шифр", 10, 28), ("Наименование", 110, 82),
             ("Ед. изм.", 310, 42), ("Количество", 410, 70)],
            [("5.3.1", 10, 32), ("Устройство", 110, 65),
             ("покрытия", 180, 62), ("м3", 310, 16), ("45", 410, 15)],
        ])
        segments = rows_from_tesseract_data(data, 8)
        contract_items = [{
            "item_id": 92,
            "item_code": "5.3.1",
            "description": "Устройство покрытия",
            "unit": "м2",
        }]

        rows = parse_ks2_segments(segments, 702, contract_items)

        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["suggested_item_id"])
        self.assertEqual(rows[0]["match"], "unit_mismatch")
        self.assertEqual(rows[0]["status"], "needs_review")

    def test_cells_in_different_tesseract_blocks_join_by_visual_row(self):
        data = tsv([
            [("Шифр", 10, 28), ("Наименование", 110, 82),
             ("Ед. изм.", 310, 42), ("Количество", 410, 70)],
            [("5.3.1", 10, 32), ("Устройство", 110, 65),
             ("покрытия", 180, 62), ("м2", 310, 16), ("45", 410, 15)],
        ])
        # Tesseract sometimes puts cells of one visual row into separate blocks.
        for index in range(len(data["text"])):
            data["block_num"][index] = index + 1
            data["par_num"][index] = index + 10
            data["line_num"][index] = index + 20
            data["top"][index] += (index % 3) * 2

        segments = rows_from_tesseract_data(data, 9)
        rows = parse_ks2_segments(segments, 703)

        self.assertEqual(len(segments), 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "Устройство покрытия")
        self.assertEqual(rows[0]["quantity"], "45")

    def test_compact_adjacent_rows_are_not_merged(self):
        data = tsv([
            [("Шифр", 10, 28), ("Наименование", 110, 82),
             ("Ед. изм.", 310, 42), ("Количество", 410, 70)],
            [("5.3.1", 10, 32), ("Устройство", 110, 65),
             ("покрытия", 180, 62), ("м2", 310, 16), ("45", 410, 15)],
            [("5.3.2", 10, 32), ("Монтаж", 110, 45),
             ("опалубки", 160, 62), ("м2", 310, 16), ("32", 410, 15)],
        ])
        # Simulate a compact scan: row baselines are close, but distinct.
        header_count = 4
        first_data_count = 5
        for index in range(header_count, header_count + first_data_count):
            data["top"][index] = 44
        for index in range(header_count + first_data_count, len(data["text"])):
            data["top"][index] = 60

        segments = rows_from_tesseract_data(data, 10)
        rows = parse_ks2_segments(segments, 704)

        self.assertEqual(len(segments), 3)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["item_code"] for row in rows], ["5.3.1", "5.3.2"])
        self.assertEqual([row["quantity"] for row in rows], ["45", "32"])
        self.assertEqual(rows[0]["source_locator"], "страница 10, таблица OCR, строка 2")
        self.assertEqual(rows[1]["source_locator"], "страница 10, таблица OCR, строка 3")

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
