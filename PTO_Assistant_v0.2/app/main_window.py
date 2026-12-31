from pathlib import Path
from datetime import date
import tempfile
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QListWidgetItem, QStackedWidget, QLineEdit, QTextEdit,
    QFormLayout, QMessageBox, QFileDialog, QTableWidget, QTableWidgetItem,
    QSplitter, QComboBox, QGroupBox, QInputDialog, QDialog, QDialogButtonBox,
    QGridLayout, QSizePolicy, QScrollArea
)
from . import database as db
from . import document_storage
from . import backup
from . import document_processing
from . import project_analysis
from . import quantity_register
from . import correspondence_register
from . import ks2_parser
from . import ks2_duplicate_detector
from . import contract_parser
from . import drawing_references
from . import drawing_index
from . import drawing_viewer
from . import document_generation
from . import id_document_templates
from . import normative_registry

SAMPLES = [
    ("Договор и дополнительные соглашения", "Загрузи договор, приложения, сметы и дополнительные соглашения. Проверь состав и редакции."),
    ("Проектная документация", "Загрузи PDF проекта: планы, схемы, разрезы, узлы и спецификации. В этой версии хранение доступно; автоматический анализ чертежей ещё не реализован."),
    ("КС-2 и ведомости объёмов", "Добавляй КС-2 за каждый месяц отдельным файлом. В разделе «Реестр объёмов» можно связать договорные позиции с месячными отчётами, учитывать подтверждённые объёмы накопительно и выявлять повторный ввод. Значения пока проверяет и вносит инженер вручную."),
    ("Паспорта и сертификаты", "Документы качества материалов и оборудования. В этой версии они сохраняются в карточке объекта без автоматического распознавания."),
    ("АОСР, схемы и журналы", "Для отдельных типов ИД уже доступны проверяемые черновики DOCX. Состав и применимость нормативных оснований необходимо подтвердить по проекту, договору и фактическим работам.")
]

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        db.init_db()
        self.setWindowTitle("ПТО-АССИСТЕНТ — рабочее место инженера ПТО")
        self.resize(1180, 760)
        self.current_project_id = None
        self._build_ui()
        self.refresh_projects()

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(235)
        sl = QVBoxLayout(side)
        assets_dir = Path(__file__).resolve().parent / "assets"
        icon_path = assets_dir / "app_icon.png"
        # Use the exact same artwork in the sidebar and as the application icon.
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
            logo = QLabel()
            pixmap = QPixmap(str(icon_path))
            logo.setPixmap(pixmap.scaled(205, 205, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            logo.setAlignment(Qt.AlignCenter)
            logo.setContentsMargins(6, 8, 6, 4)
            logo.setMinimumHeight(205)
            sl.addWidget(logo)
        sub = QLabel("Рабочее место инженера")
        sub.setObjectName("muted")
        sl.addWidget(sub)
        sl.addSpacing(20)
        self.nav_projects = QPushButton("  Объекты")
        self.nav_projects.clicked.connect(lambda: self.pages.setCurrentIndex(0))
        sl.addWidget(self.nav_projects)
        self.nav_docs = QPushButton("  Документы объекта")
        self.nav_docs.clicked.connect(self.open_documents)
        sl.addWidget(self.nav_docs)
        self.nav_samples = QPushButton("  Справочник")
        self.nav_samples.setToolTip("Справочник документов")
        self.nav_samples.clicked.connect(lambda: self.pages.setCurrentIndex(2))
        sl.addWidget(self.nav_samples)
        sl.addStretch()
        sl.addWidget(QLabel("Локальный режим • данные на этом ПК"))
        outer.addWidget(side)

        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)
        self.pages.addWidget(self._projects_page())
        self.pages.addWidget(self._documents_page())
        self.pages.addWidget(self._samples_page())

        self.setStyleSheet("""
        QMainWindow { background: #F8F2E2; }
        QWidget { font-family: Segoe UI; font-size: 10pt; color: #29363D; }
        #sidebar { background: #29363D; color: #F8F2E2; }
        #sidebar QLabel { color: #F8F2E2; padding: 4px 12px; }
        #muted { color: #D7D1C2; }
        #sidebar QPushButton { text-align: left; color: #F8F2E2; background: transparent; border: 0; padding: 12px; }
        #sidebar QPushButton:hover { background: #3A4B4D; }
        QPushButton { background: #078D6D; color: #FFFCF3; border: 0; border-radius: 5px; padding: 8px 7px; min-height: 38px; font-size: 8.5pt; }
        QPushButton:hover { background: #06765C; }
        QPushButton:disabled { background: #B8B4A7; color: #F8F2E2; }
        QLineEdit, QTextEdit, QComboBox { background: #FFFCF3; color: #29363D; border: 1px solid #D8D0BC; border-radius: 4px; padding: 6px; }
        QTableWidget, QListWidget { background: #FFFCF3; color: #29363D; border: 1px solid #DED7C7; border-radius: 5px; }
        QHeaderView::section { background: #EDE5D2; color: #29363D; border: 0; padding: 6px; }
        QGroupBox { font-weight: 600; border: 1px solid #DED7C7; border-radius: 6px; margin-top: 10px; padding: 10px; }
        QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
        """)

    def _layout_action_buttons(self):
        if not hasattr(self, "action_grid"):
            return
        columns = 2 if self.width() < 1100 else 3
        while self.action_grid.count():
            self.action_grid.takeAt(0)
        for index, button in enumerate(self.action_buttons):
            self.action_grid.addWidget(button, index // columns, index % columns)
        for column in range(3):
            self.action_grid.setColumnStretch(column, 1 if column < columns else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_action_buttons()

    def page_header(self, title, description):
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(24, 20, 24, 12)
        t = QLabel(title); t.setStyleSheet("font-size:20pt;font-weight:700;")
        d = QLabel(description); d.setStyleSheet("color:#68736E;")
        l.addWidget(t); l.addWidget(d)
        return w

    def _projects_page(self):
        page = QWidget(); layout = QVBoxLayout(page); layout.setContentsMargins(0,0,0,0)
        layout.addWidget(self.page_header("Строительные объекты", "Создавай объекты и храни исходную документацию в едином рабочем пространстве."))
        body = QWidget(); bl = QVBoxLayout(body); bl.setContentsMargins(24,8,24,24)
        bar = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText("Поиск по названию объекта, заказчику или адресу…")
        self.search.textChanged.connect(self.refresh_projects)
        add = QPushButton("+ Создать объект"); add.clicked.connect(self.create_project)
        bar.addWidget(self.search,1); bar.addWidget(add)
        bl.addLayout(bar)
        self.project_table = QTableWidget(0,5)
        self.project_table.setHorizontalHeaderLabels(["Объект","Заказчик","Подрядчик","Раздел","Статус"])
        self.project_table.horizontalHeader().setStretchLastSection(True)
        self.project_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.project_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.project_table.doubleClicked.connect(self.open_documents)
        bl.addWidget(self.project_table,1)
        buttons = QHBoxLayout()
        open_btn = QPushButton("Открыть объект"); open_btn.clicked.connect(self.open_documents)
        del_btn = QPushButton("Удалить объект"); del_btn.setStyleSheet("background:#5D4A45;"); del_btn.clicked.connect(self.remove_project)
        buttons.addWidget(open_btn); buttons.addWidget(del_btn); buttons.addStretch()
        bl.addLayout(buttons)
        layout.addWidget(body,1)
        return page

    def _documents_page(self):
        page = QWidget(); layout = QVBoxLayout(page); layout.setContentsMargins(0,0,0,0)
        self.doc_header = self.page_header("Документы объекта", "Выбери объект в разделе «Объекты», чтобы работать с его файлами.")
        layout.addWidget(self.doc_header)
        body = QWidget(); bl = QVBoxLayout(body); bl.setContentsMargins(24,8,24,24)
        top = QVBoxLayout()
        self.project_label = QLabel("Объект не выбран")
        self.project_label.setStyleSheet("font-weight:700;font-size:13pt;")
        top.addWidget(self.project_label)

        action_buttons = [
            QPushButton("Извлечь текст"),
            QPushButton("Поиск по тексту"),
            QPushButton("Анализ реквизитов"),
            QPushButton("Анализ листов чертежа"),
            QPushButton("Просмотр и выделение области"),
            QPushButton("Сводка по объекту"),
            QPushButton("История версий"),
            QPushButton("Загрузить новую редакцию"),
            QPushButton("Создать резервную копию"),
            QPushButton("Восстановить из копии"),
            QPushButton("Реестр объёмов"),
            QPushButton("Письма и согласования"),
            QPushButton("Создать черновик ИД"),
            QPushButton("+ Добавить документы"),
        ]
        callbacks = [
            self.index_selected_document,
            self.search_project_content,
            self.analyze_selected_document,
            self.analyze_selected_drawing_pdf,
            self.open_selected_drawing_viewer,
            self.show_project_profile,
            self.show_document_history,
            self.upload_document_revision,
            self.create_backup,
            self.restore_backup,
            self.open_quantity_register,
            self.open_correspondence_register,
            self.generate_document_draft,
            self.add_documents,
        ]
        self.action_grid = QGridLayout()
        action_grid = self.action_grid
        self.action_buttons = action_buttons
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        for button, callback in zip(action_buttons, callbacks):
            button.clicked.connect(callback)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.setMinimumHeight(42)
            button.setMinimumWidth(0)
            button.setToolTip(button.text())
        self._layout_action_buttons()
        top.addLayout(action_grid)
        bl.addLayout(top)
        self.doc_table = QTableWidget(0,6)
        self.doc_table.setHorizontalHeaderLabels(["Файл","Версия","Категория","Добавлен","Размер","Путь хранения"])
        self.doc_table.horizontalHeader().setStretchLastSection(True)
        self.doc_table.setEditTriggers(QTableWidget.NoEditTriggers)
        bl.addWidget(self.doc_table,1)
        note_group = QGroupBox("Рабочая заметка")
        nl = QVBoxLayout(note_group)
        self.note_edit = QTextEdit(); self.note_edit.setPlaceholderText("Например: запросить актуальную спецификацию у проектировщика…")
        save_note = QPushButton("Сохранить заметку"); save_note.clicked.connect(self.save_note)
        notes_button = QPushButton("Открыть заметки объекта")
        notes_button.clicked.connect(self.open_notes_manager)
        nl.addWidget(self.note_edit); nl.addWidget(save_note); nl.addWidget(notes_button)
        bl.addWidget(note_group)
        layout.addWidget(body,1)
        return page

    def _samples_page(self):
        page = QWidget(); layout = QVBoxLayout(page); layout.setContentsMargins(0,0,0,0)
        layout.addWidget(self.page_header("Справочник образцов и подсказок", "Подсказки по составу исходной и исполнительной документации."))
        body = QWidget(); bl = QVBoxLayout(body); bl.setContentsMargins(24,8,24,24)
        for title, description in SAMPLES:
            group = QGroupBox(title)
            gl = QVBoxLayout(group)
            gl.addWidget(QLabel(description))
            bl.addWidget(group)
        registry_group = QGroupBox("Реестр нормативных документов")
        registry_layout = QVBoxLayout(registry_group)
        registry_layout.addWidget(QLabel(
            "Просмотр подтверждённых реквизитов, редакций, дат действия и официальных источников. "
            "Реестр показывает только временной статус и не определяет применимость нормы к конкретным работам."
        ))
        registry_button = QPushButton("Открыть реестр нормативных документов")
        registry_button.clicked.connect(self.show_normative_registry)
        registry_layout.addWidget(registry_button)
        bl.addWidget(registry_group)
        bl.addStretch()
        layout.addWidget(body,1)
        return page

    def show_normative_registry(self):
        documents = normative_registry.list_documents()
        dlg = QDialog(self)
        dlg.setWindowTitle("Реестр нормативных документов")
        dlg.resize(980, 620)
        layout = QVBoxLayout(dlg)
        warning = QLabel(
            "Важно: статус «действует» означает только проверку временных метаданных. "
            "Применимость, обязательность и соответствие конкретным работам автоматически не подтверждаются."
        )
        warning.setWordWrap(True)
        warning.setStyleSheet("background:#F1E7CB;color:#554C3D;padding:10px;border-radius:4px;")
        layout.addWidget(warning)
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(["Обозначение", "Редакция с", "Действует с", "Действует по", "Метаданные проверены"])
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionMode(QTableWidget.SingleSelection)
        table.horizontalHeader().setStretchLastSection(True)
        details = QTextEdit()
        details.setReadOnly(True)
        details.setMinimumHeight(190)
        layout.addWidget(table, 3)
        layout.addWidget(QLabel("Сведения о выбранном документе"))
        layout.addWidget(details, 2)

        def show_details(row, _column=0):
            if row < 0 or row >= len(documents):
                details.clear()
                return
            record = documents[row]
            status = normative_registry.validity_status(record, date.today())
            status_labels = {
                "active": "ВРЕМЕННОЙ СТАТУС: ДЕЙСТВУЕТ ПО ПРОВЕРЕННЫМ МЕТАДАННЫМ",
                "not_yet_effective": "ЕЩЁ НЕ ВСТУПИЛ В СИЛУ",
                "expired": "СРОК ДЕЙСТВИЯ ИСТЁК",
                "not_verified_for_date": "СТАТУС НЕ ПОДТВЕРЖДЁН НА ТЕКУЩУЮ ДАТУ — ОБНОВИТЕ РЕЕСТР",
            }
            amendments = record.get("amendments", [])
            amendment_lines = [
                f"• {item.get('designation', 'Изменение')} — действует с {item.get('effective_from', 'дата не указана')}: {item.get('scope', '')}"
                for item in amendments
            ]
            lines = [
                record.get("title", ""),
                "",
                status_labels.get(status, status),
                f"Вид документа: {record.get('document_type', 'не указан')}",
                f"Издатель: {record.get('issuer', 'не указан')}",
                f"Принят: {record.get('adopted_on', 'не указана')}",
                f"Дата регистрации: {record.get('registered_on', 'не указана')}",
                f"Вступил в силу: {record.get('effective_from', 'не указана')}",
                f"Действует по: {record.get('effective_until') or 'конечная дата в реестре не установлена'}",
                f"Текущая редакция с: {record.get('edition_effective_from', 'не установлена')}",
                f"Метаданные проверены: {record.get('metadata_verified_on', 'не указана')}",
                "",
                "Область документа (кратко):",
                record.get("scope_summary", "Не указана"),
                "",
                "Правило применимости:",
                "Требуется отдельная проверка по виду работ, проекту и договору. Реестр не делает автоматического вывода о применимости.",
                "",
                "Изменения:",
                *(amendment_lines or ["В реестре отдельные изменения не указаны."]),
                "",
                "Официальный источник:",
                record.get("official_text_url") or record.get("official_url") or "Не указан",
            ]
            details.setPlainText("\n".join(lines))

        for row, record in enumerate(documents):
            table.insertRow(row)
            values = [
                record.get("designation", ""),
                record.get("edition_effective_from") or "—",
                record.get("effective_from") or "—",
                record.get("effective_until") or "не установлена",
                record.get("metadata_verified_on") or "—",
            ]
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(str(value)))
        table.resizeColumnsToContents()
        table.itemSelectionChanged.connect(
            lambda: show_details(table.currentRow(), 0)
        )
        if documents:
            table.selectRow(0)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dlg.reject)
        buttons.accepted.connect(dlg.accept)
        layout.addWidget(buttons)
        dlg.exec()

    def refresh_projects(self):
        if not hasattr(self, "project_table"): return
        query = self.search.text().lower() if hasattr(self, "search") else ""
        rows = [r for r in db.list_projects() if query in " ".join(str(r[k] or "") for k in ("name","customer","contractor","address","section")).lower()]
        self.project_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r["name"], r["customer"], r["contractor"], r["section"], r["status"]]
            for j, v in enumerate(vals):
                self.project_table.setItem(i,j,QTableWidgetItem(str(v or "")))
            self.project_table.item(i,0).setData(Qt.UserRole, r["id"])
        self.project_table.resizeColumnsToContents()

    def selected_project_id(self):
        row = self.project_table.currentRow()
        if row < 0: return None
        item = self.project_table.item(row,0)
        return item.data(Qt.UserRole) if item else None

    def create_project(self):
        from PySide6.QtWidgets import QDialog, QDialogButtonBox
        dlg = QDialog(self); dlg.setWindowTitle("Новый строительный объект"); dlg.resize(460,300)
        form = QFormLayout(dlg)
        fields = {}
        for key, label in [("name","Название объекта *"),("customer","Заказчик"),("contractor","Подрядчик"),("address","Адрес"),("section","Раздел / направление")]:
            field = QLineEdit(); fields[key] = field; form.addRow(label,field)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept); buttons.rejected.connect(dlg.reject); form.addRow(buttons)
        if dlg.exec():
            name = fields["name"].text().strip()
            if not name:
                QMessageBox.warning(self,"Проверка","Название объекта обязательно."); return
            db.add_project(name, fields["customer"].text(), fields["contractor"].text(), fields["address"].text(), fields["section"].text())
            self.refresh_projects()

    def open_documents(self):
        pid = self.selected_project_id()
        if pid is None and self.current_project_id is not None:
            pid = self.current_project_id
        if pid is None:
            QMessageBox.information(self,"Выбор объекта","Сначала выбери объект в таблице."); return
        self.current_project_id = pid
        row = next((r for r in db.list_projects() if r["id"] == pid), None)
        self.project_label.setText(row["name"] if row else "Объект")
        self.refresh_documents()
        self.pages.setCurrentIndex(1)

    def refresh_documents(self):
        rows = db.list_documents(self.current_project_id)
        self.doc_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            size = r["file_size"]
            size_text = self._format_size(size) if size is not None else "—"
            vals = [r["original_name"], str(r["version_number"]) + "/" + str(r["version_count"]), r["category"], r["added_at"], size_text, r["stored_path"]]
            for j, value in enumerate(vals):
                self.doc_table.setItem(i,j,QTableWidgetItem(str(value)))
            self.doc_table.item(i,0).setData(Qt.UserRole, r["id"])
        self.doc_table.resizeColumnsToContents()

    def show_document_history(self):
        row = self.doc_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "История версий", "Сначала выбери документ в таблице.")
            return
        item = self.doc_table.item(row, 0)
        document_id = item.data(Qt.UserRole) if item else None
        versions = db.list_document_versions(document_id) if document_id else []
        if not versions:
            QMessageBox.information(self, "История версий", "История для этого документа не найдена.")
            return
        lines = []
        for number, version in enumerate(versions, 1):
            lines.append("Версия " + str(number) + " • " + version["added_at"] + chr(10) + version["stored_path"])
        QMessageBox.information(self, "История версий документа", (chr(10) + chr(10)).join(lines))


    def open_correspondence_register(self):
        """Базовый реестр писем, ответов и согласований текущего объекта."""
        if not self.current_project_id:
            QMessageBox.information(self, "Письма и согласования", "Сначала открой строительный объект.")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("Письма и согласования по объекту")
        dlg.resize(1120, 650)
        layout = QVBoxLayout(dlg)
        notice = QLabel(
            "Реестр хранит запросы, ответы и подтверждённые решения отдельно. "
            "Отправленное письмо само по себе не меняет договорный срок, договорные объёмы или проектную документацию."
        )
        notice.setWordWrap(True)
        notice.setStyleSheet("background:#F1E7CB;padding:9px;border-radius:4px;")
        layout.addWidget(notice)

        table = QTableWidget(0, 8)
        table.setHorizontalHeaderLabels([
            "№", "Вид", "Тема", "Договор", "Позиция", "Запрошено", "Согласовано", "Статус"
        ])
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.SingleSelection)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table, 1)

        buttons = QHBoxLayout()
        add_extension = QPushButton("+ Продление срока")
        add_material = QPushButton("+ Замена материала")
        add_other = QPushButton("+ Другое письмо")
        add_entry = QPushButton("Добавить письмо / ответ")
        view_history = QPushButton("История записи")
        change_status = QPushButton("Изменить статус")
        close_btn = QPushButton("Закрыть")
        for button in (add_extension, add_material, add_other, add_entry, view_history, change_status, close_btn):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        kind_labels = {
            "extension": "Продление срока",
            "material_substitution": "Замена материала",
            "other": "Другое",
        }
        status_labels = {
            "draft": "Черновик", "sent": "Отправлено",
            "awaiting_response": "Ожидает ответа", "approved": "Согласовано",
            "approved_with_conditions": "Согласовано с условиями",
            "rejected": "Отклонено", "withdrawn": "Отозвано",
        }

        def selected_id():
            row = table.currentRow()
            if row < 0:
                return None
            cell = table.item(row, 0)
            return cell.data(Qt.UserRole) if cell else None

        def refresh(select_id=None):
            records = correspondence_register.list_correspondence(self.current_project_id)
            table.setRowCount(0)
            for record in records:
                row = table.rowCount()
                table.insertRow(row)
                values = [
                    str(record["id"]), kind_labels.get(record["kind"], record["kind"]),
                    record["title"], record["contract_number"] or "",
                    (str(record["item_code"]) + " — " + str(record["item_description"]))
                    if record["item_code"] else "",
                    record["requested_deadline"] or "",
                    record["approved_deadline"] or "",
                    status_labels.get(record["status"], record["status"]),
                ]
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setData(Qt.UserRole, record["id"])
                    table.setItem(row, column, item)
                if select_id == record["id"]:
                    table.selectRow(row)
            if table.rowCount() and table.currentRow() < 0:
                table.selectRow(0)

        def create_record(kind):
            contracts = quantity_register.list_contracts(self.current_project_id)
            contract_id = None
            item_id = None
            if contracts:
                labels = ["Без привязки к договору"] + [
                    f'{c["contract_number"]} — {c["title"]}' for c in contracts
                ]
                choice, ok = QInputDialog.getItem(dlg, "Привязка к договору", "Договор:", labels, 0, False)
                if not ok:
                    return
                if choice != labels[0]:
                    contract = contracts[labels.index(choice) - 1]
                    contract_id = contract["id"]
                    items = quantity_register.get_contract_register(contract_id)["items"]
                    if items:
                        item_labels = ["Без привязки к позиции"] + [
                            f'{i["item_code"]} — {i["description"]}' for i in items
                        ]
                        item_choice, ok = QInputDialog.getItem(
                            dlg, "Привязка к позиции", "Позиция договора:", item_labels, 0, False
                        )
                        if not ok:
                            return
                        if item_choice != item_labels[0]:
                            item_id = items[item_labels.index(item_choice) - 1]["item_id"]
            title, ok = QInputDialog.getText(dlg, "Новое согласование", "Тема / предмет письма:")
            if not ok or not title.strip():
                return
            deadline = ""
            original = proposed = reason = ""
            if kind == "extension":
                deadline, ok = QInputDialog.getText(
                    dlg, "Запрос продления", "Запрашиваемая дата (ГГГГ-ММ-ДД):"
                )
                if not ok:
                    return
            elif kind == "material_substitution":
                original, ok = QInputDialog.getText(dlg, "Материал по РД", "Материал по проектной документации:")
                if not ok:
                    return
                proposed, ok = QInputDialog.getText(dlg, "Предлагаемый материал", "Предлагаемый материал:")
                if not ok:
                    return
            reason, ok = QInputDialog.getMultiLineText(dlg, "Обоснование", "Причина / обоснование:")
            if not ok:
                return
            try:
                record_id = correspondence_register.create_correspondence(
                    self.current_project_id, kind, title, contract_id, item_id,
                    deadline, original, proposed, reason
                )
                refresh(record_id)
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось создать запись", str(exc))

        def add_correspondence_entry():
            record_id = selected_id()
            if record_id is None:
                QMessageBox.information(dlg, "Переписка", "Сначала выбери запись.")
                return
            direction, ok = QInputDialog.getItem(
                dlg, "Тип документа", "Направление:",
                ["Исходящее письмо", "Входящий ответ", "Внутренняя запись"], 0, False
            )
            if not ok:
                return
            direction_value = {
                "Исходящее письмо": "outgoing", "Входящий ответ": "incoming",
                "Внутренняя запись": "internal",
            }[direction]
            documents = db.list_documents(self.current_project_id)
            doc_labels = ["Без файла"] + [f'{d["original_name"]} (ID {d["id"]})' for d in documents]
            doc_choice, ok = QInputDialog.getItem(
                dlg, "Файл письма", "Документ в карточке объекта:", doc_labels, 0, False
            )
            if not ok:
                return
            document_id = None
            if doc_choice != doc_labels[0]:
                document_id = documents[doc_labels.index(doc_choice) - 1]["id"]
            number, ok = QInputDialog.getText(dlg, "Реквизиты письма", "Номер письма:")
            if not ok:
                return
            doc_date, ok = QInputDialog.getText(dlg, "Реквизиты письма", "Дата письма (ГГГГ-ММ-ДД):")
            if not ok:
                return
            sender, ok = QInputDialog.getText(dlg, "Отправитель", "Отправитель:")
            if not ok:
                return
            recipient, ok = QInputDialog.getText(dlg, "Получатель", "Получатель:")
            if not ok:
                return
            summary, ok = QInputDialog.getMultiLineText(dlg, "Содержание письма", "Краткое содержание / решение:")
            if not ok:
                return
            try:
                correspondence_register.add_entry(
                    record_id, direction_value, summary, document_id,
                    number, doc_date, sender, recipient
                )
                refresh(record_id)
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось добавить письмо", str(exc))

        def show_history():
            record_id = selected_id()
            if record_id is None:
                QMessageBox.information(dlg, "История переписки", "Сначала выбери запись.")
                return
            try:
                details = correspondence_register.get_correspondence(record_id)
                record = details["record"]
                lines = [
                    f"Тема: {record['title']}",
                    f"Статус: {status_labels.get(record['status'], record['status'])}",
                    f"Вид согласования: {kind_labels.get(record['kind'], record['kind'])}",
                    f"Договор: {record['contract_number'] or 'не привязан'}",
                    f"Позиция: {(str(record['item_code']) + ' — ' + str(record['item_description'])) if record['item_code'] else 'не привязана'}",
                    f"Причина / обоснование: {record['reason'] or 'не указано'}",
                    f"Запрашиваемый срок: {record['requested_deadline'] or 'не указан'}",
                    f"Согласованный срок: {record['approved_deadline'] or 'не подтверждён'}",
                    f"Материал по РД: {record['original_material'] or 'не указан'}",
                    f"Предлагаемый материал: {record['proposed_material'] or 'не указан'}",
                    f"Фактически согласованный материал: {record['approved_material'] or 'не подтверждён'}",
                    "",
                    "ПЕРЕПИСКА И ДОКУМЕНТЫ",
                ]
                if not details["entries"]:
                    lines.append("Письма и ответы пока не добавлены.")
                for entry in details["entries"]:
                    direction = {
                        "outgoing": "Исходящее письмо",
                        "incoming": "Входящий ответ",
                        "internal": "Внутренняя запись",
                    }.get(entry["direction"], entry["direction"])
                    lines.extend([
                        "",
                        f"{direction}: {entry['document_number'] or 'без номера'}",
                        f"Дата: {entry['document_date'] or 'не указана'}",
                        f"Отправитель: {entry['sender'] or 'не указан'}",
                        f"Получатель: {entry['recipient'] or 'не указан'}",
                        f"Содержание: {entry['summary']}",
                        f"Файл документа ID: {entry['document_id'] or 'не прикреплён'}",
                    ])
                lines.extend(["", "ИСТОРИЯ ИЗМЕНЕНИЯ СТАТУСОВ"])
                if not details["history"]:
                    lines.append("Изменений статуса пока нет.")
                for event in details["history"]:
                    lines.extend([
                        "",
                        f"{status_labels.get(event['old_status'], event['old_status'])} → "
                        f"{status_labels.get(event['new_status'], event['new_status'])}",
                        f"Дата изменения: {event['created_at']}",
                        f"Основание / комментарий: {event['note'] or 'не указано'}",
                    ])
                history_dialog = QDialog(dlg)
                history_dialog.setWindowTitle("История переписки и согласования")
                history_dialog.resize(760, 560)
                history_layout = QVBoxLayout(history_dialog)
                history_text = QTextEdit()
                history_text.setReadOnly(True)
                history_text.setPlainText("\n".join(lines))
                history_layout.addWidget(history_text)
                history_buttons = QDialogButtonBox(QDialogButtonBox.Close)
                history_buttons.rejected.connect(history_dialog.reject)
                history_buttons.accepted.connect(history_dialog.accept)
                history_layout.addWidget(history_buttons)
                history_dialog.exec()
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось открыть историю", str(exc))

        def update_status():
            record_id = selected_id()
            if record_id is None:
                QMessageBox.information(dlg, "Статус", "Сначала выбери запись.")
                return
            records = correspondence_register.list_correspondence(self.current_project_id)
            record = next((x for x in records if x["id"] == record_id), None)
            if record is None:
                QMessageBox.warning(dlg, "Статус", "Запись не найдена в текущем объекте.")
                return
            status_values = {
                "Черновик": "draft", "Отправлено": "sent",
                "Ожидает ответа": "awaiting_response", "Согласовано": "approved",
                "Согласовано с условиями": "approved_with_conditions",
                "Отклонено": "rejected", "Отозвано": "withdrawn",
            }
            allowed = correspondence_register.STATUS_TRANSITIONS.get(record["status"], set())
            options = [label for label, value in status_values.items() if value in allowed]
            if not options:
                QMessageBox.information(
                    dlg, "Статус согласования",
                    "Для этой записи больше нет допустимых переходов. "
                    "Завершённое решение нельзя переоткрыть; для нового решения создай отдельную запись."
                )
                return
            label, ok = QInputDialog.getItem(
                dlg, "Статус согласования", "Допустимый следующий статус:", options, 0, False
            )
            if not ok:
                return
            status_value = status_values[label]
            deadline = None
            approved_material = None
            if record and record["kind"] == "extension" and status_value in ("approved", "approved_with_conditions"):
                deadline, ok = QInputDialog.getText(
                    dlg, "Подтверждённый срок", "Согласованная дата (ГГГГ-ММ-ДД):"
                )
                if not ok:
                    return
            if record and record["kind"] == "material_substitution" and status_value in ("approved", "approved_with_conditions"):
                approved_material, ok = QInputDialog.getText(
                    dlg, "Согласованный материал", "Материал, фактически согласованный к применению:"
                )
                if not ok:
                    return
            basis_prompt = (
                "Основание решения: укажи номер и дату входящего ответа / документа "
                "либо опиши внутреннее подтверждение. Для окончательного согласования "
                "пустое основание не допускается."
                if status_value in ("approved", "approved_with_conditions")
                else "Комментарий / основание изменения статуса:"
            )
            note, ok = QInputDialog.getMultiLineText(dlg, "Основание решения", basis_prompt)
            if not ok:
                return
            if status_value in ("approved", "approved_with_conditions") and not note.strip():
                QMessageBox.warning(
                    dlg, "Не указано основание",
                    "Для согласования необходимо указать документальное или внутреннее основание."
                )
                return
            try:
                correspondence_register.set_status(
                    record_id, status_value, note, deadline, approved_material
                )
                refresh(record_id)
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось изменить статус", str(exc))

        add_extension.clicked.connect(lambda: create_record("extension"))
        add_material.clicked.connect(lambda: create_record("material_substitution"))
        add_other.clicked.connect(lambda: create_record("other"))
        add_entry.clicked.connect(add_correspondence_entry)
        view_history.clicked.connect(show_history)
        change_status.clicked.connect(update_status)
        close_btn.clicked.connect(dlg.accept)
        refresh()
        dlg.exec()

    def open_quantity_register(self):
        """Рабочее окно договорных и месячных объёмов текущего объекта."""
        if not self.current_project_id:
            QMessageBox.information(self, "Реестр объёмов", "Сначала открой строительный объект.")
            return

        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHeaderView

        documents = db.list_documents(self.current_project_id)
        if not documents:
            QMessageBox.information(
                self, "Реестр объёмов",
                "Сначала добавь в карточку объекта договор/смету и месячные КС-2."
            )
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("Реестр договорных и месячных объёмов")
        dlg.resize(1050, 650)
        layout = QVBoxLayout(dlg)

        intro = QLabel(
            "В накопительный итог включаются только подтверждённые отчёты. "
            "Все строки должны иметь источник и место в документе."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        contract_bar = QHBoxLayout()
        contract_bar.addWidget(QLabel("Договор:"))
        contract_combo = QComboBox()
        contract_bar.addWidget(contract_combo, 1)
        add_contract_btn = QPushButton("+ Договор")
        add_item_btn = QPushButton("+ Позиция договора")
        import_contract_btn = QPushButton("Импорт позиций договора")
        edit_contract_btn = QPushButton("Изменить договор")
        edit_item_btn = QPushButton("Изменить позицию")
        for button in (add_contract_btn, add_item_btn, import_contract_btn, edit_contract_btn, edit_item_btn):
            button.setMinimumHeight(40)
        contract_bar.addWidget(add_contract_btn)
        contract_bar.addWidget(add_item_btn)
        contract_bar.addWidget(import_contract_btn)
        contract_bar.addWidget(edit_contract_btn)
        contract_bar.addWidget(edit_item_btn)
        layout.addLayout(contract_bar)

        report_bar = QHBoxLayout()
        report_bar.addWidget(QLabel("Месячный отчёт:"))
        report_combo = QComboBox()
        report_bar.addWidget(report_combo, 1)
        layout.addLayout(report_bar)

        add_report_btn = QPushButton("+ КС-2 / отчёт")
        add_line_btn = QPushButton("+ Строка объёма")
        import_ks2_btn = QPushButton("Импорт строк КС-2")
        drawing_reference_btn = QPushButton("Привязка к чертежу")
        approve_btn = QPushButton("Подтвердить")
        reject_btn = QPushButton("Отклонить")
        view_lines_btn = QPushButton("Просмотр строк отчёта")
        report_actions = QGridLayout()
        report_actions.setHorizontalSpacing(8)
        report_actions.setVerticalSpacing(8)
        report_action_buttons = (
            add_report_btn, add_line_btn, import_ks2_btn,
            drawing_reference_btn, view_lines_btn, approve_btn, reject_btn,
        )
        for index, button in enumerate(report_action_buttons):
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.setMinimumHeight(42)
            button.setToolTip(button.text())
            report_actions.addWidget(button, index // 3, index % 3)
        for column in range(3):
            report_actions.setColumnStretch(column, 1)
        layout.addLayout(report_actions)

        table = QTableWidget(0, 8)
        table.setHorizontalHeaderLabels([
            "Шифр", "Наименование", "Ед.", "По договору",
            "Подтверждено", "Черновики", "Остаток", "Статус"
        ])
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(table, 1)

        source_options = [
            (f"{row['original_name']} (ID {row['id']})", row["id"])
            for row in documents
        ]

        def choose_source(title):
            labels = [x[0] for x in source_options]
            selected, ok = QInputDialog.getItem(dlg, title, "Исходный документ:", labels, 0, False)
            if not ok:
                return None
            return source_options[labels.index(selected)][1]

        def selected_contract_id():
            return contract_combo.currentData()

        def selected_report_id():
            return report_combo.currentData()

        def refresh():
            contracts = quantity_register.list_contracts(self.current_project_id)
            current = selected_contract_id()
            contract_combo.blockSignals(True)
            contract_combo.clear()
            for contract in contracts:
                contract_combo.addItem(
                    f"{contract['contract_number']} — {contract['title']} ({contract['item_count']} поз.)",
                    contract["id"],
                )
            if current is not None:
                index = contract_combo.findData(current)
                if index >= 0:
                    contract_combo.setCurrentIndex(index)
            contract_combo.blockSignals(False)

            contract_id = selected_contract_id()
            current_report = selected_report_id()
            report_combo.blockSignals(True)
            report_combo.clear()
            table.setRowCount(0)
            if contract_id is None:
                update_report_actions()
                return
            register = quantity_register.get_contract_register(contract_id)
            for report in register["reports"]:
                status = {"draft": "Черновик", "approved": "Подтверждён", "rejected": "Отклонён"}.get(report["status"], report["status"])
                report_combo.addItem(
                    f"{report['period']} • {report['report_number']} • {status} • КС-2 ID {report['source_document_id']}",
                    report["id"],
                )
            if current_report is not None:
                report_index = report_combo.findData(current_report)
                if report_index >= 0:
                    report_combo.setCurrentIndex(report_index)
            report_combo.blockSignals(False)
            for row_index, item in enumerate(register["items"]):
                table.insertRow(row_index)
                status = "ПРЕВЫШЕНИЕ ДОГОВОРА" if item["over_contract"] else "В норме"
                values = [
                    item["item_code"], item["description"], item["unit"],
                    item["contract_quantity"], item["approved_quantity"],
                    item["draft_quantity"], item["remaining_quantity"], status
                ]
                for column, value in enumerate(values):
                    cell = QTableWidgetItem(str(value))
                    if column == 7 and item["over_contract"]:
                        cell.setForeground(QColor('red'))
                    table.setItem(row_index, column, cell)
            table.resizeRowsToContents()
            update_report_actions()

        def update_report_actions():
            """Синхронизирует доступность действий со статусом выбранного отчёта."""
            report_id = selected_report_id()
            contract_id = selected_contract_id()
            status = None
            if report_id is not None and contract_id is not None:
                register = quantity_register.get_contract_register(contract_id)
                report = next(
                    (item for item in register["reports"] if item["id"] == report_id),
                    None,
                )
                status = report["status"] if report else None
            is_draft = status == "draft"
            add_line_btn.setEnabled(is_draft)
            import_ks2_btn.setEnabled(is_draft)
            approve_btn.setEnabled(is_draft)
            reject_btn.setEnabled(is_draft)
            drawing_reference_btn.setEnabled(report_id is not None)

        def add_contract():
            number, ok = QInputDialog.getText(dlg, "Новый договор", "Номер договора:")
            if not ok or not number.strip():
                return
            title, ok = QInputDialog.getText(dlg, "Новый договор", "Наименование договора:")
            if not ok or not title.strip():
                return
            source_id = choose_source("Источник договора / сметы")
            if source_id is None:
                return
            try:
                contract_id = quantity_register.create_contract(
                    self.current_project_id, number, title, source_id
                )
                refresh()
                index = contract_combo.findData(contract_id)
                if index >= 0:
                    contract_combo.setCurrentIndex(index)
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось создать договор", str(exc))


        def edit_contract():
            contract_id = selected_contract_id()
            if contract_id is None:
                QMessageBox.information(dlg, "Изменить договор", "Сначала выбери договор.")
                return
            current = quantity_register.get_contract_register(contract_id)["contract"]
            number, ok = QInputDialog.getText(
                dlg, "Изменить договор", "Номер договора:", text=current["contract_number"]
            )
            if not ok or not number.strip():
                return
            title, ok = QInputDialog.getText(
                dlg, "Изменить договор", "Наименование договора:", text=current["title"]
            )
            if not ok or not title.strip():
                return
            source_id = choose_source("Источник договора / сметы")
            if source_id is None:
                return
            try:
                quantity_register.update_contract(contract_id, number, title, source_id)
                refresh()
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось изменить договор", str(exc))

        def edit_item():
            contract_id = selected_contract_id()
            row_index = table.currentRow()
            register = (
                quantity_register.get_contract_register(contract_id)
                if contract_id is not None else None
            )
            if register is None or row_index < 0 or row_index >= len(register["items"]):
                QMessageBox.information(
                    dlg, "Изменить позицию", "Сначала выбери позицию в таблице."
                )
                return
            current = register["items"][row_index]
            prompts = [
                ("Шифр позиции", current["item_code"]),
                ("Наименование работ", current["description"]),
                ("Единица измерения", current["unit"]),
                ("Договорное количество", current["contract_quantity"]),
                ("Место в документе", current["source_locator"]),
                ("Фрагмент-основание", current["evidence"]),
            ]
            values = []
            for title, initial in prompts:
                value, ok = QInputDialog.getText(dlg, title, title + ":", text=initial)
                if not ok or not value.strip():
                    return
                values.append(value.strip())
            source_id = choose_source("Документ-основание позиции")
            if source_id is None:
                return
            try:
                quantity_register.update_contract_item(
                    current["item_id"], values[0], values[1], values[2], values[3],
                    source_id, values[4], values[5],
                )
                refresh()
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось изменить позицию", str(exc))

        def add_item():
            contract_id = selected_contract_id()
            if contract_id is None:
                QMessageBox.information(dlg, "Позиция договора", "Сначала создай или выбери договор.")
                return
            prompts = [
                ("Шифр позиции", "Например 1.1"),
                ("Наименование работ", "Наименование по договору/смете"),
                ("Единица измерения", "Например м3"),
                ("Договорное количество", "Положительное число, например 125.5"),
                ("Место в документе", "Например лист 4, таблица 2, строка 7"),
                ("Фрагмент-основание", "Краткая выдержка из договора/сметы"),
            ]
            values = []
            for title, label in prompts:
                value, ok = QInputDialog.getText(dlg, title, label)
                if not ok or not value.strip():
                    return
                values.append(value.strip())
            source_id = choose_source("Документ-основание позиции")
            if source_id is None:
                return
            try:
                quantity_register.add_contract_item(
                    contract_id, values[0], values[1], values[2], values[3],
                    source_id, values[4], values[5]
                )
                refresh()
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось добавить позицию", str(exc))

        def import_contract_items():
            contract_id = selected_contract_id()
            if contract_id is None:
                QMessageBox.information(dlg, "Импорт позиций договора", "Сначала создай или выбери договор.")
                return
            source_id = choose_source("Выбери договор, приложение или смету для разбора")
            if source_id is None:
                return
            source_row = next((row for row in documents if row["id"] == source_id), None)
            if source_row is None:
                QMessageBox.warning(dlg, "Импорт позиций договора", "Исходный документ не найден в карточке объекта.")
                return
            try:
                segments = document_processing.extract_stored_document(source_id)
                candidates = contract_parser.parse_contract_segments(segments, source_id)
            except Exception as exc:
                QMessageBox.warning(dlg, "Импорт позиций договора", f"Не удалось разобрать документ:\n{exc}")
                return
            if not candidates:
                QMessageBox.information(
                    dlg, "Импорт позиций договора",
                    "Не найдены строки с однозначно распознанными наименованием, единицей измерения и положительным количеством. "
                    "Проверь, что выбран договор/смета с текстовой таблицей. Ничего не добавлено."
                )
                return

            review = QDialog(dlg)
            review.setWindowTitle("Проверка договорных позиций")
            review.resize(1180, 560)
            review_layout = QVBoxLayout(review)
            review_layout.addWidget(QLabel(
                f"Найдено кандидатов: {len(candidates)}. Отметь позиции для добавления и проверь шифр, "
                "наименование, единицу и договорное количество. Автоматического принятия нет."
            ))
            review_table = QTableWidget(len(candidates), 6)
            review_table.setHorizontalHeaderLabels([
                "Добавить", "Место в документе", "Шифр позиции",
                "Наименование работ", "Ед.", "Количество по договору"
            ])
            review_table.setWordWrap(True)
            review_table.setSelectionBehavior(QTableWidget.SelectRows)
            review_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
            for row_index, candidate in enumerate(candidates):
                check = QTableWidgetItem()
                check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                check.setCheckState(Qt.Unchecked)
                check.setToolTip(candidate["evidence"])
                review_table.setItem(row_index, 0, check)
                values = [
                    candidate["source_locator"], candidate["item_code"],
                    candidate["description"], candidate["unit"], candidate["quantity"]
                ]
                for column, value in enumerate(values, start=1):
                    cell = QTableWidgetItem(str(value))
                    if column > 1:
                        cell.setFlags(cell.flags() | Qt.ItemIsEditable)
                    cell.setToolTip(candidate["evidence"])
                    review_table.setItem(row_index, column, cell)
            review_table.resizeRowsToContents()
            review_layout.addWidget(review_table, 1)
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            buttons.button(QDialogButtonBox.Ok).setText("Добавить отмеченные позиции")
            buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
            buttons.accepted.connect(review.accept)
            buttons.rejected.connect(review.reject)
            review_layout.addWidget(buttons)
            if review.exec() != QDialog.Accepted:
                return

            batch = []
            for row_index, candidate in enumerate(candidates):
                check = review_table.item(row_index, 0)
                if check is None or check.checkState() != Qt.Checked:
                    continue
                values = [
                    review_table.item(row_index, column).text().strip()
                    if review_table.item(row_index, column) else ""
                    for column in range(2, 6)
                ]
                code, description, unit, quantity = values
                if not code:
                    QMessageBox.warning(
                        dlg, "Импорт позиций договора",
                        f"{candidate['source_locator']}: не указан шифр позиции. "
                        "Введи его вручную. Ничего не добавлено."
                    )
                    return
                batch.append({
                    "item_code": code,
                    "description": description,
                    "unit": unit,
                    "contract_quantity": quantity,
                    "source_document_id": source_id,
                    "source_locator": candidate["source_locator"],
                    "evidence": candidate["evidence"],
                })

            if not batch:
                QMessageBox.information(
                    dlg, "Импорт позиций договора", "Не выбраны позиции. Ничего не добавлено."
                )
                return
            try:
                inserted = quantity_register.add_contract_items(contract_id, batch)
            except Exception as exc:
                QMessageBox.warning(
                    dlg, "Импорт позиций договора",
                    f"Пакет не добавлен. Все изменения отменены.\n\n{exc}"
                )
                return
            refresh()
            QMessageBox.information(
                dlg, "Результат импорта договора",
                f"Успешно добавлено договорных позиций: {len(inserted)}."
            )

        def add_report():
            contract_id = selected_contract_id()
            if contract_id is None:
                QMessageBox.information(dlg, "Месячный отчёт", "Сначала создай или выбери договор.")
                return
            period, ok = QInputDialog.getText(dlg, "Новый месячный отчёт", "Период в формате ГГГГ-ММ:")
            if not ok or not period.strip():
                return
            number, ok = QInputDialog.getText(dlg, "Новый месячный отчёт", "Номер КС-2 / отчёта:")
            if not ok or not number.strip():
                return
            source_id = choose_source("Исходный файл КС-2")
            if source_id is None:
                return
            source_row = next((row for row in documents if row["id"] == source_id), None)
            if source_row is None:
                QMessageBox.warning(
                    dlg, "Исходный файл КС-2",
                    "Выбранный документ больше не найден в карточке объекта."
                )
                return
            # A separately stored copy of an already registered KS-2 can bypass
            # document-ID-based source-row duplicate checks. Warn before creating
            # another monthly report from the same source or a logically identical copy.
            try:
                logical_duplicates = ks2_duplicate_detector.find_logical_duplicates(
                    self.current_project_id, source_row["stored_path"]
                )
            except Exception as exc:
                answer = QMessageBox.warning(
                    dlg, "Не удалось проверить повтор КС-2",
                    "Автоматическая проверка на повторное использование КС-2 не завершилась. "
                    "Это не означает, что документ уникален. Проверь вручную, не зарегистрирован "
                    "ли этот акт ранее, прежде чем создавать ещё один месячный отчёт.\n\n"
                    f"Причина проверки: {exc}\n\n"
                    "Продолжить после ручной проверки?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return
                logical_duplicates = []
            duplicate_ids = {
                row["id"] for row in logical_duplicates if row["id"] != source_id
            }
            candidate_source_ids = duplicate_ids | {source_id}
            existing_reports = quantity_register.get_contract_register(contract_id)["reports"]
            related_reports = [
                report for report in existing_reports
                if report.get("source_document_id") in candidate_source_ids
            ]
            if related_reports:
                report_lines = [
                    f'{report["period"]} • № {report["report_number"]} • '
                    f'{report["status"]} • источник ID {report["source_document_id"]}'
                    for report in related_reports
                ]
                answer = QMessageBox.warning(
                    dlg, "Возможный повторный КС-2",
                    "Этот документ или его копия с идентичным извлечённым содержимым "
                    "уже закреплён за месячным отчётом этого договора. "
                    "Повторное использование может привести к двойному учёту одного акта. "
                    "Проверь, не зарегистрирован ли этот КС-2 ранее.\n\n"
                    + "\n".join(report_lines)
                    + "\n\nПродолжить создание отчёта только после проверки?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return
            confirmed = QMessageBox.question(
                dlg, "Проверка источника КС-2",
                f"За месячным отчётом будет закреплён документ:\n"
                f"{source_row['original_name']} (ID {source_id})\n"
                f"Категория: {source_row['category']}\n\n"
                "Проверь, что это именно тот КС-2, по которому закрываются объёмы. "
                "Если документ сканированный и OCR не сможет извлечь строки, его всё равно "
                "можно использовать для ручного ввода после проверки инженером. "
                "Все строки этого отчёта должны ссылаться именно на выбранный файл.\n\n"
                "Закрепить этот документ за отчётом?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if confirmed != QMessageBox.Yes:
                return
            try:
                quantity_register.create_monthly_report(contract_id, period, number, source_id)
                refresh()
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось создать отчёт", str(exc))

        def add_line():
            report_id = selected_report_id()
            contract_id = selected_contract_id()
            if report_id is None or contract_id is None:
                QMessageBox.information(dlg, "Строка объёма", "Сначала создай и выбери месячный отчёт.")
                return
            register = quantity_register.get_contract_register(contract_id)
            report = next((r for r in register["reports"] if r["id"] == report_id), None)
            if report is None or report["status"] != "draft":
                QMessageBox.information(dlg, "Строка объёма", "Добавлять строки можно только в черновик.")
                return
            if not register["items"]:
                QMessageBox.information(dlg, "Строка объёма", "Сначала добавь позицию договора.")
                return
            labels = [
                f"{item['item_code']} — {item['description']} ({item['unit']})"
                for item in register["items"]
            ]
            selected, ok = QInputDialog.getItem(dlg, "Позиция договора", "К какой позиции отнести объём?", labels, 0, False)
            if not ok:
                return
            item = register["items"][labels.index(selected)]
            source_unit, ok = QInputDialog.getText(
                dlg, "Единица измерения КС-2",
                f"Единица измерения в исходной строке КС-2 (договорная: {item['unit']}):",
                text=item["unit"],
            )
            if not ok or not source_unit.strip():
                return
            quantity, ok = QInputDialog.getText(dlg, "Месячный объём", "Количество по проверенной строке КС-2:")
            if not ok or not quantity.strip():
                return
            locator, ok = QInputDialog.getText(dlg, "Источник объёма", "Место в КС-2 (страница/таблица/строка):")
            if not ok or not locator.strip():
                return
            evidence, ok = QInputDialog.getText(dlg, "Основание объёма", "Краткая выдержка из строки КС-2:")
            if not ok or not evidence.strip():
                return
            source_id = report["source_document_id"]
            source_row = next((row for row in documents if row["id"] == source_id), None)
            if source_row is None:
                QMessageBox.warning(dlg, "Строка объёма", "Закреплённый за отчётом документ КС-2 не найден в карточке объекта.")
                return
            try:
                document_processing.verify_stored_document(source_id)
            except document_processing.DocumentProcessingError as exc:
                QMessageBox.warning(
                    dlg, "Источник КС-2 не прошёл проверку",
                    f"Ручной объём не добавлен. Не удалось подтвердить целостность исходного файла:\n{exc}",
                )
                return
            confirm = QMessageBox.question(
                dlg, "Источник месячного объёма",
                f"Строка будет записана из документа, закреплённого за отчётом:\n{source_row['original_name']} (ID {source_id})\n\nПродолжить?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
            )
            if confirm != QMessageBox.Yes:
                return
            try:
                quantity_register.add_monthly_line(
                    report_id, item["item_id"], quantity, source_id, locator, evidence,
                    source_unit=source_unit,
                )
                refresh()
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось добавить объём", str(exc))

        def import_ks2():
            report_id = selected_report_id()
            contract_id = selected_contract_id()
            if report_id is None or contract_id is None:
                QMessageBox.information(dlg, "Импорт КС-2", "Сначала создай и выбери месячный отчёт.")
                return
            register = quantity_register.get_contract_register(contract_id)
            report = next((r for r in register["reports"] if r["id"] == report_id), None)
            if report is None or report["status"] != "draft":
                QMessageBox.information(dlg, "Импорт КС-2", "Импортировать строки можно только в черновик отчёта.")
                return
            if not register["items"]:
                QMessageBox.information(dlg, "Импорт КС-2", "Сначала добавь позиции договора.")
                return

            source_id = report["source_document_id"]
            source_row = next((row for row in documents if row["id"] == source_id), None)
            if source_row is None:
                QMessageBox.warning(dlg, "Импорт КС-2", "Закреплённый за отчётом документ КС-2 не найден в карточке объекта.")
                return
            confirm = QMessageBox.question(
                dlg, "Источник импорта КС-2",
                f"Для выбранного отчёта будет разобран закреплённый документ:\n{source_row['original_name']} (ID {source_id})\n\nПродолжить?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
            )
            if confirm != QMessageBox.Yes:
                return
            try:
                segments = document_processing.extract_stored_document(source_id)
                candidates = ks2_parser.parse_ks2_segments(
                    segments, source_id, register["items"]
                )
            except Exception as exc:
                QMessageBox.warning(dlg, "Импорт КС-2", f"Не удалось разобрать документ:\n{exc}")
                return

            if not candidates:
                QMessageBox.information(
                    dlg, "Импорт КС-2",
                    "Не найдены строки, которые можно безопасно разобрать автоматически. "
                    "Строки извлекаются из XLSX, CSV, таблиц DOCX и табличных PDF. "
                    "Для сканированных PDF применяется экспериментальное OCR-восстановление по координатам слов; "
                    "если строки не найдены, структура таблицы могла быть распознана недостаточно надёжно. "
                    "Любые найденные значения требуют обязательной проверки инженером. "
                    "Ни один объём не был добавлен."
                )
                return

            review = QDialog(dlg)
            review.setWindowTitle("Проверка строк КС-2 перед импортом")
            review.resize(1180, 560)
            review_layout = QVBoxLayout(review)
            review_layout.addWidget(QLabel(
                f"Найдено строк: {len(candidates)}. Отметь только проверенные строки, "
                "выбери позицию договора и проверь количество. Автоматического подтверждения нет."
            ))
            review_table = QTableWidget(len(candidates), 7)
            review_table.setHorizontalHeaderLabels([
                "Добавить", "Место в документе", "Шифр", "Наименование работ",
                "Ед.", "Количество", "Позиция договора"
            ])
            review_table.setWordWrap(True)
            review_table.setSelectionBehavior(QTableWidget.SelectRows)
            review_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
            review_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
            item_labels = [
                f"{item['item_code']} — {item['description']} ({item['unit']})"
                for item in register["items"]
            ]
            for row_index, candidate in enumerate(candidates):
                check = QTableWidgetItem()
                check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                check.setCheckState(Qt.Unchecked)
                check.setToolTip(candidate["evidence"])
                review_table.setItem(row_index, 0, check)
                values = [
                    candidate["source_locator"], candidate["item_code"],
                    candidate["description"], candidate["unit"], candidate["quantity"]
                ]
                for column, value in enumerate(values, start=1):
                    cell = QTableWidgetItem(str(value))
                    cell.setToolTip(candidate["evidence"])
                    if column in (1, 2, 3):
                        cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                    review_table.setItem(row_index, column, cell)
                position_combo = QComboBox()
                position_combo.addItem("— выбрать вручную —", None)
                for item, label in zip(register["items"], item_labels):
                    position_combo.addItem(label, item["item_id"])
                suggested = candidate.get("suggested_item_id")
                if suggested is not None:
                    suggested_index = position_combo.findData(suggested)
                    if suggested_index >= 0:
                        position_combo.setCurrentIndex(suggested_index)
                position_combo.setToolTip(candidate.get("match_reason", ""))
                review_table.setCellWidget(row_index, 6, position_combo)
            review_table.resizeRowsToContents()
            review_layout.addWidget(review_table, 1)
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            buttons.button(QDialogButtonBox.Ok).setText("Добавить отмеченные строки")
            buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
            buttons.accepted.connect(review.accept)
            buttons.rejected.connect(review.reject)
            review_layout.addWidget(buttons)
            if review.exec() != QDialog.Accepted:
                return

            batch = []
            selection_errors = []
            for row_index, candidate in enumerate(candidates):
                check = review_table.item(row_index, 0)
                if check is None or check.checkState() != Qt.Checked:
                    continue
                position_combo = review_table.cellWidget(row_index, 6)
                item_id = position_combo.currentData() if position_combo else None
                if item_id is None:
                    selection_errors.append(
                        f"{candidate['source_locator']}: не выбрана позиция договора"
                    )
                    continue
                quantity_cell = review_table.item(row_index, 5)
                unit_cell = review_table.item(row_index, 4)
                batch.append({
                    "contract_item_id": item_id,
                    "quantity": quantity_cell.text().strip() if quantity_cell else "",
                    "source_document_id": source_id,
                    "source_locator": candidate["source_locator"],
                    "evidence": candidate["evidence"],
                    "source_unit": unit_cell.text().strip() if unit_cell else "",
                })
            if not batch and not selection_errors:
                QMessageBox.information(
                    dlg, "Импорт КС-2", "Не отмечено ни одной строки для добавления."
                )
                return
            if selection_errors:
                QMessageBox.warning(
                    dlg, "Импорт КС-2",
                    "Пакет не добавлен:\n" + "\n".join(selection_errors[:12])
                )
                return
            try:
                added_ids = quantity_register.add_monthly_lines(report_id, batch)
            except Exception as exc:
                QMessageBox.warning(
                    dlg, "Импорт КС-2",
                    f"Пакет не добавлен. Все строки оставлены без изменений.\n\n{exc}"
                )
                return
            refresh()
            QMessageBox.information(
                dlg, "Результат импорта КС-2",
                f"Добавлено строк в черновик: {len(added_ids)}. Пакет записан целиком."
            )

        def view_monthly_lines():
            report_id = selected_report_id()
            if report_id is None:
                QMessageBox.information(dlg, "Строки отчёта", "Сначала выбери месячный отчёт.")
                return
            try:
                lines = quantity_register.list_monthly_lines(report_id)
            except Exception as exc:
                QMessageBox.warning(dlg, "Строки отчёта", str(exc))
                return
            details = QDialog(dlg)
            details.setWindowTitle("Строки месячного отчёта")
            details.resize(1100, 560)
            details_layout = QVBoxLayout(details)
            details_layout.addWidget(QLabel(
                "Проверь позицию договора, количество и исходный фрагмент. "
                "Утверждённый отчёт неизменяем; для исправления черновика отклони его и создай новый."
            ))
            lines_table = QTableWidget(len(lines), 7)
            lines_table.setHorizontalHeaderLabels([
                "Шифр", "Наименование", "Ед.", "Количество",
                "Исходный документ", "Место в документе", "Фрагмент-основание"
            ])
            lines_table.setEditTriggers(QTableWidget.NoEditTriggers)
            lines_table.setSelectionBehavior(QTableWidget.SelectRows)
            lines_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
            lines_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
            for row_index, line in enumerate(lines):
                values = [
                    line["item_code"], line["description"], line["unit"],
                    line["quantity"],
                    f'{line["source_document_name"]} (ID {line["source_document_id"]})',
                    line["source_locator"], line["evidence"],
                ]
                for column, value in enumerate(values):
                    cell = QTableWidgetItem(str(value))
                    cell.setToolTip(str(value))
                    lines_table.setItem(row_index, column, cell)
            lines_table.resizeRowsToContents()
            details_layout.addWidget(lines_table, 1)
            details_layout.addWidget(QLabel(f"Всего строк: {len(lines)}"))
            close = QDialogButtonBox(QDialogButtonBox.Close)
            close.rejected.connect(details.reject)
            close.accepted.connect(details.accept)
            details_layout.addWidget(close)
            details.exec()

        def manage_drawing_reference():
            report_id = selected_report_id()
            if report_id is None:
                QMessageBox.information(dlg, "Привязка к чертежу", "Сначала выбери месячный отчёт.")
                return
            try:
                lines = quantity_register.list_monthly_lines(report_id)
            except Exception as exc:
                QMessageBox.warning(dlg, "Привязка к чертежу", str(exc))
                return
            if not lines:
                QMessageBox.information(dlg, "Привязка к чертежу", "В выбранном отчёте пока нет строк объёмов.")
                return
            line_labels = [
                f"{line['item_code']} — {line['description']} | {line['quantity']} {line['unit']} | {line['source_locator']}"
                for line in lines
            ]
            selected, ok = QInputDialog.getItem(
                dlg, "Строка объёма", "Выбери строку для привязки:", line_labels, 0, False
            )
            if not ok:
                return
            line = lines[line_labels.index(selected)]
            try:
                references = drawing_references.list_references(line["id"])
            except Exception as exc:
                QMessageBox.warning(dlg, "Привязка к чертежу", str(exc))
                return

            pending = [ref for ref in references if ref["status"] == "needs_review"]
            if pending:
                actions = ["Добавить новую привязку", "Подтвердить существующую", "Отклонить существующую"]
                action, accepted = QInputDialog.getItem(
                    dlg, "Привязки к чертежу",
                    f"Для строки уже есть привязки: {len(references)}. Выбери действие:",
                    actions, 0, False
                )
                if not accepted:
                    return
                if action != actions[0]:
                    labels = [
                        f"{ref['drawing_name']} — {ref['drawing_locator']} — {ref['fact_value']}"
                        for ref in pending
                    ]
                    chosen, accepted = QInputDialog.getItem(
                        dlg, "Проверка привязки", "Выбери привязку для проверки:", labels, 0, False
                    )
                    if not accepted:
                        return
                    reference = pending[labels.index(chosen)]
                    decision = "confirmed" if action == actions[1] else "rejected"
                    try:
                        drawing_references.review_reference(reference["id"], decision)
                        QMessageBox.information(
                            dlg, "Решение сохранено",
                            "Привязка подтверждена инженером." if decision == "confirmed"
                            else "Привязка отклонена."
                        )
                    except Exception as exc:
                        QMessageBox.warning(dlg, "Не удалось проверить привязку", str(exc))
                    return

            drawing_labels = [
                f"{row['original_name']} (ID {row['id']})"
                for row in documents
                if str(row["file_extension"] or "").lower() in (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")
            ]
            drawing_rows = [
                row for row in documents
                if str(row["file_extension"] or "").lower() in (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")
            ]
            if not drawing_rows:
                QMessageBox.information(
                    dlg, "Нет чертежей",
                    "Добавь в карточку объекта проектные листы PDF или изображения, затем повтори привязку."
                )
                return
            drawing_name, accepted = QInputDialog.getItem(
                dlg, "Проектный чертёж", "Выбери документ с чертежом:", drawing_labels, 0, False
            )
            if not accepted:
                return
            drawing_id = drawing_rows[drawing_labels.index(drawing_name)]["id"]
            locator, accepted = QInputDialog.getText(
                dlg, "Место в чертеже", "Укажи лист и фрагмент (например: лист КЖ-3, оси А-В/1-4):"
            )
            if not accepted or not locator.strip():
                return
            kinds = [
                ("Оси", "axis"), ("Высотная отметка", "elevation"),
                ("Узел / деталь", "detail"), ("Лист", "sheet"),
                ("Зона / участок", "zone"), ("Ручное примечание", "manual_note")
            ]
            kind_label, accepted = QInputDialog.getItem(
                dlg, "Тип привязки", "Что именно указано на чертеже:", [x[0] for x in kinds], 0, False
            )
            if not accepted:
                return
            fact_value, accepted = QInputDialog.getText(
                dlg, "Значение на чертеже", "Ось, отметка или обозначение:"
            )
            if not accepted or not fact_value.strip():
                return
            evidence, accepted = QInputDialog.getText(
                dlg, "Основание", "Кратко опиши видимый фрагмент / подпись, подтверждающую привязку:"
            )
            if not accepted or not evidence.strip():
                return
            try:
                reference_id = drawing_references.create_reference(
                    line["id"], drawing_id, locator, kinds[[x[0] for x in kinds].index(kind_label)][1],
                    fact_value, evidence, "low"
                )
                QMessageBox.information(
                    dlg, "Привязка сохранена",
                    f"Создана привязка №{reference_id} со статусом «требует проверки». "
                    "Она не считается подтверждённой до отдельного решения инженера."
                )
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось создать привязку", str(exc))

        def change_report_status(approve):
            report_id = selected_report_id()
            if report_id is None:
                QMessageBox.information(dlg, "Статус отчёта", "Выбери месячный отчёт.")
                return
            answer = QMessageBox.question(
                dlg, "Подтверждение" if approve else "Отклонение",
                "Подтвердить отчёт? Его объёмы попадут в накопительный итог."
                if approve else "Отклонить черновик? Его объёмы не попадут в накопительный итог.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if answer != QMessageBox.Yes:
                return
            try:
                if approve:
                    quantity_register.approve_monthly_report(report_id)
                else:
                    quantity_register.reject_monthly_report(report_id)
                refresh()
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось изменить статус", str(exc))

        contract_combo.currentIndexChanged.connect(refresh)
        report_combo.currentIndexChanged.connect(update_report_actions)
        add_contract_btn.clicked.connect(add_contract)
        edit_contract_btn.clicked.connect(edit_contract)
        edit_item_btn.clicked.connect(edit_item)
        add_item_btn.clicked.connect(add_item)
        import_contract_btn.clicked.connect(import_contract_items)
        add_report_btn.clicked.connect(add_report)
        add_line_btn.clicked.connect(add_line)
        import_ks2_btn.clicked.connect(import_ks2)
        drawing_reference_btn.clicked.connect(manage_drawing_reference)
        view_lines_btn.clicked.connect(view_monthly_lines)
        approve_btn.clicked.connect(lambda: change_report_status(True))
        reject_btn.clicked.connect(lambda: change_report_status(False))

        close_buttons = QDialogButtonBox(QDialogButtonBox.Close)
        close_buttons.rejected.connect(dlg.reject)
        close_buttons.accepted.connect(dlg.accept)
        layout.addWidget(close_buttons)
        refresh()
        dlg.exec()


    def generate_document_draft(self):
        """Подготовить проверяемый DOCX-черновик и сохранить его в карточку объекта."""
        if not self.current_project_id:
            QMessageBox.information(self, "Черновик ИД", "Сначала открой строительный объект.")
            return
        documents = db.list_documents(self.current_project_id)
        if not documents:
            QMessageBox.information(self, "Черновик ИД", "Сначала добавь исходные документы объекта.")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("Подготовка черновика исполнительной документации")
        dlg.resize(760, 760)
        dialog_layout = QVBoxLayout(dlg)
        notice = QLabel(
            "Создаётся только рабочий DOCX-черновик. Незаполненные поля будут отмечены. "
            "Документ не утверждается автоматически; состав и применимость сведений проверяет инженер."
        )
        notice.setWordWrap(True)
        dialog_layout.addWidget(notice)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        content = QWidget()
        layout = QVBoxLayout(content)
        scroll.setWidget(content)
        dialog_layout.addWidget(scroll, 1)

        form = QFormLayout()
        kind = QComboBox()
        kind.addItems([
            "АОСР — рабочая заготовка",
            "Исполнительная геодезическая схема фактического положения — рабочая заготовка",
            "Исполнительная схема результатов работ / профиль сети — рабочая заготовка",
            "Журнал работ — рабочая заготовка",
            "Произвольный документ ИД — черновик",
        ])
        title = QLineEdit("Акт освидетельствования скрытых работ — черновик")
        widgets = {
            "Номер документа": QLineEdit(),
            "Дата составления": QLineEdit(),
            "Вид / наименование работ": QLineEdit(),
            "Место работ (оси, отметки, зона)": QLineEdit(),
            "Проект, шифр и лист": QLineEdit(),
            "Дата начала работ": QLineEdit(),
            "Дата окончания работ": QLineEdit(),
            "Подрядная организация": QLineEdit(),
            "Представитель подрядчика": QLineEdit(),
            "Представитель строительного контроля": QLineEdit(),
            "Представитель проектировщика (если применимо)": QLineEdit(),
        }
        form.addRow("Тип документа", kind)
        form.addRow("Название документа", title)
        for label, widget in widgets.items():
            form.addRow(label, widget)
        layout.addLayout(form)

        # Специализированные поля и разделы зависят от типа исполнительного документа.
        # Значения кэшируются при переключении типа, чтобы не терять введённые данные.
        specialized_container = QWidget()
        specialized_layout = QVBoxLayout(specialized_container)
        specialized_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(specialized_container)
        specialized_cache = {}
        specialized_widgets = {"fields": {}, "sections": {}}
        active_template_key = [None]

        def save_specialized_values():
            key = active_template_key[0]
            if not key:
                return
            specialized_cache[key] = {
                "fields": {
                    label: widget.text()
                    for label, widget in specialized_widgets["fields"].items()
                },
                "sections": {
                    heading: widget.toPlainText()
                    for heading, widget in specialized_widgets["sections"].items()
                },
            }

        def clear_specialized_layout():
            while specialized_layout.count():
                item = specialized_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()

        def update_specialized_form(index):
            save_specialized_values()
            clear_specialized_layout()
            template = id_document_templates.get_document_template(kind.itemText(index))
            specialized_widgets["fields"] = {}
            specialized_widgets["sections"] = {}
            active_template_key[0] = template["key"] if template else None
            if not template:
                return

            saved = specialized_cache.get(template["key"], {})
            field_values = saved.get("fields", {})
            section_values = saved.get("sections", {})

            fields_group = QGroupBox("Специализированные реквизиты")
            fields_form = QFormLayout(fields_group)
            common_labels = {label.casefold() for label in widgets}
            for label in template["fields"]:
                # Общие реквизиты (например, даты начала/окончания) уже есть
                # в верхней части формы. Не показываем второй такой же ввод.
                if label.casefold() in common_labels:
                    continue
                field_widget = QLineEdit()
                field_widget.setPlaceholderText("Заполни по проверенным исходным документам")
                field_widget.setText(field_values.get(label, ""))
                specialized_widgets["fields"][label] = field_widget
                fields_form.addRow(label, field_widget)
            specialized_layout.addWidget(fields_group)

            sections_group = QGroupBox("Специализированные разделы")
            sections_layout = QVBoxLayout(sections_group)
            for heading in template["sections"]:
                sections_layout.addWidget(QLabel(heading))
                section_widget = QTextEdit()
                section_widget.setPlaceholderText(
                    "Внеси проверенные сведения; если данных нет, оставь пустым — поле будет отмечено в черновике."
                )
                section_widget.setMinimumHeight(72)
                section_widget.setPlainText(section_values.get(heading, ""))
                specialized_widgets["sections"][heading] = section_widget
                sections_layout.addWidget(section_widget)
            specialized_layout.addWidget(sections_group)

        def update_title(index):
            defaults = [
                "Акт освидетельствования скрытых работ — черновик",
                "Исполнительная геодезическая схема фактического положения — черновик",
                "Исполнительная схема результатов работ / профиль сети — черновик",
                "Журнал работ — черновик",
                "Исполнительная документация — черновик",
            ]
            title.setText(defaults[index])
            update_specialized_form(index)

        kind.currentIndexChanged.connect(update_title)
        update_specialized_form(kind.currentIndex())

        content_group = QGroupBox("Содержание")
        content_layout = QVBoxLayout(content_group)
        content_layout.addWidget(QLabel("Описание выполненных работ"))
        work_description = QTextEdit()
        work_description.setPlaceholderText("Внеси описание по проверенным первичным документам.")
        content_layout.addWidget(work_description)
        content_layout.addWidget(QLabel("Материалы и документы качества"))
        materials = QTextEdit()
        materials.setPlaceholderText("Укажи материалы, партии, паспорта и сертификаты либо оставь пустым.")
        materials.setMaximumHeight(90)
        content_layout.addWidget(materials)
        content_layout.addWidget(QLabel("Дополнительные сведения / замечания"))
        remarks = QTextEdit()
        remarks.setPlaceholderText("Дополнительные сведения, ограничения или вопросы для проверки.")
        remarks.setMaximumHeight(90)
        content_layout.addWidget(remarks)
        layout.addWidget(content_group, 1)

        source_group = QGroupBox("Документы-основания")
        source_layout = QVBoxLayout(source_group)
        source_list = QListWidget()
        source_layout.addWidget(source_list)
        source_rows = []

        def add_source():
            labels = [f"{row['original_name']} (ID {row['id']})" for row in documents]
            chosen, accepted = QInputDialog.getItem(
                dlg, "Документ-основание", "Выбери документ объекта:", labels, 0, False
            )
            if not accepted:
                return
            source_row = documents[labels.index(chosen)]
            locator, accepted = QInputDialog.getText(
                dlg, "Место в документе", "Укажи страницу, лист, таблицу или пункт:"
            )
            if not accepted or not locator.strip():
                return
            evidence, accepted = QInputDialog.getText(
                dlg, "Фрагмент основания", "Кратко укажи проверенный фрагмент / основание:"
            )
            if not accepted or not evidence.strip():
                return
            source_rows.append({
                "document_id": source_row["id"],
                "locator": locator.strip(),
                "evidence": evidence.strip(),
            })
            source_list.addItem(
                f"{source_row['original_name']} • {locator.strip()} • {evidence.strip()}"
            )

        def remove_source():
            row_index = source_list.currentRow()
            if row_index >= 0:
                source_list.takeItem(row_index)
                source_rows.pop(row_index)

        source_buttons = QHBoxLayout()
        add_source_btn = QPushButton("+ Добавить основание")
        remove_source_btn = QPushButton("Удалить выбранное")
        add_source_btn.clicked.connect(add_source)
        remove_source_btn.clicked.connect(remove_source)
        source_buttons.addWidget(add_source_btn)
        source_buttons.addWidget(remove_source_btn)
        source_layout.addLayout(source_buttons)
        layout.addWidget(source_group, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Создать и сохранить черновик")
        buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        dialog_layout.addWidget(buttons)
        if dlg.exec() != QDialog.Accepted:
            return

        save_specialized_values()
        fields = [
            {"label": label, "value": widget.text().strip()}
            for label, widget in widgets.items()
        ]
        fields.extend(
            {"label": label, "value": widget.text().strip()}
            for label, widget in specialized_widgets["fields"].items()
        )
        sections = [
            {"heading": "Описание выполненных работ", "content": work_description.toPlainText()},
            {"heading": "Материалы и документы качества", "content": materials.toPlainText()},
            {"heading": "Дополнительные сведения / замечания", "content": remarks.toPlainText()},
        ]
        sections.extend(
            {"heading": heading, "content": widget.toPlainText()}
            for heading, widget in specialized_widgets["sections"].items()
        )
        project = next(
            (row for row in db.list_projects() if row["id"] == self.current_project_id), None
        )
        if project is None:
            QMessageBox.warning(self, "Черновик ИД", "Объект больше не найден. Черновик не создан.")
            return
        safe = "".join(
            char if char.isalnum() or char in " -_." else "_"
            for char in project["name"]
        ).strip() or f"object_{self.current_project_id}"
        target_dir = db.FILES_DIR / f"{self.current_project_id}_{safe}"
        filename = "".join(
            char if char.isalnum() or char in " -_." else "_"
            for char in title.text()
        ).strip() or "Черновик_ИД"
        filename = filename[:100] + ".docx"

        try:
            with tempfile.TemporaryDirectory(prefix="pto-draft-") as temp_dir:
                output = Path(temp_dir) / filename
                document_generation.generate_draft_docx(
                    self.current_project_id, kind.currentText(), title.text(),
                    fields, sections, sources=source_rows, output_path=output,
                )
                saved = document_storage.store_document(
                    self.current_project_id, output, target_dir
                )
            self.refresh_documents()
            QMessageBox.information(
                self, "Черновик сохранён",
                "DOCX-черновик создан и добавлен в документы объекта.\n\n"
                f"Файл: {saved['original_name']}\nПуть: {saved['stored_path']}\n\n"
                "Перед применением проверь реквизиты, основания, состав участников "
                "и применимые требования. Незаполненные поля оставлены явно."
            )
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось создать черновик", str(exc))

    def create_backup(self):
        try:
            archive_path = backup.create_backup()
            manifest = backup.verify_backup(archive_path)
            message = "Архив проверен." + chr(10) + "Файлов объектов: " + str(manifest["files_count"]) + chr(10) + chr(10) + str(archive_path)
            QMessageBox.information(self, "Резервная копия создана", message)
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка резервного копирования", str(exc))
    def restore_backup(self):
        archive_path, _ = QFileDialog.getOpenFileName(
            self, "Выбрать резервную копию", str(backup.BACKUP_DIR), "Резервные копии ПТО (*.zip)")
        if not archive_path:
            return
        answer = QMessageBox.warning(
            self, "Подтверждение восстановления",
            "Текущая база и папка документов будут заменены данными из выбранной копии. "
            "Перед заменой программа автоматически создаст дополнительную резервную копию текущих данных.\n\n"
            "Продолжить восстановление?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            result = backup.restore_backup(archive_path)
            self.current_project_id = None
            self.refresh_projects()
            self.pages.setCurrentIndex(0)
            QMessageBox.information(
                self, "Восстановление завершено",
                "Данные успешно восстановлены.\nФайлов объектов: " + str(result["files_count"]) +
                "\n\nПредварительная копия текущих данных сохранена здесь:\n" + str(result["safety_backup"]))
        except Exception as exc:
            QMessageBox.critical(self, "Не удалось восстановить данные", str(exc))
    @staticmethod
    def _format_size(size):
        value = float(size)
        for unit in ("Б", "КБ", "МБ", "ГБ"):
            if value < 1024 or unit == "ГБ":
                return f"{value:.1f} {unit}" if unit != "Б" else f"{int(value)} Б"
            value /= 1024

    def add_documents(self):
        if not self.current_project_id:
            QMessageBox.information(self, "Выбор объекта", "Сначала открой объект.")
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Добавить документы", "",
            "Документы (*.pdf *.docx *.xlsx *.txt *.csv *.jpg *.jpeg *.png *.tif *.tiff *.bmp);;Все файлы (*.*)"
        )
        if not paths:
            return

        unsupported = [
            Path(path).name for path in paths
            if not document_processing.supports_text_extraction(path)
        ]
        if unsupported:
            answer = QMessageBox.question(
                self, "Форматы без извлечения текста",
                "Следующие файлы можно сохранить в карточке объекта, но программа "
                "не сможет автоматически извлечь из них текст или добавить его в поиск:\n\n"
                + "\n".join(unsupported)
                + "\n\nСохранить их как обычные вложения?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if answer != QMessageBox.Yes:
                return

        project = next(r for r in db.list_projects() if r["id"] == self.current_project_id)
        safe = "".join(c if c.isalnum() or c in " -_." else "_" for c in project["name"]).strip() or f"object_{self.current_project_id}"
        target_dir = db.FILES_DIR / f"{self.current_project_id}_{safe}"
        added, replaced, existing, errors = 0, 0, [], []

        for src in paths:
            source = Path(src)
            try:
                # A logical KS-2 duplicate can have another filename or PDF
                # metadata. Warn only; the engineer chooses existing or separate.
                # Unsupported attachments remain storable after the explicit
                # confirmation above, but they cannot be used for text-based
                # duplicate detection. Monthly KS-2 registration still fails
                # closed and asks for a manual duplicate check.
                if document_processing.supports_text_extraction(src):
                    try:
                        logical_duplicates = ks2_duplicate_detector.find_logical_duplicates(
                            self.current_project_id, src
                        )
                    except document_processing.DocumentProcessingError as check_error:
                        answer = QMessageBox.question(
                            self, "Проверка повторов не завершена",
                            "Не удалось полностью проверить документ на логические дубли КС-2. "
                            "Это НЕ означает, что документ уникален.\n\n"
                            f"Причина: {check_error}\n\n"
                            "Проверь возможные дубли вручную. Сохранить файл как отдельный документ?",
                            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
                        )
                        if answer != QMessageBox.Yes:
                            continue
                        logical_duplicates = []
                else:
                    logical_duplicates = []
                if logical_duplicates:
                    labels = [
                        f"{row['original_name']} (ID {row['id']})"
                        for row in logical_duplicates
                    ]
                    selected_label, ok = QInputDialog.getItem(
                        self, "Возможный дубль КС-2",
                        "Содержимое КС-2 совпадает с уже сохранённым документом. "
                        "Это предупреждение по извлечённому тексту, а не автоматическое решение. "
                        "Выбери найденный документ:",
                        labels, 0, False
                    )
                    if not ok:
                        continue
                    duplicate = logical_duplicates[labels.index(selected_label)]
                    box = QMessageBox(self)
                    box.setWindowTitle("Подтверждение обработки дубля КС-2")
                    box.setText(
                        f"Вероятно, это тот же акт КС-2, что и документ ID {duplicate['id']} "
                        f"«{duplicate['original_name']}». "
                        "Имя файла и PDF metadata не учитываются при сравнении текста. "
                        "Автоматическая замена и связывание не выполняются."
                    )
                    use_button = box.addButton("Использовать существующий", QMessageBox.AcceptRole)
                    separate_button = box.addButton("Сохранить отдельно", QMessageBox.DestructiveRole)
                    cancel_button = box.addButton("Отмена", QMessageBox.RejectRole)
                    box.exec()
                    if box.clickedButton() == use_button:
                        existing.append(
                            f"{source.name}: выбран существующий КС-2 ID {duplicate['id']}."
                        )
                        continue
                    if box.clickedButton() == separate_button:
                        document_storage.store_document(
                            self.current_project_id, src, target_dir, allow_duplicate=True
                        )
                        added += 1
                        continue
                    if box.clickedButton() == cancel_button or box.clickedButton() is None:
                        continue

                same_name = db.find_documents_by_name(self.current_project_id, source.name)
                if same_name:
                    if len(same_name) == 1:
                        selected = same_name[0]
                    else:
                        labels = [
                            f"ID {row['id']} • {row['added_at']} • {row['stored_path']}"
                            for row in same_name
                        ]
                        choice, ok = QInputDialog.getItem(
                            self, "Выбрать документ для замены",
                            f"Найдено документов с именем «{source.name}». Какой заменить?",
                            labels, 0, False
                        )
                        if not ok:
                            continue
                        selected = same_name[labels.index(choice)]

                    replace_box = QMessageBox(self)
                    replace_box.setWindowTitle("Документ с таким именем уже есть")
                    replace_box.setText(
                        f"В объекте уже хранится «{source.name}».\n\n"
                        "Можно сохранить загружаемый файл как новую редакцию выбранного документа "
                        "с сохранением предыдущей версии либо добавить его отдельно."
                    )
                    replace_button = replace_box.addButton("Заменить существующий", QMessageBox.AcceptRole)
                    separate_button = replace_box.addButton("Сохранить отдельно", QMessageBox.DestructiveRole)
                    cancel_button = replace_box.addButton("Отмена", QMessageBox.RejectRole)
                    replace_box.exec()
                    clicked = replace_box.clickedButton()
                    if clicked == cancel_button or clicked is None:
                        continue
                    if clicked == replace_button:
                        selected_path = Path(selected["stored_path"])
                        selected_hash = selected["sha256"] or (
                            document_storage.calculate_sha256(selected_path) if selected_path.is_file() else None
                        )
                        if document_storage.calculate_sha256(source) == selected_hash:
                            existing.append(f"{source.name}: содержимое уже полностью совпадает с документом ID {selected['id']}.")
                            continue
                        result = document_storage.store_revision(
                            self.current_project_id, selected["id"], src,
                            Path(selected["stored_path"]).parent
                        )
                        replaced += 1
                        continue
                    # Явный выбор «Сохранить отдельно» не связывает запись с историей версий.
                    document_storage.store_document(
                        self.current_project_id, src, target_dir, allow_duplicate=True
                    )
                    added += 1
                    continue

                try:
                    document_storage.store_document(self.current_project_id, src, target_dir)
                    added += 1
                except document_storage.DuplicateDocumentError as duplicate_error:
                    duplicate = duplicate_error.existing_document
                    box = QMessageBox(self)
                    box.setWindowTitle("Найден точный дубль")
                    box.setText(
                        f"Файл «{source.name}» побайтно совпадает с уже сохранённым документом "
                        f"ID {duplicate['id']} («{duplicate['original_name']}»).\n\n"
                        "Можно оставить существующий документ или сохранить ещё одну отдельную копию. "
                        "Новая редакция не создаётся."
                    )
                    keep_button = box.addButton("Оставить существующий", QMessageBox.AcceptRole)
                    separate_button = box.addButton("Сохранить отдельно", QMessageBox.DestructiveRole)
                    box.addButton("Отмена", QMessageBox.RejectRole)
                    box.exec()
                    if box.clickedButton() == separate_button:
                        document_storage.store_document(
                            self.current_project_id, src, target_dir, allow_duplicate=True
                        )
                        added += 1
                    elif box.clickedButton() == keep_button:
                        existing.append(f"{source.name}: используется существующий документ ID {duplicate['id']}.")
            except Exception as exc:
                errors.append(f"{source.name}: {exc}")

        self.refresh_documents()
        messages = []
        if added:
            messages.append(f"Добавлено отдельных документов: {added}.")
        if replaced:
            messages.append(f"Заменено с сохранением истории редакций: {replaced}.")
        if existing:
            messages.append("Совпадения:\n" + "\n".join(existing))
        if errors:
            messages.append("Не удалось обработать:\n" + "\n".join(errors))
        if messages:
            QMessageBox.information(self, "Результат добавления", "\n\n".join(messages))

    def upload_document_revision(self):
        """Добавляет файл как следующую редакцию выбранного документа, не перезаписывая оригинал."""
        row = self.doc_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Новая редакция", "Сначала выбери документ в таблице.")
            return
        cell = self.doc_table.item(row, 0)
        document_id = cell.data(Qt.UserRole) if cell else None
        if not document_id:
            QMessageBox.warning(self, "Новая редакция", "Не удалось определить выбранный документ.")
            return
        source_path, _ = QFileDialog.getOpenFileName(
            self, "Выбрать новую редакцию документа", "",
            "Документы (*.pdf *.docx *.xlsx *.txt *.csv *.jpg *.jpeg *.png *.tif *.tiff *.bmp);;Все файлы (*.*)"
        )
        if not source_path:
            return
        base = next((item for item in db.list_documents(self.current_project_id)
                     if item["id"] == document_id), None)
        if base is None:
            QMessageBox.warning(self, "Новая редакция", "Исходная запись документа не найдена.")
            return
        answer = QMessageBox.question(
            self, "Добавить редакцию",
            "Файл будет сохранён как новая редакция выбранного документа. "
            "Предыдущие редакции останутся в истории. Для КС-2 и чертежей "
            "связанные объёмы и исполнительные документы автоматически не переписываются.\n\n"
            f"Документ: {base['original_name']}\nНовый файл: {Path(source_path).name}\n\nПродолжить?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if answer != QMessageBox.Yes:
            return
        try:
            result = document_storage.store_revision(
                self.current_project_id, document_id, source_path,
                Path(base["stored_path"]).parent
            )
            self.refresh_documents()
            QMessageBox.information(
                self, "Редакция добавлена",
                f"Добавлена редакция № {result['version_number']} документа «{base['original_name']}».\n"
                "Она сохранена отдельно; предыдущие версии не изменены. "
                "Проверь содержимое и вручную актуализируй связанные данные."
            )
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось добавить редакцию", str(exc))

    def index_selected_document(self):
        row = self.doc_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Извлечение текста", "Сначала выбери документ в таблице.")
            return
        item = self.doc_table.item(row, 0)
        document_id = item.data(Qt.UserRole) if item else None
        try:
            result = document_processing.index_document(document_id)
            QMessageBox.information(
                self, "Текст извлечён",
                f"Документ: {result['name']}\nФрагментов добавлено в поиск: {result['segments']}"
            )
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось извлечь текст", str(exc))



    def analyze_selected_drawing_pdf(self):
        """Строит консервативный индекс листов выбранного PDF."""
        row = self.doc_table.currentRow()
        if row < 0:
            QMessageBox.information(
                self, "Анализ листов чертежа",
                "Сначала выбери PDF или растровый скан (PNG, JPG, TIFF, BMP)."
            )
            return
        item = self.doc_table.item(row, 0)
        document_id = item.data(Qt.UserRole) if item else None
        if not document_id:
            return
        try:
            result = drawing_index.analyze_stored_drawing(document_id)
            pages = result.get("pages", [])
            dlg = QDialog(self)
            dlg.setWindowTitle("Индекс листов проектной документации")
            dlg.resize(900, 600)
            layout = QVBoxLayout(dlg)
            notice = QLabel(
                "Все найденные реквизиты — неподтверждённые кандидаты. "
                "Сверь их с изображением листа и основной надписью. Автоматического подтверждения нет."
            )
            notice.setText(notice.text() + " Дважды щёлкни по строке, чтобы открыть соответствующую страницу чертежа.")
            notice.setWordWrap(True)
            layout.addWidget(notice)
            table = QTableWidget(0, 5)
            table.setHorizontalHeaderLabels(["Страница / кадр", "Тип реквизита", "Найденное значение", "Уверенность", "Исходный фрагмент"])
            table.setEditTriggers(QTableWidget.NoEditTriggers)
            table.setSelectionBehavior(QTableWidget.SelectRows)
            table.horizontalHeader().setStretchLastSection(True)
            layout.addWidget(table, 1)
            labels = {
                "sheet_number": "Обозначение листа", "title": "Название",
                "scale": "Масштаб", "revision": "Изменение",
                "axis": "Оси", "elevation": "Отметка",
            }
            for page in pages:
                for fact in page.get("facts", []):
                    index = table.rowCount()
                    table.insertRow(index)
                    values = [
                        str(page["page_number"]),
                        labels.get(fact["type"], fact["type"]),
                        fact["value"], fact["confidence"],
                        fact["source_locator"] + " — " + fact["evidence"],
                    ]
                    for column, value in enumerate(values):
                        table.setItem(index, column, QTableWidgetItem(str(value)))
            if not pages:
                layout.addWidget(QLabel("Явные реквизиты листов не найдены. Проверь качество текста/OCR и основную надпись вручную."))
            def open_indexed_page(row, column):
                page_item = table.item(row, 0)
                if page_item is None:
                    return
                try:
                    page_number = int(page_item.text())
                    viewer = drawing_viewer.DrawingViewerDialog(
                        self, document_id, initial_page=page_number
                    )
                    viewer.exec()
                except Exception as exc:
                    QMessageBox.warning(
                        dlg, "Не удалось открыть страницу чертежа", str(exc)
                    )

            table.cellDoubleClicked.connect(open_indexed_page)
            close_btn = QPushButton("Закрыть")
            close_btn.clicked.connect(dlg.accept)
            layout.addWidget(close_btn)
            dlg.exec()
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось проанализировать чертёж", str(exc))

    def open_selected_drawing_viewer(self):
        """Открывает PDF или растровый скан для выделения областей."""
        row = self.doc_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Просмотр чертежа", "Сначала выбери PDF или растровый скан в таблице документов.")
            return
        item = self.doc_table.item(row, 0)
        document_id = item.data(Qt.UserRole) if item else None
        if not document_id:
            return
        try:
            dialog = drawing_viewer.DrawingViewerDialog(self, document_id)
            dialog.exec()
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось открыть чертёж", str(exc))

    def analyze_selected_document(self):
        row = self.doc_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Анализ реквизитов", "Сначала выбери документ в таблице.")
            return
        item = self.doc_table.item(row, 0)
        document_id = item.data(Qt.UserRole) if item else None
        try:
            result = project_analysis.analyze_document(document_id)
            facts = result["facts"]
            labels = {
                "project_codes": "Шифры проекта", "axes": "Оси",
                "elevations": "Отметки", "materials": "Материалы",
                "quantities": "Количество и единицы", "work_types": "Виды работ"
            }
            lines = ["Тип документа: " + str(result.get("document_type") or "не определён")]
            for key, label in labels.items():
                values = facts.get(key, [])
                if values:
                    lines.append("\n" + label + ":")
                    for fact in values[:12]:
                        lines.append("• " + fact["value"] + " [" + fact["source_locator"] +
                                     "; уверенность: " + fact["confidence"] + "]")
            lines.append("\n" + result["notice"])
            QMessageBox.information(self, "Результат анализа документа", "\n".join(lines)[:14000])
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось проанализировать документ", str(exc))

    def show_project_profile(self):
        if not self.current_project_id:
            QMessageBox.information(self, "Сводка по объекту", "Сначала открой объект.")
            return
        try:
            from . import project_profile
            profile = project_profile.build_project_profile(self.current_project_id)
            lines = [
                "Документов обработано: " + str(profile["documents_analyzed"]),
                "Не удалось обработать: " + str(len(profile["documents_failed"])),
            ]
            if profile["documents_failed"]:
                lines.append("\nПроблемные документы:")
                lines.extend("• " + item["name"] + ": " + item["error"] for item in profile["documents_failed"][:10])
            labels = {
                "document_type": "Типы документов", "project_codes": "Шифры проекта",
                "axes": "Оси", "elevations": "Отметки", "materials": "Материалы",
                "quantities": "Количество и единицы", "work_types": "Виды работ"
            }
            for key, label in labels.items():
                values = profile["facts"].get(key, [])
                if values:
                    lines.append("\n" + label + ":")
                    for fact in values[:30]:
                        lines.append("• " + fact["value"] + " — " + fact["document_name"] +
                                     " [" + fact["source_locator"] + "; " + fact["confidence"] + "]")
            lines.append("\nАвтоматические совпадения требуют проверки инженером. Сведения не додумываются.")
            QMessageBox.information(self, "Сводка по объекту", "\n".join(lines)[:28000])
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось сформировать сводку", str(exc))

    def search_project_content(self):
        if not self.current_project_id:
            QMessageBox.information(self, "Поиск", "Сначала открой объект.")
            return
        query, accepted = QInputDialog.getText(self, "Поиск по документам", "Что найти?")
        if not accepted or not query.strip():
            return
        try:
            matches = document_processing.search_project_documents(self.current_project_id, query)
            if not matches:
                QMessageBox.information(
                    self, "Результаты поиска",
                    "Совпадений нет. Если документы ещё не индексировались, выбери файл и нажми «Извлечь текст»."
                )
                return
            lines = []
            for match in matches:
                lines.append(
                    f"{match['original_name']} — {match['locator']}\n{match['text'][:700]}"
                )
            text = "\n\n".join(lines)
            QMessageBox.information(self, f"Найдено фрагментов: {len(matches)}", text[:12000])
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка поиска", str(exc))

    def open_notes_manager(self):
        if not self.current_project_id:
            QMessageBox.information(self, "Заметки объекта", "Сначала открой строительный объект.")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("Заметки объекта")
        dlg.resize(820, 560)
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel("Сохранённые заметки. При редактировании и удалении предыдущий текст сохраняется в истории."))

        notes_list = QListWidget()
        preview = QTextEdit()
        preview.setReadOnly(True)
        preview.setPlaceholderText("Выбери заметку, чтобы посмотреть её текст.")
        layout.addWidget(notes_list, 2)
        layout.addWidget(QLabel("Содержимое заметки"))
        layout.addWidget(preview, 3)

        def refresh_notes(select_id=None):
            notes_list.clear()
            for note in db.list_notes(self.current_project_id):
                stamp = note["updated_at"] or note["created_at"]
                label = f'{note["created_at"]} — {stamp} — {note["body"][:65].replace(chr(10), " ")}'
                item = QListWidgetItem(label)
                item.setData(Qt.UserRole, note["id"])
                notes_list.addItem(item)
                if select_id == note["id"]:
                    notes_list.setCurrentItem(item)
            if notes_list.count() and notes_list.currentRow() < 0:
                notes_list.setCurrentRow(0)
            show_selected()

        def selected_note():
            item = notes_list.currentItem()
            note_id = item.data(Qt.UserRole) if item else None
            if note_id is None:
                return None
            return next((n for n in db.list_notes(self.current_project_id) if n["id"] == note_id), None)

        def show_selected(*_):
            note = selected_note()
            preview.setPlainText(note["body"] if note else "")

        notes_list.currentItemChanged.connect(show_selected)

        buttons = QHBoxLayout()
        edit_btn = QPushButton("Редактировать")
        history_btn = QPushButton("История изменений")
        delete_btn = QPushButton("Удалить заметку")
        close_btn = QPushButton("Закрыть")
        for button in (edit_btn, history_btn, delete_btn, close_btn):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        def edit_selected():
            note = selected_note()
            if not note:
                QMessageBox.information(dlg, "Редактирование", "Выбери заметку.")
                return
            body, accepted = QInputDialog.getMultiLineText(
                dlg, "Редактировать заметку", "Текст заметки:", note["body"]
            )
            if not accepted:
                return
            try:
                db.update_note(note["id"], body)
                refresh_notes(note["id"])
            except Exception as exc:
                QMessageBox.warning(dlg, "Не удалось сохранить", str(exc))

        def show_history():
            note = selected_note()
            if not note:
                QMessageBox.information(dlg, "История заметки", "Выбери заметку.")
                return
            history = db.list_note_history(note["id"])
            if not history:
                QMessageBox.information(dlg, "История заметки", "Изменений пока нет.")
                return
            lines = [
                f'{entry["saved_at"]}\n{entry["body"]}'
                for entry in history
            ]
            QMessageBox.information(dlg, "История изменений заметки", "\n\n".join(lines)[:20000])

        def delete_selected():
            note = selected_note()
            if not note:
                QMessageBox.information(dlg, "Удаление", "Выбери заметку.")
                return
            answer = QMessageBox.question(
                dlg, "Удалить заметку",
                "Убрать заметку из активного списка? Её текст останется в истории объекта.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if answer == QMessageBox.Yes:
                try:
                    db.delete_note(note["id"])
                    refresh_notes()
                except Exception as exc:
                    QMessageBox.warning(dlg, "Не удалось удалить", str(exc))

        edit_btn.clicked.connect(edit_selected)
        history_btn.clicked.connect(show_history)
        delete_btn.clicked.connect(delete_selected)
        close_btn.clicked.connect(dlg.accept)
        refresh_notes()
        dlg.exec()

    def save_note(self):
        body = self.note_edit.toPlainText().strip()
        if not self.current_project_id or not body:
            QMessageBox.information(self,"Заметка","Открой объект и введи текст заметки."); return
        db.add_note(self.current_project_id,body)
        self.note_edit.clear()
        QMessageBox.information(self,"Сохранено","Заметка сохранена в локальной базе объекта.")

    def remove_project(self):
        pid = self.selected_project_id()
        if pid is None: return
        answer = QMessageBox.question(self,"Удалить объект","Удалить объект и записи о его документах из базы? Файлы на диске не удаляются.")
        if answer == QMessageBox.Yes:
            db.delete_project(pid); self.refresh_projects()
