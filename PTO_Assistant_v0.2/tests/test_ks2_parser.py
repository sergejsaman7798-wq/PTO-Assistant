import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import ks2_parser


class KS2ParserTests(unittest.TestCase):
    def test_parses_headered_table_and_preserves_source(self):
        segments = [{
            "locator": "лист «КС-2», строка 1",
            "text": "№ п/п | Шифр | Наименование работ | Ед. изм. | Количество\n"
                    "1 | 1.2.3 | Устройство бетонной подготовки | м3 | 1 234,560",
        }]
        rows = ks2_parser.parse_ks2_segments(segments, 42)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["source_document_id"], 42)
        self.assertEqual(row["source_locator"], "лист «КС-2», строка 1")
        self.assertEqual(row["item_code"], "1.2.3")
        self.assertEqual(row["quantity"], "1234.56")
        self.assertEqual(row["status"], "needs_review")
        self.assertTrue(row["review_required"])

    def test_keeps_header_between_spreadsheet_row_segments(self):
        segments = [
            {"locator": "лист «Объёмы», строка 1",
             "text": "№ п/п | Шифр позиции | Наименование работ | Ед. изм. | Количество"},
            {"locator": "лист «Объёмы», строка 2",
             "text": "1 | 2.4.1 | Разработка грунта | м3 | 18,5"},
            {"locator": "лист «Объёмы», строка 3",
             "text": "2 | 2.4.2 | Обратная засыпка | м3 | 7"},
        ]
        rows = ks2_parser.parse_ks2_segments(segments, 21)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["item_code"], "2.4.1")
        self.assertEqual(rows[0]["description"], "Разработка грунта")
        self.assertEqual(rows[1]["item_code"], "2.4.2")
        self.assertEqual(rows[1]["quantity"], "7")

    def test_resets_header_between_spreadsheet_sheets(self):
        segments = [
            {"locator": "лист «А», строка 1",
             "text": "Шифр позиции | Наименование работ | Ед. изм. | Количество"},
            {"locator": "лист «А», строка 2",
             "text": "1.1 | Бетон | м3 | 10"},
            {"locator": "лист «Б», строка 1",
             "text": "1 | Текст не является шифром | м3 | 5"},
        ]
        rows = ks2_parser.parse_ks2_segments(segments, 22)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item_code"], "1.1")

    def test_skips_rows_after_ambiguous_header_mapping(self):
        segments = [{
            "locator": "лист «КС-2», строка 1",
            "text": "Наименование / единица измерения | Количество\n"
                    "Бетонная подготовка | м3 | 15",
        }]
        self.assertEqual(ks2_parser.parse_ks2_segments(segments, 42), [])

    def test_skips_header_with_duplicate_description_columns(self):
        segments = [{
            "locator": "лист «КС-2», строка 1",
            "text": "Наименование | Наименование работ | Ед. изм. | Количество\n"
                    "Бетонная подготовка | Бетонная подготовка | м3 | 15",
        }]
        self.assertEqual(ks2_parser.parse_ks2_segments(segments, 42), [])

    def test_parses_simple_delimited_row_without_header(self):
        segments = [{"locator": "таблица 1, строка 8",
                     "text": "2.1 | Монтаж арматуры А500С | т | 12,75"}]
        rows = ks2_parser.parse_ks2_segments(segments, 7)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "Монтаж арматуры А500С")
        self.assertEqual(rows[0]["quantity"], "12.75")

    def test_row_sequence_number_is_not_mistaken_for_item_code(self):
        segments = [{"locator": "строка 4",
                     "text": "1 | Устройство бетона | м3 | 15"}]
        self.assertEqual(ks2_parser.parse_ks2_segments(segments, 3), [])

    def test_exact_code_and_unit_only_suggests_manual_match(self):
        items = [{"item_id": 9, "item_code": "1.2", "description": "Бетон",
                  "unit": "м3"}]
        rows = ks2_parser.parse_ks2_segments(
            [{"locator": "строка 4", "text": "1.2 | Бетонная подготовка | м3 | 15"}],
            3, items
        )
        self.assertEqual(rows[0]["suggested_item_id"], 9)
        self.assertEqual(rows[0]["match"], "exact_code_and_unit")
        self.assertTrue(rows[0]["review_required"])

    def test_unit_mismatch_never_suggests_contract_item(self):
        items = [{"item_id": 9, "item_code": "1.2", "description": "Бетон",
                  "unit": "м3"}]
        rows = ks2_parser.parse_ks2_segments(
            [{"locator": "строка 4", "text": "1.2 | Бетон | т | 15"}],
            3, items
        )
        self.assertIsNone(rows[0]["suggested_item_id"])
        self.assertEqual(rows[0]["match"], "unit_mismatch")

    def test_square_and_cubic_units_are_not_treated_as_equal(self):
        items = [{"item_id": 9, "item_code": "1.2", "description": "Площадь",
                  "unit": "м²"}]
        rows = ks2_parser.parse_ks2_segments(
            [{"locator": "строка 4", "text": "1.2 | Площадь | м³ | 15"}],
            3, items
        )
        self.assertIsNone(rows[0]["suggested_item_id"])
        self.assertEqual(rows[0]["match"], "unit_mismatch")

    def test_different_nonempty_code_does_not_fall_back_to_description_match(self):
        items = [{
            "item_id": 41, "item_code": "1.2", 
            "description": "Устройство бетонной подготовки", "unit": "м3",
        }]
        rows = ks2_parser.parse_ks2_segments(
            [{"locator": "строка 6",
              "text": "1.3 | Устройство бетонной подготовки | м3 | 15"}],
            3, items
        )
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["suggested_item_id"])
        self.assertEqual(rows[0]["match"], "code_not_found")

    def test_ambiguous_code_is_not_matched(self):
        items = [
            {"item_id": 9, "item_code": "1.2", "description": "Бетон", "unit": "м3"},
            {"item_id": 10, "item_code": "1.2", "description": "Бетон иной", "unit": "м3"},
        ]
        rows = ks2_parser.parse_ks2_segments(
            [{"locator": "строка 4", "text": "1.2 | Бетон | м3 | 15"}],
            3, items
        )
        self.assertIsNone(rows[0]["suggested_item_id"])
        self.assertEqual(rows[0]["match"], "ambiguous_code")

    def test_rejects_invalid_nonpositive_and_total_rows(self):
        segments = [{"locator": "таблица 1",
                     "text": "№ | Наименование | Ед. изм. | Количество\n"
                             "1 | Бетон | м3 | -2\n"
                             "2 | Арматура | т | много\n"
                             "3 | Итого | м3 | 100"}]
        self.assertEqual(ks2_parser.parse_ks2_segments(segments, 1), [])

    def test_ignores_subtotal_and_informational_rows_with_suffixes(self):
        segments = [{
            "locator": "таблица 1, строка 1",
            "text": "Шифр | Наименование работ | Ед. изм. | Количество\n"
                    "1.1 | Бетонная подготовка | м3 | 12\n"
                    " | Итого по разделу 1 | м3 | 12\n"
                    " | Всего по смете | м3 | 12\n"
                    " | В том числе материалы | т | 2\n"
                    " | Справочно по объекту | шт | 1",
        }]
        rows = ks2_parser.parse_ks2_segments(segments, 88)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "Бетонная подготовка")
        self.assertEqual(rows[0]["quantity"], "12")

    def test_number_parser_accepts_decimal_comma_and_dot(self):
        self.assertEqual(ks2_parser.parse_quantity("1 234,50"), "1234.5")
        self.assertEqual(ks2_parser.parse_quantity("12.75"), "12.75")
        self.assertIsNone(ks2_parser.parse_quantity("1,2,3"))
        self.assertIsNone(ks2_parser.parse_quantity("0"))
        self.assertIsNone(ks2_parser.parse_quantity("-1"))

    def test_number_parser_rejects_non_ascii_digits(self):
        for value in ("１２３", "١٢٣", "１２３.４", "1٢3"):
            with self.subTest(value=value):
                self.assertIsNone(ks2_parser.parse_quantity(value))

    def test_number_parser_rejects_non_ascii_digits_in_item_codes(self):
        for code in ("１.２", "١.٢"):
            with self.subTest(code=code):
                rows = ks2_parser.parse_ks2_segments(
                    [{"locator": "строка 4", "text": f"{code} | Бетон | м3 | 15"}], 3
                )
                self.assertEqual(rows[0]["item_code"], "")

    def test_number_parser_preserves_large_decimal_precision(self):
        value = "12345678901234567890123456789.12345678901234567890123456789"
        self.assertEqual(ks2_parser.parse_quantity(value), value)

    def test_requires_source_document(self):
        with self.assertRaises(ks2_parser.KS2ParseError):
            ks2_parser.parse_ks2_segments([], None)


    def test_matches_exact_description_and_unit_without_item_code_column(self):
        items = [{"item_id": 31, "item_code": "A-1",
                  "description": "Устройство бетонной подготовки", "unit": "м3"}]
        rows = ks2_parser.parse_ks2_segments(
            [{"locator": "лист 2, строка 5",
              "text": "Наименование работ | Ед. изм. | Количество\n"
                      "Устройство бетонной подготовки | м3 | 8,25"}],
            55, items
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["suggested_item_id"], 31)
        self.assertEqual(rows[0]["match"], "exact_description_and_unit")
        self.assertTrue(rows[0]["review_required"])

    def test_ambiguous_exact_description_is_not_matched(self):
        items = [
            {"item_id": 31, "item_code": "A-1",
             "description": "Устройство бетонной подготовки", "unit": "м3"},
            {"item_id": 32, "item_code": "A-2",
             "description": "Устройство бетонной подготовки", "unit": "м3"},
        ]
        rows = ks2_parser.parse_ks2_segments(
            [{"locator": "строка 5",
              "text": "Устройство бетонной подготовки | м3 | 8,25"}],
            55, items
        )
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["suggested_item_id"])
        self.assertEqual(rows[0]["match"], "ambiguous_description")

    def test_duplicate_identical_source_segment_is_returned_once(self):
        line = "1.1 | Бетонная подготовка | м3 | 8"
        rows = ks2_parser.parse_ks2_segments(
            [{"locator": "лист 1, строка 8", "text": line + "\n" + line}],
            56
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["quantity"], "8")

    def test_missing_source_locator_is_ignored(self):
        rows = ks2_parser.parse_ks2_segments(
            [{"locator": "", "text": "1.1 | Бетонная подготовка | м3 | 8"}],
            57
        )
        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
