"""Формирование проверяемых черновиков документов DOCX с трассировкой источников.

Модуль не создаёт утверждённые формы АОСР и не делает нормативных выводов.
Он формирует рабочую заготовку: незаполненные поля явно помечаются, а
каждое указанное основание связывается с документом объекта и его локатором.
"""
from datetime import datetime
import os
from pathlib import Path
import tempfile

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt

from . import database as db
from . import id_document_templates
from . import normative_registry


_NORMATIVE_STATUS_LABELS = {
    "active": "ВРЕМЕННОЙ СТАТУС: ДЕЙСТВУЕТ ПО ПРОВЕРЕННЫМ МЕТАДАННЫМ",
    "not_yet_effective": "ЕЩЁ НЕ ВСТУПИЛ В СИЛУ",
    "expired": "СРОК ДЕЙСТВИЯ ИСТЁК",
    "not_verified_for_date": "СТАТУС НЕ ПОДТВЕРЖДЁН НА ЭТУ ДАТУ — ТРЕБУЕТСЯ ОБНОВИТЬ РЕЕСТР",
    "unknown_normative": "НЕТ В РЕЕСТРЕ — ТРЕБУЕТСЯ ПРОВЕРКА НОРМАТИВНОГО ДОКУМЕНТА",
}


def _normative_status_rows(normative_basis, as_of):
    """Связывает ссылки шаблона с реестром и возвращает только временной статус."""
    rows = []
    for item in normative_basis or []:
        registry_id = item.get("registry_id")
        record = normative_registry.get_document(registry_id) if registry_id else None
        if record is None:
            status = "unknown_normative"
            verified_on = "не установлена"
            designation = item.get("designation", "Нормативный документ без обозначения")
            source_url = item.get("source_url", "")
            edition_effective_from = item.get("edition_effective_from", "не установлена")
        else:
            status = normative_registry.validity_status(record, as_of)
            verified_on = record.get("metadata_verified_on", "не установлена")
            edition_effective_from = record.get("edition_effective_from", "не установлена")
            designation = record["designation"]
            source_url = record.get("official_text_url") or record.get("official_url") or item.get("source_url", "")
        rows.append({
            "designation": designation,
            "reference": item.get("reference", ""),
            "status": status,
            "status_label": _NORMATIVE_STATUS_LABELS[status],
            "verified_on": verified_on,
            "edition_effective_from": edition_effective_from,
            "source_url": source_url,
        })
    return rows


class DraftDocumentError(ValueError):
    """Ошибка входных данных для подготовки черновика."""


def _required(value, label):
    result = str(value or "").strip()
    if not result:
        raise DraftDocumentError(f"Не заполнено обязательное поле: {label}.")
    return result


def _project(project_id):
    row = next((item for item in db.list_projects() if item["id"] == project_id), None)
    if row is None:
        raise DraftDocumentError("Строительный объект не найден.")
    return row


def _validate_sources(project_id, sources):
    documents = {row["id"]: row for row in db.list_documents(project_id)}
    validated = []
    for index, source in enumerate(sources or [], 1):
        if not isinstance(source, dict):
            raise DraftDocumentError(f"Основание №{index}: ожидается объект с реквизитами источника.")
        try:
            document_id = int(source.get("document_id"))
        except (TypeError, ValueError):
            raise DraftDocumentError(f"Основание №{index}: не указан корректный документ объекта.")
        document = documents.get(document_id)
        if document is None:
            raise DraftDocumentError(
                f"Основание №{index}: документ не найден в выбранном строительном объекте."
            )
        locator = _required(source.get("locator"), f"локатор основания №{index}")
        evidence = _required(source.get("evidence"), f"фрагмент основания №{index}")
        validated.append({
            "document_id": document_id,
            "name": document["original_name"],
            "locator": locator,
            "evidence": evidence,
        })
    return validated


def generate_draft_docx(project_id, document_type, title, fields, sections,
                        sources=None, output_path=None):
    """Создаёт DOCX-черновик; не изменяет БД и не утверждает документ.

    fields: последовательность {"label": str, "value": str}.
    sections: последовательность {"heading": str, "content": str}.
    sources: последовательность {"document_id": int, "locator": str, "evidence": str}.
    """
    project = _project(project_id)
    kind = _required(document_type, "тип документа")
    heading = _required(title, "название документа")
    if not isinstance(fields, (list, tuple)) or not isinstance(sections, (list, tuple)):
        raise DraftDocumentError("Поля и разделы документа должны быть списками.")

    template = id_document_templates.get_document_template(kind)
    template_field_labels = template["fields"] if template else []
    template_section_headings = template["sections"] if template else []

    normalized_fields = []
    for index, field in enumerate(fields, 1):
        if not isinstance(field, dict):
            raise DraftDocumentError(f"Поле №{index}: неверный формат.")
        label = _required(field.get("label"), f"название поля №{index}")
        value = str(field.get("value") or "").strip()
        normalized_fields.append((label, value or "НЕ ЗАПОЛНЕНО — ТРЕБУЕТСЯ ЗАПОЛНИТЬ"))

    existing_field_labels = {label.casefold() for label, _ in normalized_fields}
    for label in template_field_labels:
        if label.casefold() not in existing_field_labels:
            normalized_fields.append((label, "НЕ ЗАПОЛНЕНО — ТРЕБУЕТСЯ ЗАПОЛНИТЬ"))

    normalized_sections = []
    for index, section in enumerate(sections, 1):
        if not isinstance(section, dict):
            raise DraftDocumentError(f"Раздел №{index}: неверный формат.")
        section_heading = _required(section.get("heading"), f"название раздела №{index}")
        content = str(section.get("content") or "").strip()
        normalized_sections.append((section_heading, content or "НЕ ЗАПОЛНЕНО — ТРЕБУЕТСЯ ЗАПОЛНИТЬ"))

    existing_section_headings = {heading.casefold() for heading, _ in normalized_sections}
    for section_heading in template_section_headings:
        if section_heading.casefold() not in existing_section_headings:
            normalized_sections.append((section_heading, "НЕ ЗАПОЛНЕНО — ТРЕБУЕТСЯ ЗАПОЛНИТЬ"))

    validated_sources = _validate_sources(project_id, sources)

    if output_path is None:
        raise DraftDocumentError("Не указан путь сохранения DOCX-файла.")
    destination = Path(output_path)
    if destination.suffix.lower() != ".docx":
        raise DraftDocumentError("Для черновика требуется путь с расширением .docx.")
    destination.parent.mkdir(parents=True, exist_ok=True)

    document = Document()
    section = document.sections[0]
    section.top_margin = Inches(0.7)
    section.bottom_margin = Inches(0.7)
    styles = document.styles
    styles["Normal"].font.name = "Arial"
    styles["Normal"].font.size = Pt(10)

    warning = document.add_paragraph()
    warning.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = warning.add_run("ЧЕРНОВИК — ТРЕБУЕТ ПРОВЕРКИ ИНЖЕНЕРА")
    run.bold = True
    run.font.size = Pt(11)

    title_paragraph = document.add_heading(heading, level=0)
    title_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    document.add_paragraph(f"Тип документа: {kind}")
    document.add_paragraph(f"Строительный объект: {project['name']}")
    if project["customer"]:
        document.add_paragraph(f"Заказчик: {project['customer']}")
    if project["contractor"]:
        document.add_paragraph(f"Подрядчик: {project['contractor']}")
    document.add_paragraph(
        "Подготовлено: " + datetime.now().astimezone().isoformat(timespec="minutes")
    )

    normative_basis = template.get("normative_basis", []) if template else []
    if normative_basis:
        check_date = datetime.now().astimezone().date()
        status_rows = _normative_status_rows(normative_basis, check_date)
        document.add_heading("Нормативные источники и проверка временного статуса", level=1)
        document.add_paragraph(
            "Проверка выполнена на дату: " + check_date.isoformat() + ". "
            "Результат отражает только временной статус по метаданным реестра. "
            "Он не подтверждает применимость нормы к конкретным работам, проекту "
            "или договору и не подтверждает соответствие документа. "
            "Применимость и соответствие требуют отдельной инженерной проверки."
        )
        applicability_note = template.get("applicability_note", "").strip()
        if applicability_note:
            note_paragraph = document.add_paragraph()
            note_paragraph.add_run("Особенности применимости шаблона: ").bold = True
            note_paragraph.add_run(applicability_note)
        for item in status_rows:
            paragraph = document.add_paragraph(style="List Bullet")
            paragraph.add_run(
                f"{item['designation']} — {item['reference']}. "
                f"{item['status_label']}. "
                f"Редакция/изменение действует с: {item['edition_effective_from']}. "
                f"Метаданные проверены по состоянию на: {item['verified_on']}. "
            ).bold = True
            if item["source_url"]:
                paragraph.add_run(f"Источник: {item['source_url']}")

    document.add_heading("Реквизиты и исходные данные", level=1)
    if normalized_fields:
        table = document.add_table(rows=0, cols=2)
        table.style = "Table Grid"
        for label, value in normalized_fields:
            cells = table.add_row().cells
            cells[0].text = label
            cells[1].text = value
    else:
        document.add_paragraph("Поля не заданы.")

    for section_heading, content in normalized_sections:
        document.add_heading(section_heading, level=1)
        for paragraph in content.splitlines():
            document.add_paragraph(paragraph)

    if template and template["signature_roles"]:
        document.add_heading("Участники и подписи", level=1)
        document.add_paragraph(
            "Состав участников и необходимость подписей проверить по документам "
            "конкретного объекта и применимым требованиям. Перечень ниже является "
            "редактируемой заготовкой, а не утверждением об обязательном составе."
        )
        signature_table = document.add_table(rows=0, cols=2)
        signature_table.style = "Table Grid"
        for role in template["signature_roles"]:
            cells = signature_table.add_row().cells
            cells[0].text = role
            cells[1].text = "Ф.И.О., должность, организация, подпись, дата — заполнить и проверить"

    document.add_heading("Источники и основания", level=1)
    if validated_sources:
        for index, source in enumerate(validated_sources, 1):
            paragraph = document.add_paragraph(style="List Number")
            paragraph.add_run(
                f"{source['name']} (ID {source['document_id']}), "
                f"{source['locator']}. "
            ).bold = True
            paragraph.add_run(f"Фрагмент: {source['evidence']}")
    else:
        document.add_paragraph("Источники не указаны — требуется добавить и проверить основания.")

    document.add_paragraph(
        "ВАЖНО: этот файл является рабочим черновиком, а не утверждённой "
        "исполнительной документацией. До применения необходимо проверить "
        "сведения по первичным документам, проекту, договору и действующим "
        "требованиям, применимым к конкретному объекту."
    )

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run("ПТО-АССИСТЕНТ • ЧЕРНОВИК • Не является подтверждением выполнения работ")

    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{destination.stem}.", suffix=".tmp.docx",
            dir=str(destination.parent), delete=False
        ) as temp_file:
            temp_path = Path(temp_file.name)
        document.save(str(temp_path))
        os.replace(str(temp_path), str(destination))
    except Exception:
        if temp_path and temp_path.exists():
            temp_path.unlink()
        raise
    return destination
