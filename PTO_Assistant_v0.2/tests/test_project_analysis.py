import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import database as db
from app import project_analysis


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


if __name__ == "__main__":
    unittest.main()
