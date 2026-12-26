import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app import database as db


class NoteManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_values = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = self.root / "app-data"
        db.FILES_DIR = db.APP_DIR / "Файлы объектов"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.init_db()
        self.project_id = db.add_project("Тестовый объект")

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old_values
        self.temp.cleanup()

    def test_create_and_list_note(self):
        db.add_note(self.project_id, "Запросить актуальную спецификацию")
        notes = db.list_notes(self.project_id)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["body"], "Запросить актуальную спецификацию")
        self.assertEqual(notes[0]["is_deleted"], 0)
        self.assertEqual(notes[0]["updated_at"], None)

    def test_update_preserves_previous_text_in_history(self):
        db.add_note(self.project_id, "Первоначальный текст")
        note = db.list_notes(self.project_id)[0]

        db.update_note(note["id"], "Исправленный текст")

        updated = db.list_notes(self.project_id)[0]
        history = db.list_note_history(note["id"])
        self.assertEqual(updated["body"], "Исправленный текст")
        self.assertIsNotNone(updated["updated_at"])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["body"], "Первоначальный текст")

    def test_delete_is_soft_and_preserves_history(self):
        db.add_note(self.project_id, "Заметка для архива")
        note = db.list_notes(self.project_id)[0]

        db.delete_note(note["id"])

        self.assertEqual(db.list_notes(self.project_id), [])
        deleted = db.list_notes(self.project_id, include_deleted=True)
        self.assertEqual(len(deleted), 1)
        self.assertEqual(deleted[0]["is_deleted"], 1)
        history = db.list_note_history(note["id"])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["body"], "Заметка для архива")

    def test_update_rejects_empty_text_and_deleted_note(self):
        db.add_note(self.project_id, "Не удалять")
        note = db.list_notes(self.project_id)[0]
        with self.assertRaisesRegex(ValueError, "не может быть пустым"):
            db.update_note(note["id"], "   ")
        db.delete_note(note["id"])
        with self.assertRaisesRegex(ValueError, "не найдена"):
            db.update_note(note["id"], "Новая версия")

    def test_existing_notes_table_is_migrated_without_data_loss(self):
        db.DB_PATH.unlink()
        db.APP_DIR.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(db.DB_PATH)
        try:
            con.execute("""
                CREATE TABLE projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            con.execute(
                "INSERT INTO projects(id, name, created_at) VALUES(1, ?, ?)",
                ("Старый объект", "2025-01-01T10:00:00")
            )
            con.execute("""
                CREATE TABLE notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    body TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            con.execute(
                "INSERT INTO notes(project_id, body, created_at) VALUES(1, ?, ?)",
                ("Старая заметка", "2025-01-02T10:00:00")
            )
            con.commit()
        finally:
            con.close()

        db.init_db()

        migrated = db.list_notes(1)
        self.assertEqual(len(migrated), 1)
        self.assertEqual(migrated[0]["body"], "Старая заметка")
        self.assertEqual(migrated[0]["is_deleted"], 0)
        self.assertIsNone(migrated[0]["updated_at"])
        with db.connect() as con:
            columns = {row["name"] for row in con.execute("PRAGMA table_info(notes)")}
        self.assertIn("updated_at", columns)
        self.assertIn("is_deleted", columns)


if __name__ == "__main__":
    unittest.main()
