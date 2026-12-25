import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app import backup, database as db, document_storage


class VersionAndBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_values = (db.APP_DIR, db.FILES_DIR, db.DB_PATH, backup.BACKUP_DIR)
        db.APP_DIR = self.root / "app-data"
        db.FILES_DIR = db.APP_DIR / "Файлы объектов"
        db.DB_PATH = db.APP_DIR / "pto_assistant.sqlite3"
        backup.BACKUP_DIR = db.APP_DIR / "Резервные копии"
        db.init_db()
        self.project_id = db.add_project("Тестовый объект")
        self.target = db.FILES_DIR / "1_Тестовый объект"

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH, backup.BACKUP_DIR = self.old_values
        self.temp.cleanup()

    def test_new_same_name_file_is_linked_as_next_version(self):
        first = self.root / "акт.pdf"
        first.write_bytes(b"first revision")
        second = self.root / "second_source.pdf"
        second.write_bytes(b"second revision")
        one = document_storage.store_document(self.project_id, first, self.target)
        # Keep the original logical filename while changing its contents.
        second_named = self.root / "renamed"
        second_named.mkdir()
        second_path = second_named / "акт.pdf"
        second_path.write_bytes(b"second revision")
        two = document_storage.store_document(self.project_id, second_path, self.target)

        self.assertIsNone(one["version_of_id"])
        self.assertEqual(two["version_of_id"], one["id"])
        self.assertEqual(two["version_number"], 2)
        self.assertTrue(Path(two["stored_path"]).name.startswith("акт_v2"))
        versions = db.list_document_versions(two["id"])
        self.assertEqual(len(versions), 2)

    def test_backup_contains_database_files_and_valid_manifest(self):
        source = self.root / "паспорт.pdf"
        source.write_bytes(b"passport content")
        saved = document_storage.store_document(self.project_id, source, self.target)

        archive_path = backup.create_backup()
        self.assertTrue(archive_path.is_file())
        manifest = backup.verify_backup(archive_path)
        self.assertEqual(manifest["files_count"], 1)
        self.assertTrue(any(item["path"] == "database/pto_assistant.sqlite3" for item in manifest["entries"]))
        self.assertTrue(any(item["path"].startswith("files/") for item in manifest["entries"]))

    def test_backup_verification_detects_corruption(self):
        source = self.root / "scan.jpg"
        source.write_bytes(b"image bytes")
        document_storage.store_document(self.project_id, source, self.target)
        archive_path = backup.create_backup()

        corrupted = backup.BACKUP_DIR / "corrupted.zip"
        with zipfile.ZipFile(archive_path, "r") as original:
            items = {name: original.read(name) for name in original.namelist()}
        manifest = json.loads(items["manifest.json"])
        file_entry = next(item for item in manifest["entries"] if item["path"].startswith("files/"))
        items[file_entry["path"]] = b"corrupted"
        with zipfile.ZipFile(corrupted, "w", compression=zipfile.ZIP_DEFLATED) as output:
            for name, data in items.items():
                output.writestr(name, data)

        with self.assertRaises(ValueError):
            backup.verify_backup(corrupted)


if __name__ == "__main__":
    unittest.main()
