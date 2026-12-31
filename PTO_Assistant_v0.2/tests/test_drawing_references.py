import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import database as db
from app import quantity_register as qr
from app import drawing_references as dr


class DrawingReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = Path(self.temp.name) / "data"
        db.FILES_DIR = db.APP_DIR / "files"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.init_db()
        self.project_id = db.add_project("Объект привязки к чертежам")
        self.contract_doc = self.add_document("contract.pdf")
        self.ks2_doc = self.add_document("ks2.pdf")
        self.drawing_doc = self.add_document("drawing.pdf")
        self.contract_id = qr.create_contract(
            self.project_id, "ДОГ-01", "Строительные работы", self.contract_doc
        )
        self.item_id = qr.add_contract_item(
            self.contract_id, "1.1", "Устройство бетонной подготовки", "м3",
            "100", self.contract_doc, "таблица 1, строка 2", "100 м3"
        )
        report = qr.create_monthly_report(
            self.contract_id, "2026-01", "КС-2-01", self.ks2_doc
        )
        self.line_id = qr.add_monthly_line(
            report, self.item_id, "12", self.ks2_doc, "таблица 1, строка 3", "12 м3", "м3"
        )

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old
        self.temp.cleanup()

    def add_document(self, name):
        return db.add_document(
            self.project_id, name, db.FILES_DIR / name, category="Исходный документ"
        )

    def test_reference_is_created_as_unreviewed_with_provenance(self):
        reference_id = dr.create_reference(
            self.line_id, self.drawing_doc, "лист КЖ-3, оси А-В/1-4",
            "axis", "А-В/1-4", "План фундаментов, фрагмент в осях А-В/1-4",
            "medium"
        )
        rows = dr.list_references(self.line_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], reference_id)
        self.assertEqual(rows[0]["drawing_name"], "drawing.pdf")
        self.assertEqual(rows[0]["status"], "needs_review")
        self.assertEqual(rows[0]["evidence"], "План фундаментов, фрагмент в осях А-В/1-4")

    def test_reference_must_use_document_from_same_project(self):
        other_project = db.add_project("Другой объект")
        foreign_drawing = db.add_document(
            other_project, "foreign-drawing.pdf", db.FILES_DIR / "foreign-drawing.pdf"
        )
        with self.assertRaisesRegex(dr.DrawingReferenceError, "тот же строительный объект"):
            dr.create_reference(
                self.line_id, foreign_drawing, "лист 1", "sheet", "1", "Фрагмент листа"
            )

    def test_review_decision_is_one_time_only(self):
        reference_id = dr.create_reference(
            self.line_id, self.drawing_doc, "лист КЖ-3", "sheet", "КЖ-3",
            "Номер листа указан в основной надписи"
        )
        self.assertEqual(dr.review_reference(reference_id, "confirmed"), "confirmed")
        with self.assertRaisesRegex(dr.DrawingReferenceError, "уже проверена"):
            dr.review_reference(reference_id, "rejected")

    def test_invalid_type_and_empty_evidence_are_rejected(self):
        with self.assertRaisesRegex(dr.DrawingReferenceError, "Недопустимый тип"):
            dr.create_reference(
                self.line_id, self.drawing_doc, "лист 1", "guess", "ось А",
                "Текст"
            )
        with self.assertRaisesRegex(dr.DrawingReferenceError, "Фрагмент-основание"):
            dr.create_reference(
                self.line_id, self.drawing_doc, "лист 1", "axis", "ось А", ""
            )

    def test_duplicate_reference_is_rejected(self):
        args = (
            self.line_id, self.drawing_doc, "лист КЖ-3", "sheet", "КЖ-3",
            "Номер листа в основной надписи"
        )
        dr.create_reference(*args)
        with self.assertRaisesRegex(dr.DrawingReferenceError, "уже зарегистрирована"):
            dr.create_reference(*args)


    def test_deleting_project_cascades_all_quantity_and_drawing_records(self):
        reference_id = dr.create_reference(
            self.line_id, self.drawing_doc, "лист КЖ-3", "sheet", "КЖ-3",
            "Номер листа указан в основной надписи"
        )
        self.assertTrue(reference_id)

        db.delete_project(self.project_id)

        with db.connect() as con:
            for table in (
                "projects",
                "documents",
                "quantity_contracts",
                "quantity_contract_items",
                "quantity_monthly_reports",
                "quantity_monthly_lines",
                "quantity_drawing_references",
            ):
                count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                self.assertEqual(count, 0, f"Остались записи в таблице {table}")


if __name__ == "__main__":
    unittest.main()
