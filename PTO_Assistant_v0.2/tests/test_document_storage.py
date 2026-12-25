import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app import database as db
from app import document_storage


class DocumentStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_values = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = self.root / "app-data"
        db.FILES_DIR = db.APP_DIR / "Файлы объектов"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.init_db()
        self.project_id = db.add_project("Тестовый объект")
        self.target = db.FILES_DIR / "1_Тестовый объект"

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old_values
        self.temp.cleanup()

    def test_store_document_saves_metadata_and_copy(self):
        source = self.root / "акт.pdf"
        source.write_bytes(b"test pdf bytes")

        result = document_storage.store_document(self.project_id, source, self.target)

        self.assertTrue(Path(result["stored_path"]).is_file())
        self.assertEqual(result["file_size"], len(b"test pdf bytes"))
        self.assertEqual(len(result["sha256"]), 64)
        rows = db.list_documents(self.project_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["mime_type"], "application/pdf")

    def test_exact_duplicate_is_skipped(self):
        first = self.root / "first.pdf"
        second = self.root / "renamed.pdf"
        first.write_bytes(b"identical content")
        second.write_bytes(b"identical content")
        document_storage.store_document(self.project_id, first, self.target)

        with self.assertRaises(document_storage.DuplicateDocumentError):
            document_storage.store_document(self.project_id, second, self.target)

        self.assertEqual(len(db.list_documents(self.project_id)), 1)

    def test_different_content_with_same_name_gets_new_path(self):
        first_dir = self.root / "first"
        second_dir = self.root / "second"
        first_dir.mkdir()
        second_dir.mkdir()
        first = first_dir / "акт.pdf"
        second = second_dir / "акт.pdf"
        first.write_bytes(b"version one")
        second.write_bytes(b"version two")

        one = document_storage.store_document(self.project_id, first, self.target)
        two = document_storage.store_document(self.project_id, second, self.target)

        self.assertNotEqual(one["stored_path"], two["stored_path"])
        self.assertTrue(Path(two["stored_path"]).name.startswith("акт_v2"))

    def test_database_failure_rolls_back_copied_file(self):
        source = self.root / "rollback.pdf"
        source.write_bytes(b"rollback me")

        with patch.object(db, "add_document", side_effect=RuntimeError("database unavailable")):
            with self.assertRaises(RuntimeError):
                document_storage.store_document(self.project_id, source, self.target)

        self.assertFalse(self.target.exists() and any(self.target.iterdir()))


if __name__ == "__main__":
    unittest.main()
