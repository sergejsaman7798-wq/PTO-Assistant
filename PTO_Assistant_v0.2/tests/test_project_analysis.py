import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import database as db
from app import project_analysis
from app import document_processing
from app import document_storage


class ProjectAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = Path(self.temp.name) / "data"
        db.FILES_DIR = db.APP_DIR / "files"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.init_db()
        self.project_id = db.add_project("Тестовый объект")
        self.doc_path = db.FILES_DIR / "source.txt"
        self.doc_path.parent.mkdir(parents=True, exist_ok=True)
        self.doc_path.write_text(
            "АОСР. Шифр проекта ABC-1234. Оси А-1 и Б-2. Отм. +12.500. "
            "Бетон В25, устройство фундамента 12,5 м3.",
            encoding="utf-8"
        )
        self.document_id = db.add_document(self.project_id, "АОСР.txt", self.doc_path)

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old
        self.temp.cleanup()

    def test_extracts_supported_facts_with_source_and_confidence(self):
        segments = [{"locator": "строка 7", "text": self.doc_path.read_text(encoding="utf-8")}]
        result = project_analysis.analyze_segments(segments, "АОСР.txt")
        self.assertEqual(result["document_type"], "АОСР")
        self.assertTrue(any(x["value"] == "ABC-1234" for x in result["facts"]["project_codes"]))
        self.assertTrue(any(x["value"] == "12.500" for x in result["facts"]["elevations"]))
        self.assertTrue(any(x["value"] == "12,5 м3" for x in result["facts"]["quantities"]))
        fact = result["facts"]["elevations"][0]
        self.assertEqual(fact["source_locator"], "строка 7")
        self.assertIn("Отм.", fact["evidence"])
        self.assertIn(fact["confidence"], ("low", "medium", "high"))

    def test_unknown_values_are_not_invented(self):
        result = project_analysis.analyze_segments(
            [{"locator": "страница 1", "text": "Обычный текст без реквизитов."}],
            "unknown.txt"
        )
        self.assertIsNone(result["document_type"])
        self.assertEqual(result["facts"]["project_codes"], [])
        self.assertEqual(result["facts"]["elevations"], [])

    def test_analysis_is_saved_and_reused_from_document_index(self):
        with db.connect() as con:
            con.execute(
                "INSERT INTO document_text(document_id, locator, text) VALUES(?,?,?)",
                (self.document_id, "страница 2", self.doc_path.read_text(encoding="utf-8"))
            )
        result = project_analysis.analyze_document(self.document_id)
        with db.connect() as con:
            row = con.execute(
                "SELECT schema_version, result_json FROM document_analysis WHERE document_id=?",
                (self.document_id,)
            ).fetchone()
        self.assertEqual(row["schema_version"], 1)
        self.assertEqual(json.loads(row["result_json"]), result)


    def test_analysis_refreshes_stale_document_index_from_stored_file(self):
        with db.connect() as con:
            con.execute(
                "INSERT INTO document_text(document_id, locator, text) VALUES(?,?,?)",
                (self.document_id, "устаревший индекс", "Устаревший текст. Шифр проекта OLD-9999.")
            )

        result = project_analysis.analyze_document(self.document_id)
        codes = {item["value"] for item in result["facts"]["project_codes"]}
        self.assertIn("ABC-1234", codes)
        self.assertNotIn("OLD-9999", codes)
        with db.connect() as con:
            rows = con.execute(
                "SELECT locator, text FROM document_text WHERE document_id=?",
                (self.document_id,)
            ).fetchall()
        self.assertTrue(any("ABC-1234" in row["text"] for row in rows))
        self.assertFalse(any("OLD-9999" in row["text"] for row in rows))

    def test_changed_source_file_does_not_overwrite_previous_analysis(self):
        original_hash = document_storage.calculate_sha256(self.doc_path)
        with db.connect() as con:
            con.execute(
                "UPDATE documents SET sha256=?, file_size=? WHERE id=?",
                (original_hash, self.doc_path.stat().st_size, self.document_id)
            )
            previous = json.dumps({"schema_version": 1, "marker": "previous-valid-analysis"})
            con.execute(
                "INSERT INTO document_analysis(document_id, schema_version, result_json, analyzed_at) "
                "VALUES(?,?,?,datetime('now'))",
                (self.document_id, 1, previous)
            )

        self.doc_path.write_text("Изменённый файл после регистрации контрольной суммы.", encoding="utf-8")
        with self.assertRaises(document_processing.DocumentProcessingError):
            project_analysis.analyze_document(self.document_id)

        with db.connect() as con:
            row = con.execute(
                "SELECT result_json FROM document_analysis WHERE document_id=?",
                (self.document_id,)
            ).fetchone()
        self.assertEqual(row["result_json"], previous)

    def test_extracts_negative_and_decimal_elevations_and_units(self):
        result = project_analysis.analyze_segments(
            [{"locator": "лист 1", "text": "Отметка -0,300; отм. +12.500; объём 5 м.п. и 2 т."}],
            "схема.txt"
        )
        values = {x["value"] for x in result["facts"]["elevations"]}
        self.assertIn("-0.300", values)
        self.assertIn("12.500", values)
        quantities = {x["value"] for x in result["facts"]["quantities"]}
        self.assertIn("5 м.п.", quantities)
        self.assertIn("2 т", quantities)

    def test_document_type_evidence_comes_from_matching_segment(self):
        result = project_analysis.analyze_segments(
            [
                {"locator": "стр. 1", "text": "Исполнительная схема наружных сетей."},
                {"locator": "стр. 2", "text": "Примечание: рабочая документация использована."},
            ],
            "схема.pdf"
        )
        self.assertEqual(result["document_type"], "Исполнительная схема")
        self.assertEqual(result["facts"]["document_type"][0]["source_locator"], "стр. 1")

    def test_work_types_are_short_and_deduplicated(self):
        source = "Устройство фундамента. Устройство фундамента. " + ("дополнительное описание " * 20)
        result = project_analysis.analyze_segments(
            [{"locator": "стр. 3", "text": source}],
            "работы.txt"
        )
        self.assertEqual(len(result["facts"]["work_types"]), 1)
        self.assertLess(len(result["facts"]["work_types"][0]["value"]), len(source))


if __name__ == "__main__":
    unittest.main()
