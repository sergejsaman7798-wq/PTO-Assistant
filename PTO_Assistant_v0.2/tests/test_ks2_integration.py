import csv
import sys
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import document_processing, ks2_parser


class KS2ExtractionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)

    def test_xlsx_rows_flow_from_extractor_to_parser(self):
        path = self.root / "ks2.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Объёмы"
        sheet.append(["№ п/п", "Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"])
        sheet.append([1, "2.4.1", "Разработка грунта", "м3", "18,5"])
        sheet.append([2, "2.4.2", "Обратная засыпка", "м3", 7])
        second = workbook.create_sheet("Примечания")
        second.append(["№", "Текст"])
        second.append([1, "Не является строкой КС-2"])
        workbook.save(path)
        workbook.close()

        segments = document_processing.extract_document(path)
        rows = ks2_parser.parse_ks2_segments(segments, 101)

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["item_code"], "2.4.1")
        self.assertEqual(rows[0]["quantity"], "18.5")
        self.assertEqual(rows[0]["source_locator"], "лист «Объёмы», строка 2")
        self.assertEqual(rows[1]["item_code"], "2.4.2")
        self.assertEqual(rows[1]["quantity"], "7")

    def test_docx_table_rows_flow_from_extractor_to_parser(self):
        path = self.root / "ks2.docx"
        document = Document()
        table = document.add_table(rows=1, cols=4)
        headers = ["Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"]
        for cell, value in zip(table.rows[0].cells, headers):
            cell.text = value
        values = ["3.1.4", "Монтаж арматуры", "т", "2,75"]
        for cell, value in zip(table.add_row().cells, values):
            cell.text = value
        document.save(path)

        segments = document_processing.extract_document(path)
        rows = ks2_parser.parse_ks2_segments(segments, 102)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item_code"], "3.1.4")
        self.assertEqual(rows[0]["description"], "Монтаж арматуры")
        self.assertEqual(rows[0]["quantity"], "2.75")
        self.assertIn("таблица 1, строка 2", rows[0]["source_locator"])

    def test_csv_rows_flow_from_extractor_to_parser(self):
        path = self.root / "ks2.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, delimiter=";")
            writer.writerow(["Шифр позиции", "Наименование работ", "Ед. изм.", "Количество"])
            writer.writerow(["4.2.1", "Устройство основания", "м3", "12,25"])

        segments = document_processing.extract_document(path)
        rows = ks2_parser.parse_ks2_segments(segments, 103)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item_code"], "4.2.1")
        self.assertEqual(rows[0]["quantity"], "12.25")
        self.assertEqual(rows[0]["source_locator"], "строка 2")


if __name__ == "__main__":
    unittest.main()
