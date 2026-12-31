import sys
import hashlib
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import database as db
from app import quantity_register as qr


class QuantityRegisterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = Path(self.temp.name) / "data"
        db.FILES_DIR = db.APP_DIR / "files"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.init_db()
        self.project_id = db.add_project("Объект для реестра")
        self.contract_doc = self.add_document("contract.pdf")
        self.ks2_doc_1 = self.add_document("ks2-2026-01.pdf")
        self.ks2_doc_2 = self.add_document("ks2-2026-02.pdf")
        self.contract_id = qr.create_contract(
            self.project_id, "ДОГ-001", "Договор на строительные работы",
            self.contract_doc,
        )
        self.item_id = qr.add_contract_item(
            self.contract_id, "1.1", "Устройство бетонной подготовки",
            "м3", "100.000", self.contract_doc, "таблица 2, строка 4",
            "Устройство бетонной подготовки — 100,000 м3",
        )

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old
        self.temp.cleanup()

    def add_document(self, name):
        path = db.FILES_DIR / name
        path.parent.mkdir(parents=True, exist_ok=True)
        content = f"test source: {name}".encode("utf-8")
        path.write_bytes(content)
        return db.add_document(
            self.project_id, name, path, category="Исходный документ",
            sha256=hashlib.sha256(content).hexdigest(), file_size=len(content),
        )


    def test_update_contract_preserves_contract_identity_and_reports(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-EDIT-CONTRACT", self.ks2_doc_1
        )
        qr.update_contract(
            self.contract_id, "ДОГ-001-ИЗМ", "Уточнённое наименование",
            self.contract_doc,
        )
        register = qr.get_contract_register(self.contract_id)
        self.assertEqual(register["contract"]["contract_number"], "ДОГ-001-ИЗМ")
        self.assertEqual(register["contract"]["title"], "Уточнённое наименование")
        self.assertEqual(register["reports"][0]["id"], report)

    def test_update_contract_rejects_duplicate_number_without_changing_data(self):
        other = qr.create_contract(
            self.project_id, "ДОГ-002", "Второй договор", self.contract_doc
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "Другой договор"):
            qr.update_contract(self.contract_id, "ДОГ-002", "Попытка дубля", self.contract_doc)
        register = qr.get_contract_register(self.contract_id)
        self.assertEqual(register["contract"]["contract_number"], "ДОГ-001")
        self.assertNotEqual(other, self.contract_id)

    def test_update_contract_item_allowed_before_monthly_use(self):
        qr.update_contract_item(
            self.item_id, "1.1-А", "Уточнённое наименование", "м3", "125.50",
            self.contract_doc, "таблица 3, строка 8", "Уточнённое основание",
        )
        item = qr.get_contract_register(self.contract_id)["items"][0]
        self.assertEqual(item["item_code"], "1.1-А")
        self.assertEqual(item["description"], "Уточнённое наименование")
        self.assertEqual(item["contract_quantity"], "125.5")
        self.assertEqual(item["source_locator"], "таблица 3, строка 8")

    def test_update_contract_item_blocked_after_monthly_line_and_preserves_history(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-LOCK-ITEM", self.ks2_doc_1
        )
        qr.add_monthly_line(
            report, self.item_id, "12", self.ks2_doc_1,
            "таблица 1, строка 4", "Исторический объём — 12 м3", source_unit="м3",
        )
        qr.approve_monthly_report(report)
        with self.assertRaisesRegex(qr.QuantityRegisterError, "защищена от перезаписи"):
            qr.update_contract_item(
                self.item_id, "1.1-NEW", "Изменённое наименование", "м3", "200",
                self.contract_doc, "таблица 9, строка 1", "Новое основание",
            )
        register = qr.get_contract_register(self.contract_id)
        item = register["items"][0]
        self.assertEqual(item["item_code"], "1.1")
        self.assertEqual(item["description"], "Устройство бетонной подготовки")
        self.assertEqual(item["contract_quantity"], "100")
        self.assertEqual(item["approved_quantity"], "12")
        self.assertEqual(register["reports"][0]["status"], "approved")

    def test_large_decimal_quantities_are_not_rounded_in_cumulative_register(self):
        large_contract_quantity = "100000000000000000000000000000000000000"
        item_id = qr.add_contract_item(
            self.contract_id, "1.2", "Позиция с высокой точностью",
            "м3", large_contract_quantity, self.contract_doc,
            "таблица 2, строка 5", "Большой договорный объём",
        )
        first = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-PRECISION-1", self.ks2_doc_1
        )
        qr.add_monthly_line(
            first, item_id, "12345678901234567890123456789",
            self.ks2_doc_1, "таблица 1, строка 30", "Первая часть объёма",
            source_unit="м3",
        )
        qr.approve_monthly_report(first)
        second = qr.create_monthly_report(
            self.contract_id, "2026-04", "КС-2-PRECISION-2", self.ks2_doc_2
        )
        qr.add_monthly_line(
            second, item_id, "0.1", self.ks2_doc_2,
            "таблица 1, строка 31", "Вторая часть объёма",
            source_unit="м3",
        )
        qr.approve_monthly_report(second)

        item = next(
            row for row in qr.get_contract_register(self.contract_id)["items"]
            if row["item_id"] == item_id
        )
        self.assertEqual(item["contract_quantity"], large_contract_quantity)
        self.assertEqual(item["approved_quantity"], "12345678901234567890123456789.1")
        self.assertEqual(item["remaining_quantity"], "99999999987654321098765432109876543210.9")

    def test_report_number_rejects_unicode_and_whitespace_variants(self):
        qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2  № １２", self.ks2_doc_1
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "с учётом пробелов и Unicode"):
            qr.create_monthly_report(
                self.contract_id, "2026-02", "КС-2 № 12", self.ks2_doc_2
            )
        reports = qr.get_contract_register(self.contract_id)["reports"]
        self.assertEqual(len(reports), 1)

    def test_monthly_period_rejects_fullwidth_unicode_digits(self):
        for period in ("２０２６-０１", "2026-０１", "２０２６-01"):
            with self.subTest(period=period):
                with self.assertRaisesRegex(qr.QuantityRegisterError, "формате ГГГГ-ММ"):
                    qr.create_monthly_report(
                        self.contract_id, period, f"КС-2-{period}", self.ks2_doc_1
                    )
        reports = qr.get_contract_register(self.contract_id)["reports"]
        self.assertEqual(reports, [])

    def test_approval_rejects_modified_source_document_and_keeps_report_draft(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-05", "КС-2-MODIFIED-SOURCE", self.ks2_doc_1
        )
        qr.add_monthly_line(
            report, self.item_id, "12", self.ks2_doc_1,
            "таблица 1, строка 8", "Проверенный объём — 12 м3",
            source_unit="м3",
        )
        source_path = db.FILES_DIR / "ks2-2026-01.pdf"
        source_path.write_bytes(b"modified after import")

        with self.assertRaisesRegex(qr.QuantityRegisterError, "не прошёл проверку целостности"):
            qr.approve_monthly_report(report)

        register = qr.get_contract_register(self.contract_id)
        report_row = next(row for row in register["reports"] if row["id"] == report)
        item_row = next(row for row in register["items"] if row["item_id"] == self.item_id)
        self.assertEqual(report_row["status"], "draft")
        self.assertEqual(item_row["approved_quantity"], "0")
        self.assertEqual(item_row["draft_quantity"], "12")

    def test_approval_rejects_missing_source_document_and_keeps_report_draft(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-06", "КС-2-MISSING-SOURCE", self.ks2_doc_2
        )
        qr.add_monthly_line(
            report, self.item_id, "8", self.ks2_doc_2,
            "таблица 1, строка 9", "Проверенный объём — 8 м3",
            source_unit="м3",
        )
        (db.FILES_DIR / "ks2-2026-02.pdf").unlink()

        with self.assertRaisesRegex(qr.QuantityRegisterError, "не прошёл проверку целостности"):
            qr.approve_monthly_report(report)

        register = qr.get_contract_register(self.contract_id)
        report_row = next(row for row in register["reports"] if row["id"] == report)
        self.assertEqual(report_row["status"], "draft")

    def test_legacy_source_requires_review_then_can_be_approved(self):
        path = db.FILES_DIR / "legacy-ks2.pdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"legacy KS-2 source without stored checksum")
        legacy_document_id = db.add_document(
            self.project_id, path.name, path, category="Исходный документ"
        )
        report = qr.create_monthly_report(
            self.contract_id, "2026-07", "КС-2-LEGACY-BASELINE", legacy_document_id
        )
        qr.add_monthly_line(
            report, self.item_id, "5", legacy_document_id,
            "таблица 1, строка 10", "Объём из старого документа — 5 м3",
            source_unit="м3",
        )

        with self.assertRaisesRegex(
            qr.QuantityRegisterError, "(?i)контрольная сумма ранее не сохранялась"
        ):
            qr.approve_monthly_report(report)

        register = qr.get_contract_register(self.contract_id)
        report_row = next(row for row in register["reports"] if row["id"] == report)
        self.assertEqual(report_row["status"], "draft")
        with db.connect() as con:
            stored = con.execute(
                "SELECT sha256, file_size FROM documents WHERE id=?",
                (legacy_document_id,),
            ).fetchone()
        self.assertTrue(stored["sha256"])
        self.assertEqual(stored["file_size"], path.stat().st_size)

        # The engineer has reviewed the original; the newly stored baseline
        # can now be checked and the report can be approved.
        qr.approve_monthly_report(report)
        register = qr.get_contract_register(self.contract_id)
        report_row = next(row for row in register["reports"] if row["id"] == report)
        self.assertEqual(report_row["status"], "approved")

    def test_only_approved_reports_count_in_cumulative_quantity(self):
        jan = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-01", self.ks2_doc_1
        )
        qr.add_monthly_line(
            jan, self.item_id, "30,250", self.ks2_doc_1, "таблица 1, строка 3",
            "За январь — 30,250 м3", source_unit="м3",
        )
        feb = qr.create_monthly_report(
            self.contract_id, "2026-02", "КС-2-02", self.ks2_doc_2
        )
        qr.add_monthly_line(
            feb, self.item_id, "20.125", self.ks2_doc_2, "таблица 1, строка 3",
            "За февраль — 20,125 м3", source_unit="м3",
        )

        draft_profile = qr.get_contract_register(self.contract_id)["items"][0]
        self.assertEqual(draft_profile["approved_quantity"], "0")
        self.assertEqual(draft_profile["draft_quantity"], "50.375")
        qr.approve_monthly_report(jan)
        approved_profile = qr.get_contract_register(self.contract_id)["items"][0]
        self.assertEqual(approved_profile["approved_quantity"], "30.25")
        self.assertEqual(approved_profile["draft_quantity"], "20.125")
        self.assertEqual(approved_profile["remaining_quantity"], "69.75")

        qr.approve_monthly_report(feb)
        final_profile = qr.get_contract_register(self.contract_id)["items"][0]
        self.assertEqual(final_profile["approved_quantity"], "50.375")
        self.assertEqual(final_profile["remaining_quantity"], "49.625")
        self.assertFalse(final_profile["over_contract"])

    def test_same_source_line_cannot_be_added_twice(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-02", self.ks2_doc_1
        )
        args = (
            report, self.item_id, "10", self.ks2_doc_1, "таблица 1, строка 3",
            "Объём 10 м3",
        )
        qr.add_monthly_line(*args, source_unit="м3")
        with self.assertRaisesRegex(qr.DuplicateQuantityLineError, "уже учтена"):
            qr.add_monthly_line(*args, source_unit="м3")

    def test_source_locator_duplicate_ignores_case_and_whitespace(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-LOCATOR-NORMALIZED", self.ks2_doc_1
        )
        qr.add_monthly_line(
            report, self.item_id, "10", self.ks2_doc_1,
            "Таблица 1,   Строка 3", "Объём 10 м3", source_unit="м3",
        )
        with self.assertRaisesRegex(qr.DuplicateQuantityLineError, "уже учтена"):
            qr.add_monthly_line(
                report, self.item_id, "10", self.ks2_doc_1,
                " таблица 1, строка 3 ", "Повтор той же строки", source_unit="м3",
            )
        lines = qr.list_monthly_lines(report)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["source_locator"], "Таблица 1,   Строка 3")

    def test_same_source_line_cannot_be_reused_in_another_month(self):
        jan = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-01", self.ks2_doc_1
        )
        feb = qr.create_monthly_report(
            self.contract_id, "2026-02", "КС-2-02", self.ks2_doc_1
        )
        source_args = (
            self.item_id, "10", self.ks2_doc_1, "таблица 1, строка 3",
            "Объём 10 м3", "м3",
        )
        qr.add_monthly_line(jan, *source_args)
        with self.assertRaisesRegex(qr.DuplicateQuantityLineError, "уже учтена"):
            qr.add_monthly_line(feb, *source_args)

    def test_source_line_can_be_reused_after_report_rejection(self):
        rejected = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-REJECTED", self.ks2_doc_1
        )
        source_args = (
            self.item_id, "10", self.ks2_doc_1, "таблица 1, строка 3",
            "Объём 10 м3", "м3",
        )
        qr.add_monthly_line(rejected, *source_args)
        qr.reject_monthly_report(rejected)

        replacement = qr.create_monthly_report(
            self.contract_id, "2026-02", "КС-2-REPLACEMENT", self.ks2_doc_1
        )
        qr.add_monthly_line(replacement, *source_args)
        profile = qr.get_contract_register(self.contract_id)["items"][0]
        self.assertEqual(profile["approved_quantity"], "0")
        self.assertEqual(profile["draft_quantity"], "10")

    def test_report_from_another_contract_cannot_use_item(self):
        other_contract = qr.create_contract(
            self.project_id, "ДОГ-002", "Другой договор", self.contract_doc
        )
        report = qr.create_monthly_report(
            other_contract, "2026-01", "КС-2-03", self.ks2_doc_1
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "другого договора"):
            qr.add_monthly_line(
                report, self.item_id, "1", self.ks2_doc_1, "строка 1", "Объём 1", source_unit="м3"
            )

    def test_monthly_line_requires_source_unit(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-UNIT-MISSING", self.ks2_doc_1
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "Единица измерения КС-2"):
            qr.add_monthly_line(
                report, self.item_id, "10", self.ks2_doc_1, "строка 6",
                "Устройство бетонной подготовки — 10 м3", source_unit="",
            )
        self.assertEqual(qr.list_monthly_lines(report), [])

    def test_monthly_line_rejects_source_unit_mismatch(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-UNIT", self.ks2_doc_1
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "Единица измерения КС-2"):
            qr.add_monthly_line(
                report, self.item_id, "10", self.ks2_doc_1, "строка 7",
                "Устройство бетонной подготовки — 10 т", source_unit="т",
            )
        self.assertEqual(qr.list_monthly_lines(report), [])

    def test_monthly_line_accepts_same_unit_with_case_and_spacing_normalized(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-UNIT-OK", self.ks2_doc_1
        )
        qr.add_monthly_line(
            report, self.item_id, "10", self.ks2_doc_1, "строка 8",
            "Устройство бетонной подготовки — 10 м3", source_unit=" М3 ",
        )
        lines = qr.list_monthly_lines(report)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["source_document_name"], "ks2-2026-01.pdf")


    def test_monthly_line_normalizes_superscript_unit_powers_without_merging_dimensions(self):
        cubic_report = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-CUBIC-UNIT-EQUIVALENT", self.ks2_doc_1
        )
        qr.add_monthly_line(
            cubic_report, self.item_id, "5", self.ks2_doc_1, "строка 19",
            "Устройство бетонной подготовки — 5 м³", source_unit="м³",
        )
        square_item = qr.add_contract_item(
            self.contract_id, "1.2", "Устройство гидроизоляции",
            "м²", "100", self.contract_doc, "таблица 2, строка 5",
            "Устройство гидроизоляции — 100 м²",
        )
        square_report = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-SQUARE-UNIT", self.ks2_doc_1
        )
        qr.add_monthly_line(
            square_report, square_item, "10", self.ks2_doc_1, "строка 20",
            "Устройство гидроизоляции — 10 м2", source_unit="м2",
        )
        cubic_report = qr.create_monthly_report(
            self.contract_id, "2026-04", "КС-2-CUBIC-UNIT", self.ks2_doc_2
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "Единица измерения КС-2"):
            qr.add_monthly_line(
                cubic_report, square_item, "5", self.ks2_doc_2, "строка 21",
                "Устройство гидроизоляции — 5 м³", source_unit="м³",
            )
        self.assertEqual(len(qr.list_monthly_lines(cubic_report)), 0)

    def test_contract_register_reports_include_bound_source_document(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-REGISTER-SOURCE", self.ks2_doc_2
        )
        register = qr.get_contract_register(self.contract_id)
        found = next(row for row in register["reports"] if row["id"] == report)
        self.assertEqual(found["source_document_id"], self.ks2_doc_2)

    def test_monthly_line_must_match_report_source_document(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-SOURCE-MISMATCH", self.ks2_doc_1
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "не совпадает с документом"):
            qr.add_monthly_line(
                report, self.item_id, "10", self.ks2_doc_2, "таблица 1, строка 11",
                "Строка из другого КС-2", source_unit="м3",
            )
        self.assertEqual(qr.list_monthly_lines(report), [])

    def test_source_document_must_belong_to_same_project(self):
        other_project = db.add_project("Другой объект")
        foreign_doc = db.add_document(
            other_project, "foreign.pdf", db.FILES_DIR / "foreign.pdf"
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "выбранном строительном объекте"):
            qr.create_monthly_report(
                self.contract_id, "2026-03", "КС-2-04", foreign_doc
            )

    def test_invalid_or_nonpositive_quantity_is_rejected(self):
        with self.assertRaisesRegex(qr.QuantityRegisterError, "больше нуля"):
            qr.add_contract_item(
                self.contract_id, "1.2", "Неверная позиция", "м3", "-5",
                self.contract_doc, "строка 5", "Количество -5",
            )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "корректное число"):
            qr.add_contract_item(
                self.contract_id, "1.3", "Неверная позиция", "м3", "много",
                self.contract_doc, "строка 6", "Количество не указано",
            )

    def test_quantity_rejects_exponent_underscores_and_non_ascii_digits(self):
        for value in ("1e3", "1E+3", "1_000", "１２３", "١٢٣", "1٢3"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(qr.QuantityRegisterError, "корректное число"):
                    qr.add_contract_item(
                        self.contract_id, "1.2", "Неверная запись количества",
                        "м3", value, self.contract_doc, "строка 5", "Неподдерживаемая запись",
                    )

    def test_quantity_accepts_plain_decimal_comma_and_dot(self):
        for index, value in enumerate(("1,25", "2.50"), start=2):
            item_id = qr.add_contract_item(
                self.contract_id, f"1.{index}", "Позиция с десятичным количеством",
                "м3", value, self.contract_doc, f"строка {index}", "Десятичное количество",
            )
            register = qr.get_contract_register(self.contract_id)
            item = next(row for row in register["items"] if row["item_id"] == item_id)
            self.assertEqual(item["contract_quantity"], "1.25" if index == 2 else "2.5")

    def test_approved_report_is_immutable(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-05", self.ks2_doc_1
        )
        qr.add_monthly_line(
            report, self.item_id, "10", self.ks2_doc_1, "строка 1", "10 м3",
            source_unit="м3",
        )
        qr.approve_monthly_report(report)
        with self.assertRaisesRegex(qr.QuantityRegisterError, "только черновик"):
            qr.add_monthly_line(
                report, self.item_id, "1", self.ks2_doc_1, "строка 2", "1 м3", source_unit="м3"
            )

    def test_over_contract_volume_is_reported_not_silently_hidden(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-06", self.ks2_doc_1
        )
        qr.add_monthly_line(
            report, self.item_id, "105", self.ks2_doc_1, "строка 1", "105 м3", source_unit="м3"
        )
        qr.approve_monthly_report(report)
        item = qr.get_contract_register(self.contract_id)["items"][0]
        self.assertTrue(item["over_contract"])
        self.assertEqual(item["remaining_quantity"], "-5")


    def test_same_source_line_cannot_be_assigned_to_two_contract_items(self):
        second_item_id = qr.add_contract_item(
            self.contract_id, "1.2", "Другая договорная позиция",
            "м3", "50", self.contract_doc, "таблица 2, строка 5",
            "Другая позиция — 50 м3",
        )
        report = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-CROSS-ITEM-DUP", self.ks2_doc_1
        )
        source_locator = "таблица 1, строка 9"
        qr.add_monthly_line(
            report, self.item_id, "10", self.ks2_doc_1, source_locator,
            "Одна исходная строка — 10 м3", source_unit="м3",
        )
        with self.assertRaisesRegex(qr.DuplicateQuantityLineError, "уже учтена"):
            qr.add_monthly_line(
                report, second_item_id, "10", self.ks2_doc_1, source_locator,
                "Та же исходная строка", source_unit="м3",
            )


    def test_duplicate_source_locator_normalizes_unicode_compatibility_forms(self):
        first = qr.create_monthly_report(
            self.contract_id, "2026-03", "КС-2-LOCATOR-NFKC-1", self.ks2_doc_1
        )
        qr.add_monthly_line(
            first, self.item_id, "10", self.ks2_doc_1, "таблица 1, строка １２",
            "Первая запись — 10 м3", source_unit="м3",
        )
        second = qr.create_monthly_report(
            self.contract_id, "2026-04", "КС-2-LOCATOR-NFKC-2", self.ks2_doc_1
        )
        with self.assertRaisesRegex(qr.DuplicateQuantityLineError, "уже учтена"):
            qr.add_monthly_line(
                second, self.item_id, "10", self.ks2_doc_1, "таблица 1, строка 12",
                "Повтор той же исходной строки", source_unit="м3",
            )
        self.assertEqual(qr.list_monthly_lines(second), [])


    def test_batch_import_rolls_back_every_line_when_one_line_is_invalid(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-04", "КС-2-ATOMIC-INVALID", self.ks2_doc_1
        )
        lines = [
            {
                "contract_item_id": self.item_id, "quantity": "10",
                "source_document_id": self.ks2_doc_1,
                "source_locator": "таблица 1, строка 10",
                "evidence": "Первая корректная строка — 10 м3",
                "source_unit": "м3",
            },
            {
                "contract_item_id": self.item_id, "quantity": "5",
                "source_document_id": self.ks2_doc_1,
                "source_locator": "таблица 1, строка 11",
                "evidence": "Вторая строка с неверной единицей — 5 т",
                "source_unit": "т",
            },
        ]
        with self.assertRaisesRegex(qr.QuantityRegisterError, "Единица измерения"):
            qr.add_monthly_lines(report, lines)
        self.assertEqual(qr.list_monthly_lines(report), [])

    def test_batch_import_rolls_back_duplicate_source_inside_batch(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-04", "КС-2-ATOMIC-DUP", self.ks2_doc_1
        )
        shared = {
            "contract_item_id": self.item_id, "quantity": "10",
            "source_document_id": self.ks2_doc_1,
            "source_locator": "таблица 1, строка 12",
            "evidence": "Одна исходная строка — 10 м3",
            "source_unit": "м3",
        }
        with self.assertRaisesRegex(qr.DuplicateQuantityLineError, "уже учтена"):
            qr.add_monthly_lines(report, [shared, shared])
        self.assertEqual(qr.list_monthly_lines(report), [])



    def test_contract_batch_rolls_back_all_items_on_duplicate_code(self):
        items = [
            {
                "item_code": "2.1", "description": "Первая позиция",
                "unit": "м3", "contract_quantity": "10",
                "source_document_id": self.contract_doc,
                "source_locator": "таблица 3, строка 1", "evidence": "Первая — 10 м3",
            },
            {
                "item_code": "2.1", "description": "Дублирующая позиция",
                "unit": "м3", "contract_quantity": "5",
                "source_document_id": self.contract_doc,
                "source_locator": "таблица 3, строка 2", "evidence": "Вторая — 5 м3",
            },
        ]
        with self.assertRaisesRegex(qr.QuantityRegisterError, "таким шифром уже есть"):
            qr.add_contract_items(self.contract_id, items)
        register = qr.get_contract_register(self.contract_id)
        self.assertEqual(len(register["items"]), 1)

    def test_contract_item_code_rejects_unicode_compatibility_duplicate(self):
        qr.add_contract_item(
            self.contract_id, "２.１", "Первая позиция", "м3", "10",
            self.contract_doc, "таблица 3, строка 1", "Первая позиция — 10 м3",
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "с учётом Unicode-форм"):
            qr.add_contract_item(
                self.contract_id, "2.1", "Та же позиция", "м3", "5",
                self.contract_doc, "таблица 3, строка 2", "Повторная позиция — 5 м3",
            )
        items = qr.get_contract_register(self.contract_id)["items"]
        self.assertEqual(len(items), 2)  # Original fixture item plus one new item.
        self.assertEqual(items[-1]["item_code"], "２.１")

    def test_contract_item_code_rejects_whitespace_variant(self):
        qr.add_contract_item(
            self.contract_id, "2. 1", "Первая позиция", "м3", "10",
            self.contract_doc, "таблица 3, строка 1", "Первая позиция — 10 м3",
        )
        with self.assertRaisesRegex(qr.QuantityRegisterError, "с учётом Unicode-форм"):
            qr.add_contract_item(
                self.contract_id, "2.  1", "Та же позиция", "м3", "5",
                self.contract_doc, "таблица 3, строка 2", "Повторная позиция — 5 м3",
            )

    def test_contract_batch_rolls_back_when_later_item_has_invalid_quantity(self):
        items = [
            {
                "item_code": "3.1", "description": "Корректная позиция",
                "unit": "м3", "contract_quantity": "10",
                "source_document_id": self.contract_doc,
                "source_locator": "таблица 4, строка 1", "evidence": "10 м3",
            },
            {
                "item_code": "3.2", "description": "Некорректная позиция",
                "unit": "м3", "contract_quantity": "0",
                "source_document_id": self.contract_doc,
                "source_locator": "таблица 4, строка 2", "evidence": "0 м3",
            },
        ]
        with self.assertRaisesRegex(qr.QuantityRegisterError, "больше нуля"):
            qr.add_contract_items(self.contract_id, items)
        self.assertEqual(len(qr.get_contract_register(self.contract_id)["items"]), 1)

    def test_contract_batch_rejects_foreign_source_and_rolls_back(self):
        other_project = db.add_project("Другой объект для пакетного импорта")
        foreign_doc = db.add_document(
            other_project, "foreign-contract.pdf", db.FILES_DIR / "foreign-contract.pdf"
        )
        items = [
            {
                "item_code": "4.1", "description": "Корректная позиция",
                "unit": "м3", "contract_quantity": "10",
                "source_document_id": self.contract_doc,
                "source_locator": "таблица 5, строка 1", "evidence": "10 м3",
            },
            {
                "item_code": "4.2", "description": "Чужой источник",
                "unit": "м3", "contract_quantity": "5",
                "source_document_id": foreign_doc,
                "source_locator": "таблица 5, строка 2", "evidence": "5 м3",
            },
        ]
        with self.assertRaisesRegex(qr.QuantityRegisterError, "выбранном строительном объекте"):
            qr.add_contract_items(self.contract_id, items)
        self.assertEqual(len(qr.get_contract_register(self.contract_id)["items"]), 1)



    def test_end_to_end_contract_import_ks2_monthly_and_cumulative_register(self):
        from app import contract_parser, ks2_parser

        contract_candidates = contract_parser.parse_contract_segments([{
            "locator": "страница 4, таблица 2, строка 7",
            "text": "Шифр позиции | Наименование работ | Ед. изм. | Количество по договору\n"
                    "2.4.1 | Устройство бетонной подготовки | м3 | 100",
        }], self.contract_doc)
        self.assertEqual(len(contract_candidates), 1)
        self.assertTrue(contract_candidates[0]["review_required"])

        # Simulate the engineer selecting and confirming the reviewed contract row.
        qr.add_contract_items(self.contract_id, [{
            "item_code": contract_candidates[0]["item_code"],
            "description": contract_candidates[0]["description"],
            "unit": contract_candidates[0]["unit"],
            "contract_quantity": contract_candidates[0]["quantity"],
            "source_document_id": contract_candidates[0]["source_document_id"],
            "source_locator": contract_candidates[0]["source_locator"],
            "evidence": contract_candidates[0]["evidence"],
        }])
        contract_item = next(
            item for item in qr.get_contract_register(self.contract_id)["items"]
            if item["item_code"] == contract_candidates[0]["item_code"]
        )

        def import_and_review_ks2(report_id, source_id, period_quantity, locator):
            candidates = ks2_parser.parse_ks2_segments([{
                "locator": locator,
                "text": "Шифр позиции | Наименование работ | Ед. изм. | Количество\n"
                        f"2.4.1 | Устройство бетонной подготовки | м3 | {period_quantity}",
            }], source_id, [contract_item])
            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0]["suggested_item_id"], contract_item["item_id"])
            self.assertTrue(candidates[0]["review_required"])

            # The UI requires an explicit engineer selection; the test models that decision.
            qr.add_monthly_lines(report_id, [{
                "contract_item_id": contract_item["item_id"],
                "quantity": candidates[0]["quantity"],
                "source_document_id": source_id,
                "source_locator": candidates[0]["source_locator"],
                "evidence": candidates[0]["evidence"],
                "source_unit": candidates[0]["unit"],
            }])

        january = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-ИНТЕГРАЦИЯ-01", self.ks2_doc_1
        )
        import_and_review_ks2(
            january, self.ks2_doc_1, "30", "лист КС-2, таблица 1, строка 3"
        )
        qr.approve_monthly_report(january)

        february = qr.create_monthly_report(
            self.contract_id, "2026-02", "КС-2-ИНТЕГРАЦИЯ-02", self.ks2_doc_2
        )
        import_and_review_ks2(
            february, self.ks2_doc_2, "20", "лист КС-2, таблица 1, строка 3"
        )

        draft_register = qr.get_contract_register(self.contract_id)
        draft_item = next(
            item for item in draft_register["items"]
            if item["item_code"] == contract_candidates[0]["item_code"]
        )
        self.assertEqual(draft_item["contract_quantity"], "100")
        self.assertEqual(draft_item["approved_quantity"], "30")
        self.assertEqual(draft_item["draft_quantity"], "20")
        self.assertEqual(draft_item["remaining_quantity"], "70")
        self.assertEqual([r["status"] for r in draft_register["reports"]], ["approved", "draft"])

        qr.approve_monthly_report(february)
        final_register = qr.get_contract_register(self.contract_id)
        final_item = next(
            item for item in final_register["items"]
            if item["item_code"] == contract_candidates[0]["item_code"]
        )
        self.assertEqual(final_item["approved_quantity"], "50")
        self.assertEqual(final_item["draft_quantity"], "0")
        self.assertEqual(final_item["remaining_quantity"], "50")
        self.assertFalse(final_item["over_contract"])


    def test_project_deletion_cascades_all_quantity_records_without_orphans(self):
        report = qr.create_monthly_report(
            self.contract_id, "2026-12", "КС-2-PROJECT-DELETE", self.ks2_doc_1
        )
        qr.add_monthly_line(
            report, self.item_id, "10", self.ks2_doc_1,
            "таблица 1, строка 3", "Объём для проверки каскадного удаления",
            source_unit="м3",
        )

        db.delete_project(self.project_id)

        with db.connect() as con:
            for table in (
                "quantity_monthly_lines",
                "quantity_monthly_reports",
                "quantity_contract_items",
                "quantity_contracts",
                "documents",
            ):
                count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                self.assertEqual(count, 0, table)
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
