import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app import database as db


class DocumentMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_values = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = self.root / "app-data"
        db.FILES_DIR = db.APP_DIR / "Файлы объектов"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.APP_DIR.mkdir(parents=True, exist_ok=True)
        db.FILES_DIR.mkdir(parents=True, exist_ok=True)

        self.stored_file = db.FILES_DIR / "7_Старый объект" / "Акт скрытых работ.pdf"
        self.stored_file.parent.mkdir(parents=True, exist_ok=True)
        self.file_bytes = b"legacy document bytes must remain unchanged"
        self.stored_file.write_bytes(self.file_bytes)

        con = sqlite3.connect(db.DB_PATH)
        try:
            con.execute("""
                CREATE TABLE projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    customer TEXT DEFAULT '',
                    contractor TEXT DEFAULT '',
                    address TEXT DEFAULT '',
                    section TEXT DEFAULT '',
                    status TEXT DEFAULT 'В работе',
                    created_at TEXT NOT NULL
                )
            """)
            con.execute("""
                CREATE TABLE documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    original_name TEXT NOT NULL,
                    stored_path TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'Не классифицирован',
                    added_at TEXT NOT NULL
                )
            """)
            con.execute(
                "INSERT INTO projects(id, name, created_at) VALUES(7, ?, ?)",
                ("Старый объект", "2024-05-10T09:30:00")
            )
            con.execute("""
                INSERT INTO documents(
                    id, project_id, original_name, stored_path, category, added_at
                ) VALUES(41, 7, ?, ?, ?, ?)
            """, (
                "Акт скрытых работ.pdf",
                str(self.stored_file),
                "ИД",
                "2024-05-11T12:15:00"
            ))
            con.commit()
        finally:
            con.close()

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old_values
        self.temp.cleanup()

    def _assert_migrated_document_is_intact(self):
        with db.connect() as con:
            row = con.execute(
                "SELECT * FROM documents WHERE id=41"
            ).fetchone()
            columns = {
                item["name"] for item in con.execute("PRAGMA table_info(documents)")
            }
            indexes = {
                item["name"]: item["unique"]
                for item in con.execute("PRAGMA index_list(documents)")
            }
            document_count = con.execute(
                "SELECT COUNT(*) FROM documents"
            ).fetchone()[0]

        self.assertIsNotNone(row)
        self.assertEqual(row["project_id"], 7)
        self.assertEqual(row["original_name"], "Акт скрытых работ.pdf")
        self.assertEqual(row["stored_path"], str(self.stored_file))
        self.assertEqual(row["category"], "ИД")
        self.assertEqual(row["added_at"], "2024-05-11T12:15:00")
        self.assertTrue(self.stored_file.is_file())
        self.assertEqual(self.stored_file.read_bytes(), self.file_bytes)

        expected_columns = {
            "sha256", "file_size", "file_extension",
            "source_modified_at", "mime_type", "version_of_id"
        }
        self.assertTrue(expected_columns.issubset(columns))
        for column in expected_columns:
            self.assertIsNone(row[column], f"Legacy value for {column} must remain unset")
        self.assertEqual(indexes.get("ix_documents_project_sha256"), 0)
        self.assertEqual(document_count, 1)

    def test_legacy_document_record_and_file_survive_migration(self):
        db.init_db()
        self._assert_migrated_document_is_intact()

    def test_document_migration_is_idempotent(self):
        db.init_db()
        db.init_db()
        self._assert_migrated_document_is_intact()


if __name__ == "__main__":
    unittest.main()
