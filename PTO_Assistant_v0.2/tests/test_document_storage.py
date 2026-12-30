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

    def test_exact_duplicate_can_be_saved_separately_after_user_choice(self):
        first = self.root / "original.pdf"
        second = self.root / "copy.pdf"
        first.write_bytes(b"identical content")
        second.write_bytes(b"identical content")
        document_storage.store_document(self.project_id, first, self.target)

        result = document_storage.store_document(
            self.project_id, second, self.target, allow_duplicate=True
        )

        self.assertIsNone(result["version_of_id"])
        self.assertEqual(len(db.list_documents(self.project_id)), 2)
        self.assertTrue(Path(result["stored_path"]).is_file())

    def test_exact_duplicate_of_legacy_record_without_hash_is_skipped(self):
        legacy_path = self.target / "КС-2.pdf"
        legacy_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_path.write_bytes(b"same ks2 content")
        db.add_document(
            self.project_id, "КС-2.pdf", legacy_path, category="КС-2"
        )
        incoming = self.root / "КС-2-копия.pdf"
        incoming.write_bytes(b"same ks2 content")

        with self.assertRaises(document_storage.DuplicateDocumentError):
            document_storage.store_document(self.project_id, incoming, self.target)

        rows = db.list_documents(self.project_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sha256"], document_storage.calculate_sha256(legacy_path))

    def test_revision_rejects_duplicate_of_legacy_document_without_hash(self):
        legacy_path = self.target / "КС-2.pdf"
        legacy_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_path.write_bytes(b"same ks2 content")
        legacy_id = db.add_document(
            self.project_id, "КС-2.pdf", legacy_path, category="КС-2"
        )
        incoming = self.root / "КС-2-повтор.pdf"
        incoming.write_bytes(b"same ks2 content")

        with self.assertRaisesRegex(ValueError, "(?i)контрольная сумма ранее не сохранялась"):
            document_storage.store_revision(
                self.project_id, legacy_id, incoming, self.target
            )

        # After the engineer reviews the legacy base, retrying reaches the
        # duplicate guard and still prevents a duplicate revision.
        with self.assertRaises(document_storage.DuplicateDocumentError):
            document_storage.store_revision(
                self.project_id, legacy_id, incoming, self.target
            )

        self.assertEqual(len(db.list_documents(self.project_id)), 1)
        self.assertEqual(legacy_path.read_bytes(), b"same ks2 content")

    def test_different_content_with_same_name_is_separate_document_not_revision(self):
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
        self.assertEqual(Path(two["stored_path"]).name, "акт_2.pdf")
        self.assertIsNone(two["version_of_id"])
        self.assertEqual(two["version_number"], 1)
        self.assertEqual(len(db.list_document_versions(one["id"])), 1)


    def test_explicit_revision_attaches_to_selected_document_even_if_source_name_differs(self):
        first = self.root / "КС-2.pdf"
        revised = self.root / "КС-2_исправленная.pdf"
        first.write_bytes(b"original ks2")
        revised.write_bytes(b"corrected ks2")
        original = document_storage.store_document(self.project_id, first, self.target)

        result = document_storage.store_revision(
            self.project_id, original["id"], revised, self.target
        )

        self.assertEqual(result["version_number"], 2)
        self.assertEqual(result["original_name"], "КС-2.pdf")
        self.assertEqual(Path(result["stored_path"]).name, "КС-2_v2.pdf")
        versions = db.list_document_versions(original["id"])
        self.assertEqual([row["id"] for row in versions], [original["id"], result["id"]])
        self.assertEqual(Path(original["stored_path"]).read_bytes(), b"original ks2")
        self.assertEqual(Path(result["stored_path"]).read_bytes(), b"corrected ks2")

    def test_revision_rejects_modified_base_document(self):
        original_path = self.root / "base.pdf"
        revised_path = self.root / "revision.pdf"
        original_path.write_bytes(b"original bytes")
        revised_path.write_bytes(b"new revision bytes")
        original = document_storage.store_document(self.project_id, original_path, self.target)
        Path(original["stored_path"]).write_bytes(b"tampered bytes")

        with self.assertRaisesRegex(ValueError, "Контрольная сумма файла"):
            document_storage.store_revision(
                self.project_id, original["id"], revised_path, self.target
            )

        self.assertEqual(len(db.list_documents(self.project_id)), 1)
        self.assertEqual(Path(original["stored_path"]).read_bytes(), b"tampered bytes")
        self.assertFalse((self.target / "base_v2.pdf").exists())

    def test_revision_rejects_different_file_format(self):
        original_path = self.root / "Проект.pdf"
        revised_path = self.root / "Проект.docx"
        original_path.write_bytes(b"pdf")
        revised_path.write_bytes(b"docx")
        original = document_storage.store_document(self.project_id, original_path, self.target)

        with self.assertRaisesRegex(ValueError, "Формат новой редакции"):
            document_storage.store_revision(
                self.project_id, original["id"], revised_path, self.target
            )

        self.assertEqual(len(db.list_documents(self.project_id)), 1)

    def test_revision_database_failure_removes_only_new_copy(self):
        original_path = self.root / "Чертёж.pdf"
        revised_path = self.root / "Чертёж_изм.pdf"
        original_path.write_bytes(b"drawing one")
        revised_path.write_bytes(b"drawing two")
        original = document_storage.store_document(self.project_id, original_path, self.target)

        with patch.object(db, "add_document", side_effect=RuntimeError("database unavailable")):
            with self.assertRaises(RuntimeError):
                document_storage.store_revision(
                    self.project_id, original["id"], revised_path, self.target
                )

        self.assertTrue(Path(original["stored_path"]).is_file())
        self.assertEqual(len(db.list_documents(self.project_id)), 1)
        self.assertEqual([path.name for path in self.target.iterdir()], ["Чертёж.pdf"])

    def test_database_failure_rolls_back_copied_file(self):
        source = self.root / "rollback.pdf"
        source.write_bytes(b"rollback me")

        with patch.object(db, "add_document", side_effect=RuntimeError("database unavailable")):
            with self.assertRaises(RuntimeError):
                document_storage.store_document(self.project_id, source, self.target)

        self.assertFalse(self.target.exists() and any(self.target.iterdir()))


    def test_store_document_rejects_directory_outside_storage(self):
        source = self.root / "outside.pdf"
        source.write_bytes(b"outside")
        outside = self.root / "outside-folder"

        with self.assertRaisesRegex(ValueError, "за пределами"):
            document_storage.store_document(self.project_id, source, outside)

        self.assertFalse(outside.exists())
        self.assertEqual(db.list_documents(self.project_id), [])

    def test_store_document_rejects_directory_for_another_project(self):
        source = self.root / "wrong-project.pdf"
        source.write_bytes(b"wrong project")
        wrong_target = db.FILES_DIR / "999_Чужой объект"

        with self.assertRaisesRegex(ValueError, "не соответствует"):
            document_storage.store_document(self.project_id, source, wrong_target)

        self.assertFalse(wrong_target.exists())

    def test_store_document_rejects_missing_project(self):
        source = self.root / "missing-project.pdf"
        source.write_bytes(b"missing project")

        with self.assertRaisesRegex(ValueError, "не найден"):
            document_storage.store_document(999, source, db.FILES_DIR / "999_Удалённый объект")

        self.assertFalse((db.FILES_DIR / "999_Удалённый объект").exists())

    def test_store_document_rejects_symlink_escaping_storage(self):
        source = self.root / "symlink.pdf"
        source.write_bytes(b"symlink")
        outside = self.root / "outside-symlink-target"
        outside.mkdir()
        link = db.FILES_DIR / f"{self.project_id}_Ссылка"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Создание символических ссылок недоступно в этой среде")

        with self.assertRaisesRegex(ValueError, "за пределами"):
            document_storage.store_document(self.project_id, source, link)

        self.assertEqual(list(outside.iterdir()), [])

    def test_revision_rejects_directory_different_from_base_document(self):
        original_path = self.root / "Base.pdf"
        revised_path = self.root / "Base-revised.pdf"
        original_path.write_bytes(b"base")
        revised_path.write_bytes(b"revision")
        original = document_storage.store_document(self.project_id, original_path, self.target)
        other_target = db.FILES_DIR / f"{self.project_id}_Другая папка"

        with self.assertRaisesRegex(ValueError, "папку исходного документа"):
            document_storage.store_revision(
                self.project_id, original["id"], revised_path, other_target
            )

        self.assertFalse(other_target.exists())
        self.assertEqual(len(db.list_documents(self.project_id)), 1)

    def test_revision_rejects_directory_for_another_project(self):
        original_path = self.root / "Base2.pdf"
        revised_path = self.root / "Base2-revised.pdf"
        original_path.write_bytes(b"base2")
        revised_path.write_bytes(b"revision2")
        original = document_storage.store_document(self.project_id, original_path, self.target)

        with self.assertRaisesRegex(ValueError, "не соответствует"):
            document_storage.store_revision(
                self.project_id, original["id"], revised_path,
                db.FILES_DIR / "999_Чужой объект"
            )

        self.assertEqual(len(db.list_documents(self.project_id)), 1)


    def test_deleting_project_removes_database_rows_but_preserves_original_files(self):
        source = self.root / "keep-this-document.pdf"
        source.write_bytes(b"important project document")
        stored = document_storage.store_document(self.project_id, source, self.target)
        stored_path = Path(stored["stored_path"])

        with db.connect() as con:
            con.execute(
                "INSERT INTO document_text(document_id, locator, text) VALUES(?,?,?)",
                (stored["id"], "страница 1", "текст документа"),
            )
            con.execute(
                "INSERT INTO document_analysis(document_id, schema_version, result_json, analyzed_at) VALUES(?,?,?,?)",
                (stored["id"], 1, "{}", "2026-12-26T00:00:00"),
            )

        db.delete_project(self.project_id)

        self.assertEqual(db.list_documents(self.project_id), [])
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM document_text").fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM document_analysis").fetchone()[0], 0)
        self.assertTrue(stored_path.is_file())
        self.assertEqual(stored_path.read_bytes(), b"important project document")


if __name__ == "__main__":
    unittest.main()
