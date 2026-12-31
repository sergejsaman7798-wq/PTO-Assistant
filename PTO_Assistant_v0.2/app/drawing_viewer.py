"""Просмотр PDF-листа, масштабирование и ручное выделение областей."""
from pathlib import Path

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QBrush, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QTableWidget, QTableWidgetItem, QMessageBox, QGraphicsView,
    QGraphicsScene, QGraphicsRectItem, QHeaderView,
)

from . import database as db
from . import document_processing
from . import drawing_regions


class DrawingCanvas(QGraphicsView):
    """Полотно с масштабированием и выделением прямоугольника мышью."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setBackgroundBrush(QBrush(QColor("#39464B")))
        self._page_rect = QRectF()
        self._drag_origin = None
        self._selection_item = None
        self._selection = None

    def set_page(self, pixmap, saved_regions=(), geometry_candidates=()):
        self._scene.clear()
        self._selection_item = None
        self._selection = None
        self._drag_origin = None
        self._scene.addPixmap(pixmap)
        self._page_rect = QRectF(0, 0, pixmap.width(), pixmap.height())
        self._scene.setSceneRect(self._page_rect)
        # Временные геометрические кандидаты; в БД они не сохраняются.
        for candidate in geometry_candidates:
            bounds = candidate.get("bounds", {})
            try:
                x = float(bounds["x"]) * pixmap.width()
                y = float(bounds["y"]) * pixmap.height()
                width = float(bounds["width"]) * pixmap.width()
                height = float(bounds["height"]) * pixmap.height()
            except (KeyError, TypeError, ValueError):
                continue
            if width <= 0 or height <= 0:
                continue
            color = QColor("#F2C14E") if candidate.get("type") == "line" else QColor("#55A7E8")
            overlay = QGraphicsRectItem(QRectF(x, y, width, height))
            overlay.setPen(QPen(color, 2, Qt.PenStyle.DashLine))
            overlay.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            overlay.setZValue(3)
            self._scene.addItem(overlay)
        for region in saved_regions:
            rect = QRectF(
                region["x"] * pixmap.width(), region["y"] * pixmap.height(),
                region["width"] * pixmap.width(), region["height"] * pixmap.height(),
            )
            overlay = QGraphicsRectItem(rect)
            overlay.setPen(QPen(QColor("#159B75"), 3, Qt.PenStyle.DashLine))
            overlay.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            overlay.setZValue(2)
            self._scene.addItem(overlay)
        self.fit_page()

    def fit_page(self):
        if not self._page_rect.isEmpty():
            self.fitInView(self._page_rect, Qt.AspectRatioMode.KeepAspectRatio)

    def zoom(self, factor):
        self.scale(factor, factor)

    def selected_region(self):
        return dict(self._selection) if self._selection else None

    def clear_selection(self):
        if self._selection_item is not None:
            self._scene.removeItem(self._selection_item)
        self._selection_item = None
        self._selection = None
        self._drag_origin = None

    def _selection_rect(self, point):
        return QRectF(self._drag_origin, point).normalized().intersected(self._page_rect)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self._page_rect.isEmpty():
            point = self.mapToScene(event.position().toPoint())
            if self._page_rect.contains(point):
                self.clear_selection()
                self._drag_origin = point
                self._selection_item = self._scene.addRect(
                    QRectF(point, point), QPen(QColor("#E14D4D"), 3),
                    QBrush(Qt.BrushStyle.NoBrush),
                )
                self._selection_item.setZValue(5)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_origin is not None and self._selection_item is not None:
            self._selection_item.setRect(
                self._selection_rect(self.mapToScene(event.position().toPoint()))
            )
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_origin is not None:
            rect = self._selection_rect(self.mapToScene(event.position().toPoint()))
            if rect.width() >= 2 and rect.height() >= 2:
                self._selection = {
                    "x": rect.x() / self._page_rect.width(),
                    "y": rect.y() / self._page_rect.height(),
                    "width": rect.width() / self._page_rect.width(),
                    "height": rect.height() / self._page_rect.height(),
                }
            else:
                self.clear_selection()
            self._drag_origin = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.zoom(1.15 if delta > 0 else 1 / 1.15)
            event.accept()
            return
        super().wheelEvent(event)


class DrawingViewerDialog(QDialog):
    """Просмотрщик PDF с сохранением областей в координатах страницы."""

    def __init__(self, parent, document_id, initial_page=1):
        super().__init__(parent)
        self.document_id = int(document_id)
        self.pdf = None
        self.image = None
        self.page_index = 0
        self.geometry_result = None
        self.page_width = 0.0
        self.page_height = 0.0
        path = document_processing.verify_stored_document(self.document_id)
        extension = Path(path).suffix.lower()
        try:
            if extension == ".pdf":
                import pypdfium2 as pdfium
                self.pdf = pdfium.PdfDocument(str(path))
                self.page_count = len(self.pdf)
                if self.page_count < 1:
                    raise ValueError("PDF не содержит страниц.")
            elif extension in drawing_regions.DRAWING_IMAGE_FORMATS:
                from PIL import Image
                self.image = Image.open(path)
                self.page_count = int(getattr(self.image, "n_frames", 1))
                if self.page_count < 1:
                    raise ValueError("Изображение не содержит страниц или кадров.")
            else:
                raise ValueError(
                    "Просмотр доступен для PDF и растровых сканов "
                    "(PNG, JPG, TIFF, BMP). DWG пока не поддерживается."
                )
        except Exception:
            self._close_pdf()
            raise
        with db.connect() as con:
            row = con.execute(
                "SELECT original_name FROM documents WHERE id=?", (self.document_id,)
            ).fetchone()
        if isinstance(initial_page, bool) or not isinstance(initial_page, int) or not 1 <= initial_page <= self.page_count:
            self._close_pdf()
            raise ValueError(f"Номер страницы должен быть от 1 до {self.page_count}.")
        self.setWindowTitle("Просмотр чертежа — " + (row["original_name"] if row else "PDF"))
        self.resize(1180, 820)
        self._build_ui()
        self._load_page(initial_page - 1)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.previous_button = QPushButton("← Предыдущая")
        self.next_button = QPushButton("Следующая →")
        self.zoom_out_button = QPushButton("−")
        self.zoom_in_button = QPushButton("+")
        self.fit_button = QPushButton("Вписать лист")
        self.geometry_button = QPushButton("Анализ геометрии")
        self.page_label = QLabel()
        for widget in (self.previous_button, self.page_label, self.next_button,
                       self.zoom_out_button, self.zoom_in_button, self.fit_button,
                       self.geometry_button):
            toolbar.addWidget(widget)
        layout.addLayout(toolbar)
        self.canvas = DrawingCanvas(self)
        layout.addWidget(self.canvas, 1)
        self.selection_label = QLabel(
            "Выдели область: зажми левую кнопку мыши и протяни прямоугольник."
        )
        self.selection_label.setWordWrap(True)
        layout.addWidget(self.selection_label)
        self.geometry_label = QLabel(
            "Геометрический анализ не выполнялся. Результаты будут только кандидатами для проверки."
        )
        self.geometry_label.setWordWrap(True)
        layout.addWidget(self.geometry_label)
        save_row = QHBoxLayout()
        self.region_label = QLineEdit()
        self.region_label.setPlaceholderText("Название области (необязательно)")
        self.save_button = QPushButton("Сохранить выделенную область")
        save_row.addWidget(self.region_label, 1)
        save_row.addWidget(self.save_button)
        layout.addLayout(save_row)
        self.regions_table = QTableWidget(0, 5)
        self.regions_table.setHorizontalHeaderLabels(
            ["ID", "Страница", "Название", "X / Y", "Ширина / высота"]
        )
        self.regions_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.regions_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.regions_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.regions_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.regions_table.setMaximumHeight(185)
        layout.addWidget(self.regions_table)
        bottom = QHBoxLayout()
        self.delete_button = QPushButton("Удалить выбранную область")
        self.close_button = QPushButton("Закрыть")
        bottom.addWidget(self.delete_button)
        bottom.addStretch(1)
        bottom.addWidget(self.close_button)
        layout.addLayout(bottom)
        self.previous_button.clicked.connect(lambda: self._load_page(self.page_index - 1))
        self.next_button.clicked.connect(lambda: self._load_page(self.page_index + 1))
        self.zoom_out_button.clicked.connect(lambda: self.canvas.zoom(1 / 1.25))
        self.zoom_in_button.clicked.connect(lambda: self.canvas.zoom(1.25))
        self.fit_button.clicked.connect(self.canvas.fit_page)
        self.geometry_button.clicked.connect(self.analyze_current_page)
        self.save_button.clicked.connect(self.save_region)
        self.delete_button.clicked.connect(self.delete_region)
        self.close_button.clicked.connect(self.close)
        self.regions_table.itemSelectionChanged.connect(self._region_selected)
        self._refresh_regions_table()

    def _render_page(self, index):
        if self.pdf is not None:
            page = self.pdf[index]
            width, height = page.get_size()
            if width <= 0 or height <= 0:
                raise ValueError("У страницы PDF некорректные размеры.")
            scale = min(1.5, 2400.0 / max(width, height))
            bitmap = page.render(scale=scale)
            with bitmap.to_pil() as source_image:
                rgba = source_image.convert("RGBA")
                try:
                    raw = rgba.tobytes("raw", "RGBA")
                    qimage = QImage(
                        raw, rgba.width, rgba.height, rgba.width * 4,
                        QImage.Format.Format_RGBA8888,
                    ).copy()
                finally:
                    rgba.close()
        else:
            if self.image is None:
                raise ValueError("Источник изображения закрыт.")
            self.image.seek(index)
            with self.image.copy() as source_image:
                rgba = source_image.convert("RGBA")
                width, height = rgba.size
                try:
                    raw = rgba.tobytes("raw", "RGBA")
                    qimage = QImage(
                        raw, width, height, width * 4,
                        QImage.Format.Format_RGBA8888,
                    ).copy()
                finally:
                    rgba.close()
        return QPixmap.fromImage(qimage), float(width), float(height)

    def _load_page(self, index):
        if index < 0 or index >= self.page_count:
            return
        try:
            pixmap, self.page_width, self.page_height = self._render_page(index)
            self.page_index = index
            saved = drawing_regions.list_regions(self.document_id, index + 1)
            self.geometry_result = None
            self.canvas.set_page(pixmap, saved)
            self.geometry_label.setText(
                "Геометрический анализ не выполнялся. Результаты будут только кандидатами для проверки."
            )
            self.page_label.setText(f"Страница {index + 1} из {self.page_count}")
            self.previous_button.setEnabled(index > 0)
            self.next_button.setEnabled(index + 1 < self.page_count)
            self.selection_label.setText(
                "Выдели область: зажми левую кнопку мыши и протяни прямоугольник."
            )
            self._refresh_regions_table()
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка отображения страницы", str(exc))

    def _render_page_for_analysis(self, index):
        """Возвращает копию листа PIL, не изменяя исходный документ."""
        if self.pdf is not None:
            page = self.pdf[index]
            width, height = page.get_size()
            if width <= 0 or height <= 0:
                raise ValueError("У страницы PDF некорректные размеры.")
            scale = min(1.5, 2400.0 / max(width, height))
            bitmap = page.render(scale=scale)
            with bitmap.to_pil() as source_image:
                return source_image.copy()
        if self.image is None:
            raise ValueError("Источник изображения закрыт.")
        self.image.seek(index)
        return self.image.copy()

    def analyze_current_page(self):
        """Запускает локальный анализ и показывает неподтверждённые кандидаты."""
        self.geometry_button.setEnabled(False)
        self.geometry_button.setText("Анализирую…")
        try:
            from .drawing_geometry import analyze_drawing_image
            with self._render_page_for_analysis(self.page_index) as source_image:
                result = analyze_drawing_image(source_image)
            self.geometry_result = result
            pixmap, self.page_width, self.page_height = self._render_page(self.page_index)
            saved = drawing_regions.list_regions(self.document_id, self.page_index + 1)
            candidates = result["lines"] + result["rectangular_contours"]
            self.canvas.set_page(pixmap, saved, candidates)
            self.geometry_label.setText(
                f"Найдено кандидатов: линий — {len(result['lines'])}, "
                f"четырёхугольных контуров — {len(result['rectangular_contours'])}. "
                "Жёлтый пунктир — линии, синий — контуры. Это не распознанные конструкции; "
                "проверь вручную. Ничего не подтверждается и не сохраняется автоматически."
            )
        except Exception as exc:
            self.geometry_result = None
            QMessageBox.warning(self, "Ошибка геометрического анализа", str(exc))
        finally:
            self.geometry_button.setEnabled(True)
            self.geometry_button.setText("Анализ геометрии")

    def _refresh_regions_table(self):
        rows = drawing_regions.list_regions(self.document_id)
        self.regions_table.setRowCount(len(rows))
        for index, region in enumerate(rows):
            values = [
                str(region["id"]), str(region["page_number"]),
                region["label"] or "—",
                f'{region["x"]:.4f} / {region["y"]:.4f}',
                f'{region["width"]:.4f} / {region["height"]:.4f}',
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, region["id"])
                self.regions_table.setItem(index, column, item)
        self.regions_table.resizeColumnsToContents()

    def _region_selected(self):
        row = self.regions_table.currentRow()
        if row < 0:
            return
        item = self.regions_table.item(row, 0)
        region_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        region = next(
            (item for item in drawing_regions.list_regions(self.document_id)
             if item["id"] == region_id), None
        )
        if region and region["page_number"] != self.page_index + 1:
            self._load_page(region["page_number"] - 1)

    def save_region(self):
        selection = self.canvas.selected_region()
        if not selection:
            QMessageBox.information(self, "Выделение области", "Сначала выдели прямоугольную область на чертеже.")
            return
        try:
            region_id = drawing_regions.add_region(
                self.document_id, self.page_index + 1,
                selection["x"], selection["y"], selection["width"], selection["height"],
                self.page_width, self.page_height, self.region_label.text(),
            )
            self.canvas.clear_selection()
            self.region_label.clear()
            self.selection_label.setText(
                f"Область сохранена (запись №{region_id}). Координаты привязаны к размеру страницы PDF."
            )
            self._load_page(self.page_index)
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось сохранить область", str(exc))

    def delete_region(self):
        row = self.regions_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Удаление области", "Выбери область в таблице.")
            return
        item = self.regions_table.item(row, 0)
        region_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not region_id:
            return
        answer = QMessageBox.question(
            self, "Удалить область?",
            "Запись области будет удалена. Исходный PDF не изменится.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            drawing_regions.delete_region(region_id, self.document_id)
            self._load_page(self.page_index)

    def _close_pdf(self):
        if self.pdf is not None:
            try:
                self.pdf.close()
            except Exception:
                pass
            self.pdf = None
        if self.image is not None:
            try:
                self.image.close()
            except Exception:
                pass
            self.image = None

    def closeEvent(self, event):
        self._close_pdf()
        super().closeEvent(event)
