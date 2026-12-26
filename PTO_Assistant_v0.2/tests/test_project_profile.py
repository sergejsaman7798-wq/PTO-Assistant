import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import database as db
from app import project_profile


class ProjectProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = Path(self.temp.name) / "data"
        db.FILES_DIR = db.APP_DIR / "files"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.init_db()
        self.project_id = db.add_project("Объект для сводки")

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old
        self.temp.cleanup()

    def add_text_document(self, name, locator, content):
        path = db.FILES_DIR / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        document_id = db.add_document(self.project_id, name, path)
        with db.connect() as con:
            con.execute(
                "INSERT INTO document_text(document_id, locator, text) VALUES(?,?,?)",
                (document_id, locator, content),
            )
        return document_id

    def test_profile_aggregates_facts_and_preserves_document_locations(self):
        self.add_text_document(
            "акт.txt", "страница 4",
            "АОСР. Шифр ABC-1234. Отм. -0,300. Бетон В25. Устройство фундамента 5 м3.",
        )
        self.add_text_document(
            "чертёж.txt", "лист 2",
            "Исполнительная схема. Оси А-1 и Б-2. Отм. +12.500.",
        )
        # This test covers profile aggregation from prepared index rows. Fresh extraction
        # and stale-index protection are covered separately in project-analysis tests.
        with patch("app.project_analysis.document_processing.index_document"):
            profile = project_profile.build_project_profile(self.project_id)
        self.assertEqual(profile["documents_total"], 2)
        self.assertEqual(profile["documents_analyzed"], 2)
        self.assertEqual(profile["documents_failed"], [])
        codes = profile["facts"]["project_codes"]
        self.assertTrue(any(x["value"] == "ABC-1234" and x["document_name"] == "акт.txt" for x in codes))
        elevations = profile["facts"]["elevations"]
        self.assertEqual({x["source_locator"] for x in elevations}, {"страница 4", "лист 2"})
        self.assertTrue(all(x["document_id"] for x in elevations))

    def test_classifier_suggestion_is_not_reported_as_sourced_fact(self):
        self.add_text_document("unknown.txt", "строка 1", "произвольный текст без типа документа")
        with patch(
            "app.project_profile.project_analysis.analyze_document",
            return_value={"document_type": "Акт", "facts": {}},
        ):
            profile = project_profile.build_project_profile(self.project_id)
        self.assertEqual(profile["facts"]["document_type"], [])

    def test_profile_rejects_unknown_project(self):
        with self.assertRaisesRegex(ValueError, "Объект не найден"):
            project_profile.build_project_profile(99999)

    def test_empty_project_returns_empty_profile(self):
        profile = project_profile.build_project_profile(self.project_id)
        self.assertEqual(profile["documents_total"], 0)
        self.assertEqual(profile["documents_analyzed"], 0)
        self.assertEqual(profile["facts"]["axes"], [])


if __name__ == "__main__":
    unittest.main()
