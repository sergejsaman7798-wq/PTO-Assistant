import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import contract_parser


class ContractParserTests(unittest.TestCase):
    def test_parses_headered_contract_table_and_preserves_source(self):
        rows = contract_parser.parse_contract_segments([{
            "locator": "страница 4, таблица 2, строка 1",
            "text": "Шифр позиции | Наименование работ | Ед. изм. | Количество по договору\n"
                    "1.2.3 | Устройство бетонной подготовки | м3 | 1 234,560",
        }], 17)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item_code"], "1.2.3")
        self.assertEqual(rows[0]["quantity"], "1234.56")
        self.assertEqual(rows[0]["source_document_id"], 17)
        self.assertEqual(rows[0]["source_locator"], "страница 4, таблица 2, строка 1")
        self.assertEqual(rows[0]["status"], "needs_review")
        self.assertTrue(rows[0]["review_required"])

    def test_keeps_header_between_spreadsheet_row_segments(self):
        rows = contract_parser.parse_contract_segments([
            {"locator": "лист «Смета», строка 1",
             "text": "Код | Наименование работ | Ед. изм. | Количество"},
            {"locator": "лист «Смета», строка 2",
             "text": "2.1 | Разработка грунта | м3 | 18,5"},
        ], 18)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item_code"], "2.1")
        self.assertEqual(rows[0]["quantity"], "18.5")

    def test_parses_three_column_rows_without_inventing_position_code(self):
        rows = contract_parser.parse_contract_segments([{
            "locator": "таблица 1, строка 7",
            "text": "Монтаж арматуры А500С | т | 12,75",
        }], 19)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item_code"], "")
        self.assertEqual(rows[0]["description"], "Монтаж арматуры А500С")

    def test_ignores_totals_and_nonpositive_or_invalid_quantities(self):
        rows = contract_parser.parse_contract_segments([{
            "locator": "таблица 1, строка 1",
            "text": "Шифр | Наименование работ | Ед. изм. | Количество\n"
                    "1.1 | Бетонная подготовка | м3 | 12\n"
                    " | Итого по разделу 1 | м3 | 12\n"
                    "1.2 | Арматура | т | -2\n"
                    "1.3 | Опалубка | м2 | много",
        }], 20)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "Бетонная подготовка")

    def test_skips_ambiguous_rows_with_extra_columns_without_header(self):
        rows = contract_parser.parse_contract_segments([{
            "locator": "строка 9",
            "text": "1.2 | Устройство бетона | примечание | м3 | 15",
        }], 23)
        self.assertEqual(rows, [])

    def test_skips_header_when_two_fields_match_same_column(self):
        rows = contract_parser.parse_contract_segments([{
            "locator": "страница 5, таблица 1, строка 1",
            "text": "Наименование работ / ед. измерения | Ед. изм. | Количество\n"
                    "Бетонная подготовка / м3 | м3 | 12",
        }], 24)
        self.assertEqual(rows, [])

    def test_ambiguous_two_column_header_blocks_positional_fallback(self):
        rows = contract_parser.parse_contract_segments([
            {"locator": "страница 1, таблица 1, строка 1",
             "text": "Наименование работ / единица измерения | Количество"},
            {"locator": "страница 1, таблица 1, строка 2",
             "text": "1.1 | Бетонная подготовка | м3 | 12"},
        ], 26)
        self.assertEqual(rows, [])

    def test_skips_header_with_duplicate_candidate_columns(self):
        rows = contract_parser.parse_contract_segments([{
            "locator": "страница 6, таблица 1, строка 1",
            "text": "Наименование работ | Наименование работ | Ед. изм. | Количество\n"
                    "Бетонная подготовка | Подготовка бетона | м3 | 12",
        }], 25)
        self.assertEqual(rows, [])

    def test_rejects_missing_source_document(self):
        with self.assertRaisesRegex(ValueError, "Не указан исходный документ"):
            contract_parser.parse_contract_segments([], None)

    def test_deduplicates_identical_source_rows(self):
        line = "1.1 | Бетонная подготовка | м3 | 8"
        rows = contract_parser.parse_contract_segments([{
            "locator": "страница 2, строка 8",
            "text": line + "\n" + line,
        }], 21)
        self.assertEqual(len(rows), 1)

    def test_does_not_treat_sequence_number_as_contract_code(self):
        rows = contract_parser.parse_contract_segments([{
            "locator": "строка 4",
            "text": "1 | Устройство бетона | м3 | 15",
        }], 22)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item_code"], "")


    def test_non_ascii_digits_are_not_accepted_in_contract_item_codes(self):
        rows = contract_parser.parse_contract_segments(
            [{"locator": "таблица 1", "text": "１.２ | Бетонная подготовка | м3 | 15"}], 9
        )
        self.assertEqual(rows[0]["item_code"], "")


if __name__ == "__main__":
    unittest.main()
