import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import document_processing, ks2_parser


class FakePDFPage:
    def __init__(self, default_tables=None, text_tables=None):
        self.default_tables = default_tables or []
        self.text_tables = text_tables or []
        self.calls = []

    def extract_tables(self, table_settings=None):
        self.calls.append(table_settings)
        return self.default_tables if table_settings is None else self.text_tables


class PDFTableExtractionTests(unittest.TestCase):
    def test_borderless_table_uses_text_strategy_fallback(self):
        expected = [[
            ["Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"],
            ["5.3.1", "Устройство покрытия", "м2", "45"],
        ]]
        page = FakePDFPage(default_tables=[], text_tables=expected)

        tables = document_processing._extract_pdf_tables(page)
        rows = ks2_parser.parse_ks2_segments(
            document_processing._pdf_table_segments(2, tables), 503
        )

        self.assertEqual(len(page.calls), 2)
        self.assertEqual(page.calls[1]["vertical_strategy"], "text")
        self.assertEqual(rows[0]["item_code"], "5.3.1")
        self.assertEqual(rows[0]["quantity"], "45")

    def test_line_based_table_prevents_unneeded_text_fallback(self):
        expected = [[["Код", "Наименование", "Ед.", "Количество"]]]
        page = FakePDFPage(default_tables=expected, text_tables=[])

        tables = document_processing._extract_pdf_tables(page)

        self.assertEqual(tables, expected)
        self.assertEqual(page.calls, [None])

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
        tables = [
            [
                ["Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"],
                ["6.1.1", "Разработка котлована", "м3", "20"],
            ],
            [
                ["Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"],
                ["6.2.1", "Обратная засыпка", "м3", "11"],
            ],
        ]
        segments = document_processing._pdf_table_segments(1, tables)
        rows = ks2_parser.parse_ks2_segments(segments, 502)

        self.assertEqual(len(rows), 2)
        self.assertEqual([row["item_code"] for row in rows], ["6.1.1", "6.2.1"])
        self.assertIn("таблица 1", rows[0]["source_locator"])
        self.assertIn("таблица 2", rows[1]["source_locator"])


if __name__ == "__main__":
    unittest.main()
