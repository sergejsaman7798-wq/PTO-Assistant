import json
import sys
import tempfile
import unittest
import zipfile
from unittest import mock
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app import backup, database as db, document_storage
from app import quantity_register as qr, correspondence_register as cr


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

    def test_explicit_revision_is_linked_as_next_version(self):
        first = self.root / "акт.pdf"
        first.write_bytes(b"first revision")
        second = self.root / "second_source.pdf"
        second.write_bytes(b"second revision")
        one = document_storage.store_document(self.project_id, first, self.target)
        two = document_storage.store_revision(
            self.project_id, one["id"], second, self.target
        )

        self.assertIsNone(one["version_of_id"])
        self.assertEqual(two["version_of_id"], one["id"])
        self.assertEqual(two["version_number"], 2)
        self.assertTrue(Path(two["stored_path"]).name.startswith("акт_v2"))
        versions = db.list_document_versions(two["id"])
        self.assertEqual(len(versions), 2)


    def test_backup_rejects_symbolic_links_inside_document_storage(self):
        outside = self.root / "private-outside-file.txt"
        outside.write_text("must not be copied into the backup", encoding="utf-8")
        self.target.mkdir(parents=True, exist_ok=True)
        link = self.target / "linked-outside-file.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("Текущая Windows-среда не разрешает создание символических ссылок.")

        with self.assertRaisesRegex(ValueError, "символическая ссылка"):
            backup.create_backup()
        self.assertTrue(outside.is_file())
        self.assertEqual(
            outside.read_text(encoding="utf-8"),
            "must not be copied into the backup",
        )

    def test_backup_backfills_missing_legacy_document_integrity_metadata(self):
        import hashlib

        source = self.root / "legacy-document.pdf"
        payload = b"legacy document without integrity metadata"
        source.write_bytes(payload)
        saved = document_storage.store_document(self.project_id, source, self.target)
        with db.connect() as con:
            con.execute(
                "UPDATE documents SET sha256=NULL, file_size=NULL WHERE id=?",
                (saved["id"],),
            )

        archive_path = backup.create_backup()

        # Restore the portable snapshot into a separate application profile.
        new_app_dir = self.root / "legacy-restore" / "ПТО-АССИСТЕНТ"
        db.APP_DIR = new_app_dir
        db.FILES_DIR = new_app_dir / "Файлы объектов"
        db.DB_PATH = new_app_dir / "pto_assistant.sqlite3"
        backup.BACKUP_DIR = new_app_dir / "Резервные копии"
        db.init_db()
        backup.restore_backup(archive_path)

        with db.connect() as con:
            restored = con.execute(
                "SELECT sha256, file_size FROM documents WHERE id=?",
                (saved["id"],),
            ).fetchone()
        self.assertEqual(restored["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(restored["file_size"], len(payload))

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

    def test_restore_replaces_database_and_files_and_keeps_safety_backup(self):
        source = self.root / "паспорт.pdf"
        source.write_bytes(b"snapshot passport")
        saved = document_storage.store_document(self.project_id, source, self.target)
        archive_path = backup.create_backup()

        db.add_project("Объект после резервной копии")
        extra = db.FILES_DIR / "лишний файл.txt"
        extra.parent.mkdir(parents=True, exist_ok=True)
        extra.write_bytes(b"must disappear after restore")

        result = backup.restore_backup(archive_path)

        projects = db.list_projects()
        self.assertEqual([row["name"] for row in projects], ["Тестовый объект"])
        restored = Path(saved["stored_path"])
        self.assertTrue(restored.is_file())
        self.assertEqual(restored.read_bytes(), b"snapshot passport")
        self.assertFalse(extra.exists())
        self.assertTrue(Path(result["safety_backup"]).is_file())
        self.assertEqual(result["files_count"], 1)

    def test_backup_rejects_archive_manifest_hash_race(self):
        source = self.root / "document.pdf"
        source.write_bytes(b"registered document")
        saved = document_storage.store_document(self.project_id, source, self.target)
        stored_file = Path(saved["stored_path"])

        original_write = zipfile.ZipFile.write
        mutated = False

        def mutate_after_archive_write(archive, filename, arcname=None, compress_type=None, compresslevel=None):
            nonlocal mutated
            result = original_write(
                archive, filename, arcname, compress_type, compresslevel
            )
            if Path(filename).resolve() == stored_file.resolve() and not mutated:
                stored_file.write_bytes(b"changed after archive write")
                mutated = True
            return result

        with mock.patch.object(
            zipfile.ZipFile, "write", autospec=True,
            side_effect=mutate_after_archive_write,
        ):
            with self.assertRaisesRegex(ValueError, "Контрольная сумма не совпадает"):
                backup.create_backup()
        self.assertTrue(mutated)

    def test_backup_rejects_document_omitted_during_archive_creation(self):
        source = self.root / "document.pdf"
        source.write_bytes(b"registered document")
        document_storage.store_document(self.project_id, source, self.target)

        original_write = zipfile.ZipFile.write

        def omit_document_file(archive, filename, arcname=None, compress_type=None, compresslevel=None):
            if arcname and str(arcname).startswith("files/"):
                return None
            return original_write(
                archive, filename, arcname, compress_type, compresslevel
            )

        with mock.patch.object(zipfile.ZipFile, "write", autospec=True, side_effect=omit_document_file):
            with self.assertRaisesRegex(ValueError, "отсутствует в резервной копии"):
                backup.create_backup()

    def test_backup_rejects_database_document_with_missing_file(self):
        source = self.root / "missing-after-registration.pdf"
        source.write_bytes(b"registered document")
        saved = document_storage.store_document(self.project_id, source, self.target)
        Path(saved["stored_path"]).unlink()

        with self.assertRaisesRegex(ValueError, "отсутствует в резервной копии"):
            backup.create_backup()

    def test_restore_rejects_database_reference_to_missing_archived_file(self):
        import hashlib
        import sqlite3

        source = self.root / "valid-document.pdf"
        source.write_bytes(b"valid current document")
        saved = document_storage.store_document(self.project_id, source, self.target)
        original_archive = backup.create_backup()

        with zipfile.ZipFile(original_archive, "r") as original:
            items = {name: original.read(name) for name in original.namelist()}

        database_path = self.root / "modified.sqlite3"
        database_path.write_bytes(items["database/pto_assistant.sqlite3"])
        con = sqlite3.connect(database_path)
        try:
            missing_path = self.target / "file-missing-from-archive.pdf"
            con.execute(
                "UPDATE documents SET stored_path=? WHERE id=?",
                (str(missing_path), saved["id"]),
            )
            con.commit()
        finally:
            con.close()

        database_bytes = database_path.read_bytes()
        items["database/pto_assistant.sqlite3"] = database_bytes
        manifest = json.loads(items["manifest.json"])
        database_entry = next(
            item for item in manifest["entries"]
            if item["path"] == "database/pto_assistant.sqlite3"
        )
        database_entry["sha256"] = hashlib.sha256(database_bytes).hexdigest()
        database_entry["size"] = len(database_bytes)
        items["manifest.json"] = json.dumps(
            manifest, ensure_ascii=False, indent=2
        ).encode("utf-8")

        broken_reference_archive = backup.BACKUP_DIR / "missing-document-reference.zip"
        with zipfile.ZipFile(
            broken_reference_archive, "w", compression=zipfile.ZIP_DEFLATED
        ) as output:
            for name, data in items.items():
                output.writestr(name, data)

        with self.assertRaisesRegex(ValueError, "отсутствует в резервной копии"):
            backup.restore_backup(broken_reference_archive)

        self.assertEqual(
            [row["name"] for row in db.list_projects()],
            ["Тестовый объект"],
        )
        self.assertTrue(Path(saved["stored_path"]).is_file())
        self.assertEqual(Path(saved["stored_path"]).read_bytes(), b"valid current document")

    def test_restore_rejects_traversal_in_portable_document_path(self):
        import hashlib
        import sqlite3

        source = self.root / "safe-document.pdf"
        source.write_bytes(b"safe document")
        saved = document_storage.store_document(self.project_id, source, self.target)
        original_archive = backup.create_backup()

        with zipfile.ZipFile(original_archive, "r") as original:
            items = {name: original.read(name) for name in original.namelist()}

        database_path = self.root / "traversal.sqlite3"
        database_path.write_bytes(items["database/pto_assistant.sqlite3"])
        con = sqlite3.connect(database_path)
        try:
            con.execute(
                "UPDATE documents SET stored_path=? WHERE id=?",
                (backup.PORTABLE_FILES_PREFIX + "../outside.pdf", saved["id"]),
            )
            con.commit()
        finally:
            con.close()

        database_bytes = database_path.read_bytes()
        items["database/pto_assistant.sqlite3"] = database_bytes
        manifest = json.loads(items["manifest.json"])
        database_entry = next(
            item for item in manifest["entries"]
            if item["path"] == "database/pto_assistant.sqlite3"
        )
        database_entry["sha256"] = hashlib.sha256(database_bytes).hexdigest()
        database_entry["size"] = len(database_bytes)
        items["manifest.json"] = json.dumps(
            manifest, ensure_ascii=False, indent=2
        ).encode("utf-8")

        malicious_archive = backup.BACKUP_DIR / "portable-path-traversal.zip"
        with zipfile.ZipFile(
            malicious_archive, "w", compression=zipfile.ZIP_DEFLATED
        ) as output:
            for name, data in items.items():
                output.writestr(name, data)

        with self.assertRaisesRegex(ValueError, "вне папки документов"):
            backup.restore_backup(malicious_archive)

        self.assertEqual(
            [row["name"] for row in db.list_projects()],
            ["Тестовый объект"],
        )
        self.assertTrue(Path(saved["stored_path"]).is_file())
        self.assertEqual(Path(saved["stored_path"]).read_bytes(), b"safe document")

    def test_backup_restores_document_paths_on_another_computer(self):
        source = self.root / "portable-document.pdf"
        source.write_bytes(b"portable document content")
        document_storage.store_document(self.project_id, source, self.target)
        archive_path = backup.create_backup()

        # Simulate restoring the archive under a different Windows user/profile.
        new_app_dir = self.root / "second-computer" / "Documents" / "ПТО-АССИСТЕНТ"
        db.APP_DIR = new_app_dir
        db.FILES_DIR = new_app_dir / "Файлы объектов"
        db.DB_PATH = new_app_dir / "pto_assistant.sqlite3"
        backup.BACKUP_DIR = new_app_dir / "Резервные копии"
        db.init_db()
        db.add_project("Локальный объект")

        backup.restore_backup(archive_path)

        projects = db.list_projects()
        self.assertEqual([row["name"] for row in projects], ["Тестовый объект"])
        restored_documents = db.list_documents(self.project_id)
        self.assertEqual(len(restored_documents), 1)
        restored_path = Path(restored_documents[0]["stored_path"])
        self.assertTrue(restored_path.is_file())
        self.assertEqual(restored_path.read_bytes(), b"portable document content")
        self.assertTrue(restored_path.resolve().is_relative_to(db.FILES_DIR.resolve()))

    def test_invalid_archive_does_not_change_current_data(self):
        archive_path = backup.create_backup()
        db.add_project("Оставить без изменений")
        broken = backup.BACKUP_DIR / "broken.zip"
        with zipfile.ZipFile(archive_path, "r") as original:
            items = {name: original.read(name) for name in original.namelist()}
        items["database/pto_assistant.sqlite3"] = b"not a database"
        manifest = json.loads(items["manifest.json"])
        database_entry = next(item for item in manifest["entries"] if item["path"].startswith("database/"))
        import hashlib
        database_entry["sha256"] = hashlib.sha256(items[database_entry["path"]]).hexdigest()
        database_entry["size"] = len(items[database_entry["path"]])
        items["manifest.json"] = json.dumps(manifest).encode("utf-8")
        with zipfile.ZipFile(broken, "w", compression=zipfile.ZIP_DEFLATED) as output:
            for name, data in items.items():
                output.writestr(name, data)

        with self.assertRaises(Exception):
            backup.restore_backup(broken)
        names = [row["name"] for row in db.list_projects()]
        self.assertEqual(names, ["Оставить без изменений", "Тестовый объект"])

    def test_verification_rejects_path_traversal(self):
        malicious = backup.BACKUP_DIR / "malicious.zip"
        backup.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        payload = b"outside file"
        import hashlib
        manifest = {
            "format": 1, "database": "database/pto_assistant.sqlite3", "files_count": 1,
            "entries": [
                {"path": "database/pto_assistant.sqlite3", "sha256": hashlib.sha256(b"db").hexdigest(), "size": 2},
                {"path": "files/../../escape.txt", "sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}
            ]
        }
        with zipfile.ZipFile(malicious, "w", compression=zipfile.ZIP_DEFLATED) as output:
            output.writestr("database/pto_assistant.sqlite3", b"db")
            output.writestr("files/../../escape.txt", payload)
            output.writestr("manifest.json", json.dumps(manifest))
        with self.assertRaises(ValueError):
            backup.verify_backup(malicious)

    def test_backup_verification_streams_payload_without_reading_whole_files(self):
        source = self.root / "large-document.bin"
        source.write_bytes(b"0123456789" * 200000)
        document_storage.store_document(self.project_id, source, self.target)
        archive_path = backup.create_backup()

        original_read = zipfile.ZipFile.read

        def reject_payload_read(archive, name, *args, **kwargs):
            if name != "manifest.json":
                raise AssertionError("Backup payload must be verified as a stream")
            return original_read(archive, name, *args, **kwargs)

        with mock.patch.object(
            zipfile.ZipFile, "read", autospec=True, side_effect=reject_payload_read
        ):
            manifest = backup.verify_backup(archive_path)

        self.assertEqual(manifest["files_count"], 1)


    def test_verification_rejects_windows_alternate_stream_and_device_names(self):
        import hashlib

        for unsafe_name in (
            "files/document.pdf:payload",
            "files/CON.txt",
            "files/folder./document.pdf",
            "files/trailing-space /document.pdf",
        ):
            malicious = backup.BACKUP_DIR / "windows-unsafe-name.zip"
            backup.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            database_bytes = b"database"
            file_bytes = b"payload"
            manifest = {
                "format": 1,
                "database": backup.DATABASE_MEMBER,
                "files_count": 1,
                "entries": [
                    {"path": backup.DATABASE_MEMBER, "sha256": hashlib.sha256(database_bytes).hexdigest(), "size": len(database_bytes)},
                    {"path": unsafe_name, "sha256": hashlib.sha256(file_bytes).hexdigest(), "size": len(file_bytes)},
                ],
            }
            with zipfile.ZipFile(malicious, "w", compression=zipfile.ZIP_DEFLATED) as output:
                output.writestr(backup.DATABASE_MEMBER, database_bytes)
                output.writestr(unsafe_name, file_bytes)
                output.writestr("manifest.json", json.dumps(manifest))
            with self.assertRaises(ValueError):
                backup.verify_backup(malicious)

    def test_verification_rejects_symbolic_link_zip_member(self):
        import hashlib
        import stat

        malicious = backup.BACKUP_DIR / "symlink-member.zip"
        backup.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        database_bytes = b"database"
        link_target = b"../../outside.txt"
        info = zipfile.ZipInfo("files/link.txt")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        manifest = {
            "format": 1,
            "database": backup.DATABASE_MEMBER,
            "files_count": 1,
            "entries": [
                {"path": backup.DATABASE_MEMBER, "sha256": hashlib.sha256(database_bytes).hexdigest(), "size": len(database_bytes)},
                {"path": "files/link.txt", "sha256": hashlib.sha256(link_target).hexdigest(), "size": len(link_target)},
            ],
        }
        with zipfile.ZipFile(malicious, "w", compression=zipfile.ZIP_DEFLATED) as output:
            output.writestr(backup.DATABASE_MEMBER, database_bytes)
            output.writestr(info, link_target)
            output.writestr("manifest.json", json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "не обычный файл"):
            backup.verify_backup(malicious)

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


    def test_restore_rolls_back_if_database_reopen_fails(self):
        source = self.root / "current.txt"
        source.write_bytes(b"current data")
        saved = document_storage.store_document(self.project_id, source, self.target)
        archive_path = backup.create_backup()

        db.add_project("Новый объект после снимка")
        original_init_db = db.init_db

        def fail_reopen():
            raise RuntimeError("Искусственная ошибка проверки после установки")

        db.init_db = fail_reopen
        try:
            with self.assertRaises(RuntimeError):
                backup.restore_backup(archive_path)
        finally:
            db.init_db = original_init_db

        names = [row["name"] for row in db.list_projects()]
        self.assertEqual(names, ["Новый объект после снимка", "Тестовый объект"])
        restored_current = Path(saved["stored_path"])
        self.assertTrue(restored_current.is_file())
        self.assertEqual(restored_current.read_bytes(), b"current data")


    def test_restore_round_trips_project_document_versions_notes_and_analysis(self):
        first_source = self.root / "паспорт.pdf"
        first_source.write_bytes(b"passport version one")
        first = document_storage.store_document(self.project_id, first_source, self.target)

        second_source_dir = self.root / "revision"
        second_source_dir.mkdir()
        second_source = second_source_dir / "passport-revision.pdf"
        second_source.write_bytes(b"passport version two")
        second = document_storage.store_revision(
            self.project_id, first["id"], second_source, self.target
        )

        contract_id = qr.create_contract(
            self.project_id, "ДОГ-РЕЗЕРВ", "Договор для проверки восстановления", first["id"]
        )
        item_id = qr.add_contract_item(
            contract_id, "1.1", "Проверка договорной позиции", "м3", "100",
            first["id"], "таблица 1, строка 2", "100 м3"
        )
        report_id = qr.create_monthly_report(
            contract_id, "2026-12", "КС-2-РЕЗЕРВ", first["id"]
        )
        qr.add_monthly_line(
            report_id, item_id, "12", first["id"],
            "лист КС-2, строка 1", "12 м3", "м3"
        )
        qr.approve_monthly_report(report_id)

        draft_report_id = qr.create_monthly_report(
            contract_id, "2027-01", "КС-2-ЧЕРНОВИК", second["id"]
        )
        qr.add_monthly_line(
            draft_report_id, item_id, "5", second["id"],
            "лист КС-2, строка 2", "5 м3", "м3"
        )

        rejected_report_id = qr.create_monthly_report(
            contract_id, "2027-02", "КС-2-ОТКЛОНЁН", second["id"]
        )
        qr.add_monthly_line(
            rejected_report_id, item_id, "7", second["id"],
            "лист КС-2, строка 3", "7 м3", "м3"
        )
        qr.reject_monthly_report(rejected_report_id)

        correspondence_id = cr.create_correspondence(
            self.project_id, "extension", "Проверка восстановления согласования",
            contract_id=contract_id, contract_item_id=item_id,
            requested_deadline="2027-03-15", reason="Проверка резервной копии",
        )
        cr.add_entry(
            correspondence_id, "outgoing", "Запрос направлен",
            second["id"], "исх. 12", "2026-12-27", "Подрядчик", "Заказчик",
        )
        cr.set_status(correspondence_id, "sent", "Письмо отправлено")

        second_project_id = db.add_project("Второй объект", customer="Заказчик 2")
        other_source = self.root / "акт.pdf"
        other_source.write_bytes(b"act for second project")
        other_target = db.FILES_DIR / f"{second_project_id}_Второй объект"
        other = document_storage.store_document(second_project_id, other_source, other_target)

        db.add_note(self.project_id, "Замечание технадзора — проверить паспорт.")
        with db.connect() as con:
            con.execute(
                "INSERT INTO document_text(document_id, locator, text) VALUES(?,?,?)",
                (first["id"], "page:1", "Заводской номер 12345"),
            )
            con.execute(
                """INSERT INTO document_analysis(document_id, schema_version, result_json, analyzed_at)
                   VALUES(?,?,?,?)""",
                (first["id"], 1, '{"kind":"passport","confidence":0.98}', "2026-12-26T10:00:00"),
            )

        archive_path = backup.create_backup()

        # Restore into a clean profile, as when moving the project to another PC.
        new_app_dir = self.root / "new-profile" / "ПТО-АССИСТЕНТ"
        db.APP_DIR = new_app_dir
        db.FILES_DIR = new_app_dir / "Файлы объектов"
        db.DB_PATH = new_app_dir / "pto_assistant.sqlite3"
        backup.BACKUP_DIR = new_app_dir / "Резервные копии"
        db.init_db()
        db.add_project("Локальный объект, который должен быть заменён")

        backup.restore_backup(archive_path)

        project_names = {row["name"] for row in db.list_projects()}
        self.assertEqual(project_names, {"Тестовый объект", "Второй объект"})

        restored_versions = db.list_document_versions(second["id"])
        self.assertEqual(len(restored_versions), 2)
        restored_by_id = {row["id"]: row for row in restored_versions}
        for document_id, expected_bytes in (
            (first["id"], b"passport version one"),
            (second["id"], b"passport version two"),
        ):
            restored_path = Path(restored_by_id[document_id]["stored_path"])
            self.assertTrue(restored_path.is_file())
            self.assertEqual(restored_path.read_bytes(), expected_bytes)
            self.assertTrue(restored_path.resolve().is_relative_to(db.FILES_DIR.resolve()))
            import hashlib
            self.assertEqual(
                restored_by_id[document_id]["sha256"],
                hashlib.sha256(expected_bytes).hexdigest(),
            )
            self.assertEqual(restored_by_id[document_id]["file_size"], len(expected_bytes))
        self.assertEqual(restored_by_id[second["id"]]["version_of_id"], first["id"])

        other_row = db.list_documents(second_project_id)[0]
        self.assertEqual(other_row["id"], other["id"])
        self.assertEqual(Path(other_row["stored_path"]).read_bytes(), b"act for second project")
        self.assertEqual(db.list_notes(self.project_id)[0]["body"], "Замечание технадзора — проверить паспорт.")

        with db.connect() as con:
            extracted_text = con.execute(
                "SELECT locator, text FROM document_text WHERE document_id=?",
                (first["id"],),
            ).fetchone()
            analysis = con.execute(
                "SELECT schema_version, result_json FROM document_analysis WHERE document_id=?",
                (first["id"],),
            ).fetchone()
        self.assertEqual((extracted_text["locator"], extracted_text["text"]),
                         ("page:1", "Заводской номер 12345"))
        self.assertEqual(analysis["schema_version"], 1)
        self.assertIn('"confidence":0.98', analysis["result_json"])

        restored_contract = qr.list_contracts(self.project_id)[0]
        self.assertEqual(restored_contract["id"], contract_id)
        restored_register = qr.get_contract_register(contract_id)
        self.assertEqual(restored_register["items"][0]["item_code"], "1.1")
        self.assertEqual(restored_register["items"][0]["approved_quantity"], "12")
        self.assertEqual(restored_register["items"][0]["remaining_quantity"], "88")
        self.assertEqual(restored_register["reports"][0]["id"], report_id)
        self.assertEqual(restored_register["reports"][0]["status"], "approved")
        self.assertEqual(
            restored_register["reports"][0]["source_document_id"], first["id"]
        )
        restored_reports = {
            report["id"]: report for report in restored_register["reports"]
        }
        self.assertEqual(
            restored_reports[report_id]["status"], "approved"
        )
        self.assertEqual(
            restored_reports[draft_report_id]["status"], "draft"
        )
        self.assertEqual(
            restored_reports[draft_report_id]["source_document_id"], second["id"]
        )
        self.assertEqual(
            restored_reports[rejected_report_id]["status"], "rejected"
        )
        self.assertEqual(
            restored_reports[rejected_report_id]["source_document_id"], second["id"]
        )
        self.assertEqual(
            qr.list_monthly_lines(draft_report_id)[0]["quantity"], "5"
        )
        self.assertEqual(
            qr.list_monthly_lines(rejected_report_id)[0]["quantity"], "7"
        )
        self.assertEqual(
            restored_register["items"][0]["approved_quantity"], "12"
        )
        self.assertEqual(
            restored_register["items"][0]["draft_quantity"], "5"
        )
        self.assertEqual(
            restored_register["items"][0]["remaining_quantity"], "88"
        )
        restored_correspondence = cr.get_correspondence(correspondence_id)
        self.assertEqual(restored_correspondence["record"]["contract_id"], contract_id)
        self.assertEqual(restored_correspondence["record"]["contract_item_id"], item_id)
        self.assertEqual(restored_correspondence["record"]["requested_deadline"], "2027-03-15")
        self.assertEqual(restored_correspondence["record"]["status"], "sent")
        self.assertEqual(len(restored_correspondence["entries"]), 1)
        self.assertEqual(restored_correspondence["entries"][0]["document_id"], second["id"])
        self.assertEqual(
            [event["new_status"] for event in restored_correspondence["history"]],
            ["sent"],
        )


    def test_database_validation_rejects_foreign_key_violations(self):
        invalid_database = self.root / "invalid.sqlite3"
        import sqlite3
        con = sqlite3.connect(str(invalid_database))
        try:
            con.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
            con.execute(
                "CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))"
            )
            # Deliberately create an invalid legacy/corrupted snapshot.
            con.execute("PRAGMA foreign_keys = OFF")
            con.execute("INSERT INTO child(parent_id) VALUES(999)")
            con.commit()
        finally:
            con.close()

        with self.assertRaisesRegex(ValueError, "нарушенные связи"):
            backup._validate_database(invalid_database)


if __name__ == "__main__":
    unittest.main()
