import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import document_processing, ks2_parser


class PDFTableExtractionTests(unittest.TestCase):
    def test_pdf_table_rows_keep_page_table_and_row_locator(self):
        tables = [[
            ["Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"],
            ["5.1.2", "Устройство бетонной подготовки", "м3", "14,6"],
            ["5.1.3", "Монтаж опалубки", "м2", "32"],
        ]]

        segments = document_processing._pdf_table_segments(3, tables)
        rows = ks2_parser.parse_ks2_segments(segments, 501)

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["item_code"], "5.1.2")
        self.assertEqual(rows[0]["quantity"], "14.6")
        self.assertEqual(
            rows[0]["source_locator"],
            "страница 3, таблица 1, строка 2",
        )
        self.assertEqual(rows[1]["description"], "Монтаж опалубки")
        self.assertEqual(rows[1]["quantity"], "32")

    def test_empty_pdf_table_rows_are_skipped(self):
        tables = [[
            ["Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"],
            [None, None, None, None],
            ["5.2.1", "Засыпка пазух", "м3", "8"],
        ]]

        segments = document_processing._pdf_table_segments(1, tables)

        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[-1]["locator"], "страница 1, таблица 1, строка 3")

    def test_separate_tables_get_separate_header_groups(self):
        first = document_processing._pdf_table_segments(1, [[
            ["Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"],
            ["6.1.1", "Разработка котлована", "м3", "20"],
        ]])
        second = document_processing._pdf_table_segments(1, [[
            ["Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"],
            ["6.2.1", "Обратная засыпка", "м3", "11"],
        ]])
        rows = ks2_parser.parse_ks2_segments(first + second, 502)

        self.assertEqual(len(rows), 2)
        self.assertEqual([row["item_code"] for row in rows], ["6.1.1", "6.2.1"])


if __name__ == "__main__":
    unittest.main()
