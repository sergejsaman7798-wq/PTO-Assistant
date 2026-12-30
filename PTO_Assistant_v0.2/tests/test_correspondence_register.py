import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import database as db
from app import quantity_register as qr
from app import correspondence_register as cr


class CorrespondenceRegisterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = Path(self.temp.name) / "data"
        db.FILES_DIR = db.APP_DIR / "files"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.init_db()
        self.project_id = db.add_project("Объект переписки")
        self.contract_doc = self.add_document("contract.pdf")
        self.outgoing_doc = self.add_document("letter-out.pdf")
        self.answer_doc = self.add_document("letter-answer.pdf")
        self.contract_id = qr.create_contract(
            self.project_id, "ДОГ-001", "Основной договор", self.contract_doc
        )
        self.item_id = qr.add_contract_item(
            self.contract_id, "1.1", "Устройство бетонной подготовки",
            "м3", "100", self.contract_doc, "таблица 2, строка 4", "100 м3"
        )

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old
        self.temp.cleanup()

    def add_document(self, name):
        return db.add_document(
            self.project_id, name, db.FILES_DIR / name, category="Письмо"
        )

    def test_correspondence_dates_reject_fullwidth_unicode_digits(self):
        with self.assertRaisesRegex(cr.CorrespondenceError, "формат ГГГГ-ММ-ДД"):
            cr.create_correspondence(
                self.project_id, "extension", "Некорректная дата",
                requested_deadline="２０２７-０２-１５",
            )
        record_id = cr.create_correspondence(
            self.project_id, "extension", "Проверка даты письма"
        )
        with self.assertRaisesRegex(cr.CorrespondenceError, "формат ГГГГ-ММ-ДД"):
            cr.add_entry(
                record_id, "outgoing", "Письмо с некорректной датой",
                document_id=self.outgoing_doc, document_date="2026-１２-２０",
            )
        self.assertEqual(cr.get_correspondence(record_id)["entries"], [])

    def test_extension_request_and_approved_deadline_are_separate(self):
        record_id = cr.create_correspondence(
            self.project_id, "extension", "Продление срока работ",
            contract_id=self.contract_id, contract_item_id=self.item_id,
            requested_deadline="2027-02-15", reason="Задержка поставки",
        )
        cr.add_entry(
            record_id, "outgoing", "Направлен запрос о продлении срока",
            self.outgoing_doc, "исх. 15", "2026-12-20", "Подрядчик", "Заказчик",
        )
        cr.set_status(record_id, "sent", "Письмо направлено")
        cr.set_status(record_id, "awaiting_response", "Ожидаем ответ")
        details = cr.get_correspondence(record_id)
        self.assertEqual(details["record"]["requested_deadline"], "2027-02-15")
        self.assertIsNone(details["record"]["approved_deadline"])
        self.assertEqual(len(details["entries"]), 1)
        self.assertEqual([x["new_status"] for x in details["history"]],
                         ["sent", "awaiting_response"])

        cr.add_entry(
            record_id, "incoming", "Заказчик согласовал новый срок",
            self.answer_doc, "вх. 31", "2026-12-25", "Заказчик", "Подрядчик",
        )
        cr.set_status(
            record_id, "approved", "Согласовано ответом заказчика",
            approved_deadline="2027-02-10",
        )
        final = cr.get_correspondence(record_id)
        self.assertEqual(final["record"]["approved_deadline"], "2027-02-10")
        self.assertEqual(final["record"]["requested_deadline"], "2027-02-15")
        self.assertEqual(len(final["entries"]), 2)
        self.assertEqual(len(final["history"]), 3)

    def test_material_substitution_keeps_rd_and_approved_material_separate(self):
        record_id = cr.create_correspondence(
            self.project_id, "material_substitution", "Замена материала",
            contract_id=self.contract_id, contract_item_id=self.item_id,
            original_material="Материал по РД А", proposed_material="Материал Б",
            reason="Нет поставки исходного материала",
        )
        cr.set_status(record_id, "sent")
        cr.set_status(
            record_id, "approved_with_conditions",
            "Согласовано при предоставлении документов качества",
            approved_material="Материал Б, марка Б-2",
        )
        record = cr.get_correspondence(record_id)["record"]
        self.assertEqual(record["original_material"], "Материал по РД А")
        self.assertEqual(record["proposed_material"], "Материал Б")
        self.assertEqual(record["approved_material"], "Материал Б, марка Б-2")
        self.assertEqual(record["status"], "approved_with_conditions")

    def test_approved_terms_cannot_be_recorded_before_approval(self):
        extension_id = cr.create_correspondence(
            self.project_id, "extension", "Запрос продления",
            requested_deadline="2027-04-15",
        )
        with self.assertRaisesRegex(cr.CorrespondenceError, "только при фиксации"):
            cr.set_status(
                extension_id, "sent", "Запрос отправлен",
                approved_deadline="2027-04-10",
            )
        extension = cr.get_correspondence(extension_id)["record"]
        self.assertEqual(extension["status"], "draft")
        self.assertIsNone(extension["approved_deadline"])
        cr.set_status(extension_id, "sent", "Запрос отправлен")
        self.assertIsNone(cr.get_correspondence(extension_id)["record"]["approved_deadline"])

        material_id = cr.create_correspondence(
            self.project_id, "material_substitution", "Замена материала",
            original_material="Материал по РД А", proposed_material="Материал Б",
        )
        with self.assertRaisesRegex(cr.CorrespondenceError, "только при фиксации"):
            cr.set_status(
                material_id, "sent", "Предложение направлено",
                approved_material="Материал Б-2",
            )
        material = cr.get_correspondence(material_id)["record"]
        self.assertEqual(material["status"], "draft")
        self.assertEqual(material["approved_material"], "")

    def test_approval_requires_confirmed_deadline_or_material(self):
        extension_id = cr.create_correspondence(
            self.project_id, "extension", "Продление",
            requested_deadline="2027-01-31",
        )
        with self.assertRaisesRegex(cr.CorrespondenceError, "подтверждённую дату"):
            cr.set_status(extension_id, "approved")

        material_id = cr.create_correspondence(
            self.project_id, "material_substitution", "Замена",
            original_material="А", proposed_material="Б",
        )
        with self.assertRaisesRegex(cr.CorrespondenceError, "фактически согласованный"):
            cr.set_status(material_id, "approved")

    def test_cannot_link_contract_or_item_from_another_project(self):
        other_project = db.add_project("Другой объект")
        other_doc = db.add_document(other_project, "other.pdf", db.FILES_DIR / "other.pdf")
        other_contract = qr.create_contract(other_project, "ДОГ-X", "Чужой договор", other_doc)
        with self.assertRaisesRegex(cr.CorrespondenceError, "не относится"):
            cr.create_correspondence(
                self.project_id, "other", "Чужой договор", contract_id=other_contract
            )

    def test_correspondence_document_must_belong_to_same_project(self):
        other_project = db.add_project("Другой объект")
        foreign_doc = db.add_document(other_project, "foreign.pdf", db.FILES_DIR / "foreign.pdf")
        record_id = cr.create_correspondence(self.project_id, "other", "Общее письмо")
        with self.assertRaisesRegex(cr.CorrespondenceError, "не относится"):
            cr.add_entry(record_id, "outgoing", "Письмо", document_id=foreign_doc)

    def test_approval_requires_nonempty_recorded_basis(self):
        approved_id = cr.create_correspondence(
            self.project_id, "other", "Решение без основания"
        )
        with self.assertRaisesRegex(cr.CorrespondenceError, "основание"):
            cr.set_status(approved_id, "approved", "   ")
        self.assertEqual(
            cr.get_correspondence(approved_id)["record"]["status"], "draft"
        )

        conditional_id = cr.create_correspondence(
            self.project_id, "other", "Условное согласование"
        )
        with self.assertRaisesRegex(cr.CorrespondenceError, "основание"):
            cr.set_status(conditional_id, "approved_with_conditions", "")
        self.assertEqual(
            cr.get_correspondence(conditional_id)["record"]["status"], "draft"
        )

        cr.set_status(approved_id, "approved", "Входящее письмо № 17 от 2026-12-28")
        history = cr.get_correspondence(approved_id)["history"]
        self.assertEqual(history[0]["note"], "Входящее письмо № 17 от 2026-12-28")

    def test_status_transitions_cannot_move_backwards(self):
        record_id = cr.create_correspondence(
            self.project_id, "other", "Проверка последовательности статусов"
        )
        cr.set_status(record_id, "sent", "Письмо отправлено")
        with self.assertRaisesRegex(cr.CorrespondenceError, "нельзя вернуть"):
            cr.set_status(record_id, "draft", "Попытка вернуть в черновик")
        details = cr.get_correspondence(record_id)
        self.assertEqual(details["record"]["status"], "sent")
        self.assertEqual(
            [event["new_status"] for event in details["history"]],
            ["sent"],
        )

        cr.set_status(record_id, "awaiting_response", "Ожидаем ответ")
        with self.assertRaisesRegex(cr.CorrespondenceError, "нельзя вернуть"):
            cr.set_status(record_id, "sent", "Повторная отправка")
        details = cr.get_correspondence(record_id)
        self.assertEqual(details["record"]["status"], "awaiting_response")
        self.assertEqual(
            [event["new_status"] for event in details["history"]],
            ["sent", "awaiting_response"],
        )

    def test_terminal_status_cannot_be_reopened(self):
        record_id = cr.create_correspondence(self.project_id, "other", "Запрос")
        cr.set_status(record_id, "rejected", "Отказ")
        with self.assertRaisesRegex(cr.CorrespondenceError, "Завершённое согласование"):
            cr.set_status(record_id, "sent")

    def test_approved_decision_cannot_be_reopened_or_rewritten(self):
        record_id = cr.create_correspondence(
            self.project_id, "other", "Согласованное решение"
        )
        cr.set_status(record_id, "approved", "Решение получено")
        with self.assertRaisesRegex(cr.CorrespondenceError, "Завершённое согласование"):
            cr.set_status(record_id, "sent")
        details = cr.get_correspondence(record_id)
        self.assertEqual(details["record"]["status"], "approved")
        self.assertEqual(len(details["history"]), 1)

    def test_approved_with_conditions_can_only_be_finalized(self):
        record_id = cr.create_correspondence(
            self.project_id, "material_substitution", "Замена с условиями",
            original_material="А", proposed_material="Б",
        )
        cr.set_status(
            record_id, "approved_with_conditions",
            "При предоставлении паспорта", approved_material="Б, марка Б-2",
        )
        with self.assertRaisesRegex(cr.CorrespondenceError, "только окончательно подтвердить"):
            cr.set_status(record_id, "sent")
        cr.set_status(record_id, "approved", "Условия выполнены")
        details = cr.get_correspondence(record_id)
        self.assertEqual(details["record"]["status"], "approved")
        self.assertEqual(details["record"]["approved_material"], "Б, марка Б-2")
        self.assertEqual(
            [event["new_status"] for event in details["history"]],
            ["approved_with_conditions", "approved"],
        )

    def test_non_calendar_iso_date_forms_are_rejected(self):
        for invalid in ("2026-W01-1", "20261231"):
            with self.subTest(value=invalid):
                with self.assertRaisesRegex(cr.CorrespondenceError, "ГГГГ-ММ-ДД"):
                    cr.create_correspondence(
                        self.project_id, "extension", "Продление",
                        requested_deadline=invalid,
                    )

    def test_invalid_dates_are_rejected(self):
        with self.assertRaisesRegex(cr.CorrespondenceError, "ГГГГ-ММ-ДД"):
            cr.create_correspondence(
                self.project_id, "extension", "Продление", requested_deadline="31.01.2027"
            )

    def test_project_deletion_cascades_register_records_without_orphans(self):
        record_id = cr.create_correspondence(
            self.project_id, "extension", "Продление для проверки удаления",
            contract_id=self.contract_id, contract_item_id=self.item_id,
            requested_deadline="2027-04-01",
        )
        cr.add_entry(
            record_id, "outgoing", "Запрос направлен",
            self.outgoing_doc, "исх. 44", "2026-12-29", "Подрядчик", "Заказчик",
        )
        cr.set_status(record_id, "sent", "Письмо отправлено")

        db.delete_project(self.project_id)

        with db.connect() as con:
            for table in (
                "project_correspondence",
                "correspondence_entries",
                "correspondence_status_history",
                "quantity_contracts",
                "quantity_contract_items",
                "documents",
            ):
                count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                self.assertEqual(count, 0, table)
            violations = con.execute("PRAGMA foreign_key_check").fetchall()
            self.assertEqual(violations, [])


    def test_list_is_scoped_to_project(self):
        cr.create_correspondence(self.project_id, "other", "Письмо 1")
        other_project = db.add_project("Другой объект")
        cr.create_correspondence(other_project, "other", "Письмо 2")
        self.assertEqual(len(cr.list_correspondence(self.project_id)), 1)


if __name__ == "__main__":
    unittest.main()
