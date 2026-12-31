import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from docx import Document

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app import database as db, document_storage, id_document_templates
from app.document_generation import DraftDocumentError, generate_draft_docx, _normative_status_rows


class DraftDocumentGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_values = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = self.root / "app-data"
        db.FILES_DIR = db.APP_DIR / "Файлы объектов"
        db.DB_PATH = db.APP_DIR / "pto_assistant.sqlite3"
        db.init_db()
        self.project_id = db.add_project(
            "Тестовый объект", customer="Заказчик", contractor="Подрядчик"
        )
        self.other_project_id = db.add_project("Другой объект")
        source = self.root / "договор.pdf"
        source.write_bytes(b"test source")
        self.source = document_storage.store_document(
            self.project_id, source, db.FILES_DIR / "1_Тестовый объект"
        )

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old_values
        self.temp.cleanup()

    def test_generates_draft_with_missing_fields_and_source_traceability(self):
        output = self.root / "output" / "draft.docx"
        result = generate_draft_docx(
            self.project_id,
            "Рабочая заготовка АОСР",
            "Акт освидетельствования скрытых работ — черновик",
            fields=[
                {"label": "Дата выполнения работ", "value": ""},
                {"label": "Представитель подрядчика", "value": "Иванов И.И."},
            ],
            sections=[{"heading": "Выполненные работы", "content": "Описание по первичным документам."}],
            sources=[{
                "document_id": self.source["id"],
                "locator": "лист 4, пункт 2",
                "evidence": "Основание из договора",
            }],
            output_path=output,
        )

        self.assertEqual(result, output)
        self.assertTrue(output.is_file())
        parsed = Document(str(output))
        text = "\n".join(p.text for p in parsed.paragraphs)
        for table in parsed.tables:
            text += "\n" + "\n".join(
                cell.text for row in table.rows for cell in row.cells
            )
        self.assertIn("ЧЕРНОВИК", text)
        self.assertIn("НЕ ЗАПОЛНЕНО", text)
        self.assertIn("договор.pdf", text)
        self.assertIn("лист 4, пункт 2", text)
        self.assertIn("Заказчик", text)

    def test_rejects_source_from_another_project(self):
        other_source = self.root / "other.pdf"
        other_source.write_bytes(b"other")
        other = document_storage.store_document(
            self.other_project_id, other_source, db.FILES_DIR / "2_Другой объект"
        )
        with self.assertRaisesRegex(DraftDocumentError, "не найден в выбранном"):
            generate_draft_docx(
                self.project_id, "Черновик", "Тест",
                fields=[], sections=[],
                sources=[{
                    "document_id": other["id"],
                    "locator": "стр. 1",
                    "evidence": "Фрагмент",
                }],
                output_path=self.root / "bad.docx",
            )

    def test_rejects_missing_project_and_invalid_output_extension(self):
        with self.assertRaisesRegex(DraftDocumentError, "не найден"):
            generate_draft_docx(
                999999, "Черновик", "Тест", [], [],
                output_path=self.root / "missing.docx",
            )
        with self.assertRaisesRegex(DraftDocumentError, "расширением .docx"):
            generate_draft_docx(
                self.project_id, "Черновик", "Тест", [], [],
                output_path=self.root / "bad.pdf",
            )

    def test_requires_source_locator_and_evidence(self):
        with self.assertRaisesRegex(DraftDocumentError, "локатор"):
            generate_draft_docx(
                self.project_id, "Черновик", "Тест", [], [],
                sources=[{
                    "document_id": self.source["id"],
                    "locator": "",
                    "evidence": "Фрагмент",
                }],
                output_path=self.root / "bad.docx",
            )


    def test_aosr_uses_specialized_fields_sections_and_reviewable_signatures(self):
        output = self.root / "output" / "aosr.docx"
        generate_draft_docx(
            self.project_id,
            "АОСР",
            "Акт освидетельствования скрытых работ — черновик",
            fields=[{"label": "Номер", "value": "АОСР-01"}],
            sections=[{"heading": "Описание выполненных работ", "content": "Работы предъявлены к осмотру."}],
            sources=[{
                "document_id": self.source["id"],
                "locator": "лист 4",
                "evidence": "Рабочий чертёж",
            }],
            output_path=output,
        )
        parsed = Document(str(output))
        paragraphs = "\\n".join(p.text for p in parsed.paragraphs)
        table_text = "\\n".join(
            cell.text for table in parsed.tables for row in table.rows for cell in row.cells
        )
        full_text = paragraphs + "\\n" + table_text
        for expected in (
            "Результаты осмотра, измерений и испытаний",
            "Последующие работы",
            "Приложения и подтверждающие документы",
            "Участники и подписи",
            "Представитель лица, осуществляющего строительство",
            "не утверждением об обязательном составе",
            "НЕ ЗАПОЛНЕНО",
            "лист 4",
        ):
            self.assertIn(expected, full_text)

    

    def test_generic_draft_does_not_receive_executive_scheme_fields(self):
        output = self.root / "output" / "generic.docx"
        generate_draft_docx(
            self.project_id,
            "Произвольный документ ИД — черновик",
            "Общий черновик",
            fields=[{"label": "Номер", "value": "ИД-01"}],
            sections=[],
            output_path=output,
        )
        parsed = Document(str(output))
        text = "\\n".join(p.text for p in parsed.paragraphs)
        for table in parsed.tables:
            text += "\\n" + "\\n".join(
                cell.text for row in table.rows for cell in row.cells
            )
        self.assertNotIn("Фактические геометрические параметры", text)
        self.assertNotIn("Методика измерений", text)


    def test_executive_scheme_has_measurement_and_design_comparison_structure(self):
        output = self.root / "output" / "executive_scheme.docx"
        generate_draft_docx(
            self.project_id,
            "Исполнительная схема — рабочая заготовка",
            "Исполнительная схема — черновик",
            fields=[
                {"label": "Номер документа", "value": "ИС-01"},
                {"label": "Оси", "value": "А-Б/1-3"},
            ],
            sections=[
                {"heading": "Описание выполненных работ", "content": "Участок предъявлен для проверки."}
            ],
            sources=[{
                "document_id": self.source["id"],
                "locator": "лист КЖ-3, фрагмент 2",
                "evidence": "Проектное положение элемента",
            }],
            output_path=output,
        )
        parsed = Document(str(output))
        paragraphs = "\\n".join(p.text for p in parsed.paragraphs)
        table_text = "\\n".join(
            cell.text for table in parsed.tables for row in table.rows for cell in row.cells
        )
        full_text = paragraphs + "\\n" + table_text
        for expected in (
            "Фактические геометрические параметры и измеренные значения",
            "Единицы измерения и точность измерений",
            "Метод и дата выполнения измерений",
            "Использованные приборы и сведения об их поверке",
            "Сопоставление с проектными решениями",
            "Зафиксированные отступления и сведения об их согласовании (если имеются)",
            "Документ согласования отступлений с лицом, подготовившим проектную документацию",
            "Исполнитель съёмки и организация",
            "не утверждением об обязательном составе",
            "НЕ ЗАПОЛНЕНО",
            "лист КЖ-3, фрагмент 2",
        ):
            self.assertIn(expected, full_text)
        self.assertNotIn("Соответствует проекту", full_text)
    
    

    def test_aosr_specialized_values_are_written_without_replacing_them_with_placeholders(self):
        output = self.root / "output" / "aosr_filled.docx"
        generate_draft_docx(
            self.project_id,
            "АОСР — рабочая заготовка",
            "АОСР — черновик",
            fields=[
                {"label": "Номер акта", "value": "АОСР-2026-014"},
                {"label": "Заключение по результатам освидетельствования", "value": "Работы выполнены по проекту; замечаний нет."},
            ],
            sections=[
                {"heading": "Предъявленные к освидетельствованию работы", "content": "Армирование плиты перекрытия, участок оси А–Б."},
            ],
            output_path=output,
        )
        parsed = Document(str(output))
        table_values = {
            row.cells[0].text: row.cells[1].text
            for table in parsed.tables
            for row in table.rows
        }
        self.assertEqual(table_values["Номер акта"], "АОСР-2026-014")
        self.assertEqual(
            table_values["Заключение по результатам освидетельствования"],
            "Работы выполнены по проекту; замечаний нет.",
        )
        paragraphs = "\\n".join(p.text for p in parsed.paragraphs)
        self.assertIn("Армирование плиты перекрытия, участок оси А–Б.", paragraphs)
        self.assertNotIn("НЕ ЗАПОЛНЕНО", table_values["Номер акта"])
        self.assertNotIn(
            "НЕ ЗАПОЛНЕНО",
            table_values["Заключение по результатам освидетельствования"],
        )

    def test_executive_scheme_specialized_values_are_written_without_placeholders(self):
        output = self.root / "output" / "scheme_filled.docx"
        generate_draft_docx(
            self.project_id,
            "Исполнительная схема — рабочая заготовка",
            "Исполнительная схема — черновик",
            fields=[
                {"label": "Фактические геометрические параметры и измеренные значения", "value": "Длина 6,002 м; ширина 3,998 м."},
                {"label": "Метод и дата выполнения измерений", "value": "Тахеометрическая съёмка, 26.12.2026."},
            ],
            sections=[
                {"heading": "Фактические размеры, координаты и высотные отметки", "content": "Отметка верха +3,600; координаты приведены на схеме."},
            ],
            output_path=output,
        )
        parsed = Document(str(output))
        table_values = {
            row.cells[0].text: row.cells[1].text
            for table in parsed.tables
            for row in table.rows
        }
        self.assertEqual(
            table_values["Фактические геометрические параметры и измеренные значения"],
            "Длина 6,002 м; ширина 3,998 м.",
        )
        self.assertEqual(
            table_values["Метод и дата выполнения измерений"],
            "Тахеометрическая съёмка, 26.12.2026.",
        )
        paragraphs = "\\n".join(p.text for p in parsed.paragraphs)
        self.assertIn("Отметка верха +3,600; координаты приведены на схеме.", paragraphs)
        self.assertNotIn(
            "НЕ ЗАПОЛНЕНО",
            table_values["Фактические геометрические параметры и измеренные значения"],
        )



    def test_aosr_template_tracks_order_344_sample_and_exposes_normative_basis(self):
        template = id_document_templates.get_document_template("АОСР — рабочая заготовка")
        self.assertEqual(template["key"], "aosr")
        required_fields = (
            "Застройщик / технический заказчик / лицо, ответственное за эксплуатацию / региональный оператор",
            "Представитель застройщика / технического заказчика по строительному контролю (должность, Ф.И.О., НРС при необходимости, полномочия)",
            "Представитель лица, выполнившего освидетельствуемые работы (если работы выполнялись иным лицом)",
            "Документы, подтверждающие соответствие работ (исполнительные схемы, чертежи, экспертизы, обследования, лабораторные и иные испытания)",
            "Технические регламенты, иные нормативные правовые акты и структурные единицы, а также разделы проектной / рабочей документации",
            "Количество экземпляров (для бумажного документа)",
        )
        for label in required_fields:
            self.assertIn(label, template["fields"])
        for heading in (
            "Результаты осмотра, измерений и испытаний",
            "Последующие работы",
            "Приложения и подтверждающие документы",
        ):
            self.assertIn(heading, template["sections"])
        self.assertEqual(
            template["normative_basis"][0]["designation"],
            "Приказ Минстроя России от 16.05.2023 № 344/пр",
        )
        self.assertEqual(
            template["normative_basis"][0]["edition_effective_from"],
            "2026-03-01",
        )

    def test_aosr_draft_displays_reference_sources_without_claiming_applicability(self):
        output = self.root / "output" / "aosr_normative_basis.docx"
        # The registry metadata was last checked on 2026-12-26. Freeze the
        # document-generation clock so this test stays deterministic on later days.
        with patch("app.document_generation.datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
            generate_draft_docx(
                self.project_id,
                "АОСР — рабочая заготовка",
                "АОСР — черновик",
                fields=[{"label": "Номер акта", "value": "АОСР-TEST-01"}],
                sections=[],
                output_path=output,
            )
        parsed = Document(str(output))
        text = "\\n".join(p.text for p in parsed.paragraphs)
        for table in parsed.tables:
            text += "\\n" + "\\n".join(
                cell.text for row in table.rows for cell in row.cells
            )
        self.assertIn("Нормативные источники и проверка временного статуса", text)
        self.assertIn("Приказ Минстроя России № 344/пр", text)
        self.assertIn("не подтверждает применимость", text)
        self.assertIn("проверка выполнена на дату", text.lower())
        self.assertIn("Редакция/изменение действует с: 2026-03-01", text)
        self.assertIn("Метаданные проверены по состоянию на: 2026-12-26", text)
        self.assertIn("ВРЕМЕННОЙ СТАТУС: ДЕЙСТВУЕТ", text)

    def test_unknown_normative_reference_is_explicitly_flagged(self):
        rows = _normative_status_rows(
            [{
                "registry_id": "missing-standard",
                "designation": "Неизвестный СП",
                "reference": "пункт 1",
                "source_url": "https://example.invalid",
            }],
            "2026-12-26",
        )
        self.assertEqual(rows[0]["status"], "unknown_normative")
        self.assertIn("НЕТ В РЕЕСТРЕ", rows[0]["status_label"])
        self.assertEqual(rows[0]["verified_on"], "не установлена")
        self.assertEqual(rows[0]["edition_effective_from"], "не установлена")

    def test_not_yet_effective_and_expired_norms_have_distinct_status_labels(self):
        fake_record = {
            "designation": "Тестовый норматив",
            "metadata_verified_on": "2030-01-01",
            "official_url": "https://example.invalid",
        }
        basis = [{"registry_id": "test-record", "reference": "пункт 2"}]
        with patch("app.document_generation.normative_registry.get_document", return_value=fake_record), \
             patch("app.document_generation.normative_registry.validity_status", side_effect=["not_yet_effective", "expired"]):
            before = _normative_status_rows(basis, "2026-12-26")[0]
            after = _normative_status_rows(basis, "2026-12-27")[0]
        self.assertEqual(before["status"], "not_yet_effective")
        self.assertIn("ЕЩЁ НЕ ВСТУПИЛ", before["status_label"])
        self.assertEqual(after["status"], "expired")
        self.assertIn("СРОК ДЕЙСТВИЯ ИСТЁК", after["status_label"])


    def test_geodetic_scheme_is_separate_and_tracks_order_344_item_8(self):
        template = id_document_templates.get_document_template(
            "Исполнительная геодезическая схема фактического положения — рабочая заготовка"
        )
        self.assertEqual(template["key"], "executive_geodetic_scheme")
        self.assertIn("пункт 8", template["normative_basis"][0]["reference"])
        for label in (
            "Фактические плановые координаты характерных точек",
            "Фактические высотные отметки характерных точек",
            "Разбивочная основа, система координат и система высот",
            "Точность измерений и оценка погрешности",
            "Геодезические приборы, заводские номера и сведения о поверке / калибровке",
        ):
            self.assertIn(label, template["fields"])
        self.assertIn("applicability_note", template)
        self.assertNotIn(
            "Профиль участка сети: длины, уклоны, глубины, отметки лотка / верха и характерные точки (если применимо)",
            template["fields"],
        )

    def test_results_scheme_is_separate_and_tracks_order_344_item_9(self):
        template = id_document_templates.get_document_template(
            "Исполнительная схема результатов работ / профиль сети — рабочая заготовка"
        )
        self.assertEqual(template["key"], "executive_results_scheme")
        self.assertIn("пункт 9", template["normative_basis"][0]["reference"])
        for label in (
            "Результаты выполненных работ и фактические параметры",
            "Профиль участка сети: длины, уклоны, глубины, отметки лотка / верха и характерные точки (если применимо)",
            "Выявленные отступления от проектной документации",
            "Реквизиты письменного согласования отступлений с лицом, подготовившим проектную документацию",
        ):
            self.assertIn(label, template["fields"])
        self.assertIn("проектировщиком", template["applicability_note"].lower())
        self.assertEqual(
            [item["registry_id"] for item in template["normative_basis"]],
            ["ru-minstroy-344-pr-2023"],
        )
        self.assertIn("СП 126.13330.2017 и ГОСТ Р 51872-2024 не назначаются автоматически",
                      template["applicability_note"])
        self.assertNotIn(
            "Фактические плановые координаты характерных точек",
            template["fields"],
        )

    def test_legacy_executive_scheme_alias_and_template_copies_are_preserved(self):
        legacy = id_document_templates.get_document_template(
            "Исполнительная схема — рабочая заготовка"
        )
        self.assertEqual(legacy["key"], "executive_scheme")
        legacy["fields"].append("TEST MUTATION")
        fresh = id_document_templates.get_document_template("Исполнительная схема")
        self.assertNotIn("TEST MUTATION", fresh["fields"])
        geodetic = id_document_templates.get_document_template("геодезическая схема")
        geodetic["normative_basis"][0]["reference"] = "MUTATED"
        fresh_geodetic = id_document_templates.get_document_template("геодезическая схема")
        self.assertIn("пункт 8", fresh_geodetic["normative_basis"][0]["reference"])



    def test_scheme_specific_applicability_cautions_are_written_into_docx(self):
        cases = (
            (
                "Исполнительная геодезическая схема фактического положения — рабочая заготовка",
                "geodetic_caution.docx",
                "систему координат и высот",
                "пункт 8",
            ),
            (
                "Исполнительная схема результатов работ / профиль сети — рабочая заготовка",
                "results_caution.docx",
                "согласованных с проектировщиком отступлений",
                "пункт 9",
            ),
        )
        for document_type, filename, expected_note, expected_item in cases:
            output = self.root / "output" / filename
            generate_draft_docx(
                self.project_id,
                document_type,
                "Исполнительная схема — черновик",
                fields=[],
                sections=[],
                output_path=output,
            )
            parsed = Document(str(output))
            full_text = "\\n".join(p.text for p in parsed.paragraphs)
            for table in parsed.tables:
                full_text += "\\n" + "\\n".join(
                    cell.text for row in table.rows for cell in row.cells
                )
            self.assertIn("Особенности применимости шаблона", full_text)
            self.assertIn(expected_note, full_text)
            self.assertIn(expected_item, full_text)



if __name__ == "__main__":
    unittest.main()
