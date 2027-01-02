"""Просмотр PDF-листа, масштабирование и ручное выделение областей."""
from pathlib import Path

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QColor, QBrush, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QTableWidget, QTableWidgetItem, QMessageBox, QGraphicsView,
    QGraphicsScene, QGraphicsRectItem, QGraphicsPolygonItem, QGraphicsEllipseItem, QHeaderView,
)

from . import database as db
from . import document_processing
from . import drawing_regions


class DrawingCanvas(QGraphicsView):
    """Полотно чертежа: прямоугольник, многоугольник и свободный контур."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setBackgroundBrush(QBrush(QColor("#39464B")))
        self._page_rect = QRectF()
        self._mode = "rectangle"
        self._selection = None
        self._drag_origin = None
        self._freehand_points = []
        self._points = []
        self._selected_vertex = None
        self._undo = []
        self._redo = []
        self._selection_items = []

    def set_page(self, pixmap, saved_regions=(), geometry_candidates=()):
        self._scene.clear()
        self._selection_items = []
        self._selection = None
        self._points = []
        self._undo, self._redo = [], []
        self._drag_origin = None
        self._scene.addPixmap(pixmap)
        self._page_rect = QRectF(0, 0, pixmap.width(), pixmap.height())
        self._scene.setSceneRect(self._page_rect)
        for candidate in geometry_candidates:
            bounds = candidate.get("bounds", {})
            try:
                x, y = float(bounds["x"]) * pixmap.width(), float(bounds["y"]) * pixmap.height()
                width, height = float(bounds["width"]) * pixmap.width(), float(bounds["height"]) * pixmap.height()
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
            if region.get("geometry_type") == "polygon" and region.get("points"):
                poly = QPolygonF([QPointF(x * pixmap.width(), y * pixmap.height()) for x, y in region["points"]])
                overlay = QGraphicsPolygonItem(poly)
                overlay.setPen(QPen(QColor("#159B75"), 3, Qt.PenStyle.DashLine))
                overlay.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            else:
                rect = QRectF(region["x"] * pixmap.width(), region["y"] * pixmap.height(),
                              region["width"] * pixmap.width(), region["height"] * pixmap.height())
                overlay = QGraphicsRectItem(rect)
                overlay.setPen(QPen(QColor("#159B75"), 3, Qt.PenStyle.DashLine))
                overlay.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            overlay.setZValue(2)
            self._scene.addItem(overlay)
        self.fit_page()

    def set_mode(self, mode):
        if mode not in ("rectangle", "polygon", "freehand"):
            raise ValueError("Неизвестный режим выделения.")
        # Если свободный контур не прошёл проверку, разрешаем перейти к
        # режиму многоугольника и исправить его вершины, не теряя набросок.
        if mode == "polygon" and self._mode == "freehand" and self._points and not self._selection:
            self._mode = mode
            self._selected_vertex = None
            self._drag_origin = None
            self._draw_selection()
            return
        self.cancel_selection()
        self._mode = mode

    def mode(self):
        return self._mode

    def fit_page(self):
        if not self._page_rect.isEmpty():
            self.fitInView(self._page_rect, Qt.AspectRatioMode.KeepAspectRatio)

    def zoom(self, factor):
        self.scale(factor, factor)

    def _norm(self, point):
        return (max(0.0, min(1.0, point.x() / self._page_rect.width())),
                max(0.0, min(1.0, point.y() / self._page_rect.height())))

    def _snapshot(self):
        self._undo.append((list(self._points), dict(self._selection) if self._selection else None))
        self._redo.clear()

    def undo(self):
        if not self._undo:
            return
        self._redo.append((list(self._points), dict(self._selection) if self._selection else None))
        self._points, self._selection = self._undo.pop()
        self._selected_vertex = None
        self._draw_selection()

    def redo(self):
        if not self._redo:
            return
        self._undo.append((list(self._points), dict(self._selection) if self._selection else None))
        self._points, self._selection = self._redo.pop()
        self._selected_vertex = None
        self._draw_selection()

    def cancel_selection(self):
        for item in self._selection_items:
            self._scene.removeItem(item)
        self._selection_items = []
        self._points, self._selection = [], None
        self._drag_origin = None
        self._freehand_points = []
        self._selected_vertex = None
        self._undo, self._redo = [], []

    def clear_selection(self):
        self.cancel_selection()

    def _draw_selection(self, preview=False):
        for item in self._selection_items:
            self._scene.removeItem(item)
        self._selection_items = []
        if self._selection and self._selection.get("geometry_type") == "rectangle":
            rect = self._selection
            item = self._scene.addRect(QRectF(rect["x"] * self._page_rect.width(),
                rect["y"] * self._page_rect.height(), rect["width"] * self._page_rect.width(),
                rect["height"] * self._page_rect.height()), QPen(QColor("#E14D4D"), 3),
                QBrush(Qt.BrushStyle.NoBrush))
            self._selection_items.append(item)
        points = self._points
        if len(points) >= 2:
            qpoints = [QPointF(p.x(), p.y()) for p in points]
            if len(points) >= 3:
                item = self._scene.addPolygon(QPolygonF(qpoints),
                    QPen(QColor("#E14D4D"), 3), QBrush(Qt.BrushStyle.NoBrush))
            else:
                from PySide6.QtGui import QPainterPath
                path = QPainterPath(qpoints[0])
                for qpoint in qpoints[1:]:
                    path.lineTo(qpoint)
                item = self._scene.addPath(path, QPen(QColor("#E14D4D"), 3))
            self._selection_items.append(item)
        for i, point in enumerate(points):
            handle = self._scene.addEllipse(QRectF(point.x()-5, point.y()-5, 10, 10),
                QPen(QColor("#FFFFFF"), 1), QBrush(QColor("#E14D4D")))
            handle.setZValue(7)
            self._selection_items.append(handle)

    def _finish_polygon(self):
        if len(self._points) < 3:
            return False, "Для замкнутой области нужны минимум три вершины."
        try:
            from .drawing_regions import validate_polygon
            normalized = [self._norm(p) for p in self._points]
            normalized = validate_polygon(normalized)
        except ValueError as exc:
            return False, str(exc)
        self._selection = {"geometry_type": "polygon", "points": normalized}
        self._draw_selection()
        return True, "Контур замкнут автоматически: последняя вершина соединена с первой."

    def finish_polygon(self):
        return self._finish_polygon()

    def add_vertex(self):
        # Новую вершину можно вставить только на существующий отрезок.
        # При одной точке отрезка ещё нет — не создаём дубликат координат.
        if len(self._points) < 2:
            return False
        self._snapshot()
        index = self._selected_vertex if self._selected_vertex is not None else len(self._points)-1
        next_index = (index + 1) % len(self._points)
        a, b = self._points[index], self._points[next_index]
        self._points.insert(next_index, QPointF((a.x()+b.x())/2, (a.y()+b.y())/2))
        self._selected_vertex = next_index
        self._selection = None
        self._draw_selection()
        return True

    def remove_vertex(self):
        if self._selected_vertex is None or len(self._points) <= 3:
            return False
        self._snapshot()
        self._points.pop(self._selected_vertex)
        self._selected_vertex = None
        self._selection = None
        self._draw_selection()
        return True

    def selected_region(self):
        if self._selection:
            return dict(self._selection)
        return None

    def _nearest_vertex(self, point, radius=12):
        for i, vertex in enumerate(self._points):
            if (vertex - point).manhattanLength() <= radius:
                return i
        return None

    def _simplify(self, points, tolerance=2.5):
        if len(points) <= 3:
            return points
        # Удаляем почти коллинеарные промежуточные точки, сохраняя крайние.
        result = [points[0]]
        for i in range(1, len(points)-1):
            a, b, c = result[-1], points[i], points[i+1]
            cross = abs((b.x()-a.x())*(c.y()-a.y())-(b.y()-a.y())*(c.x()-a.x()))
            span = max(1.0, ((c.x()-a.x())**2+(c.y()-a.y())**2)**0.5)
            if cross / span > tolerance:
                result.append(b)
        result.append(points[-1])
        return result

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self._page_rect.isEmpty():
            point = self.mapToScene(event.position().toPoint())
            if not self._page_rect.contains(point):
                return super().mousePressEvent(event)
            if self._mode == "rectangle":
                self.cancel_selection()
                self._drag_origin = point
            elif self._mode == "polygon":
                nearest = self._nearest_vertex(point)
                if nearest is not None:
                    self._snapshot()
                    self._selected_vertex = nearest
                    self._drag_origin = point
                else:
                    self._snapshot()
                    self._points.append(point)
                    self._selection = None
                    self._draw_selection()
            elif self._mode == "freehand":
                # Сохраняем предыдущее состояние в истории: свободный контур
                # тоже должен поддерживать отмену и повтор, как многоугольник.
                self._snapshot()
                for item in self._selection_items:
                    self._scene.removeItem(item)
                self._selection_items = []
                self._points = []
                self._selection = None
                self._selected_vertex = None
                self._freehand_points = [point]
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        point = self.mapToScene(event.position().toPoint())
        if self._mode == "rectangle" and self._drag_origin is not None:
            rect = QRectF(self._drag_origin, point).normalized().intersected(self._page_rect)
            self._selection = {"geometry_type":"rectangle","x":rect.x()/self._page_rect.width(),
                "y":rect.y()/self._page_rect.height(),"width":rect.width()/self._page_rect.width(),
                "height":rect.height()/self._page_rect.height()}
            self._draw_selection()
            event.accept()
            return
        if self._mode == "polygon" and self._selected_vertex is not None and self._drag_origin is not None:
            bounded = QPointF(max(0,min(self._page_rect.width(),point.x())),
                              max(0,min(self._page_rect.height(),point.y())))
            self._points[self._selected_vertex] = bounded
            self._selection = None
            self._draw_selection()
            event.accept()
            return
        if self._mode == "freehand" and self._freehand_points:
            if self._page_rect.contains(point):
                self._freehand_points.append(point)
                self._points = self._simplify(self._freehand_points)
                self._draw_selection()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._mode == "rectangle" and self._drag_origin is not None:
                point = self.mapToScene(event.position().toPoint())
                rect = QRectF(self._drag_origin, point).normalized().intersected(self._page_rect)
                if rect.width() >= 2 and rect.height() >= 2:
                    self._selection = {"geometry_type":"rectangle","x":rect.x()/self._page_rect.width(),
                        "y":rect.y()/self._page_rect.height(),"width":rect.width()/self._page_rect.width(),
                        "height":rect.height()/self._page_rect.height()}
                else:
                    self._selection = None
                self._drag_origin = None
                self._draw_selection()
                event.accept()
                return
            if self._mode == "polygon" and self._selected_vertex is not None:
                self._drag_origin = None
                self._draw_selection()
                event.accept()
                return
            if self._mode == "freehand" and self._freehand_points:
                self._points = self._simplify(self._freehand_points)
                self._freehand_points = []
                self._draw_selection()
                ok, _ = self._finish_polygon()
                if not ok:
                    self._selection = None
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self._mode == "polygon":
            ok, _ = self._finish_polygon()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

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
        tools_row = QHBoxLayout()
        self.rectangle_mode_button = QPushButton("Прямоугольник")
        self.polygon_mode_button = QPushButton("Многоугольник")
        self.freehand_mode_button = QPushButton("Свободный контур")
        self.finish_polygon_button = QPushButton("Замкнуть контур")
        self.add_vertex_button = QPushButton("+ Вершина")
        self.remove_vertex_button = QPushButton("− Вершина")
        self.undo_button = QPushButton("Отменить")
        self.redo_button = QPushButton("Повторить")
        self.cancel_selection_button = QPushButton("Сбросить")
        for button in (self.rectangle_mode_button, self.polygon_mode_button,
                       self.freehand_mode_button, self.finish_polygon_button,
                       self.add_vertex_button, self.remove_vertex_button,
                       self.undo_button, self.redo_button, self.cancel_selection_button):
            tools_row.addWidget(button)
        layout.addLayout(tools_row)
        self.selection_label = QLabel(
            "Прямоугольник: протяни мышью. Для сложной области выбери многоугольник или свободный контур."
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
        self.rectangle_mode_button.clicked.connect(lambda: self._set_selection_mode("rectangle"))
        self.polygon_mode_button.clicked.connect(lambda: self._set_selection_mode("polygon"))
        self.freehand_mode_button.clicked.connect(lambda: self._set_selection_mode("freehand"))
        self.finish_polygon_button.clicked.connect(self._finish_polygon)
        self.add_vertex_button.clicked.connect(self._add_vertex)
        self.remove_vertex_button.clicked.connect(self._remove_vertex)
        self.undo_button.clicked.connect(self.canvas.undo)
        self.redo_button.clicked.connect(self.canvas.redo)
        self.cancel_selection_button.clicked.connect(self._cancel_selection)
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
                "Прямоугольник: протяни мышью. Многоугольник: ставь вершины щелчками и замкни контур кнопкой или двойным щелчком. Свободный контур: обведи область мышью."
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

    def _set_selection_mode(self, mode):
        self.canvas.set_mode(mode)
        labels = {
            "rectangle": "Прямоугольник: протяни мышью.",
            "polygon": "Многоугольник: ставь вершины щелчками; последний сегмент замкнётся на первую вершину.",
            "freehand": "Свободный контур: зажми левую кнопку и обведи область. Контур замкнётся автоматически.",
        }
        self.selection_label.setText(labels[mode])

    def _finish_polygon(self):
        ok, message = self.canvas.finish_polygon()
        self.selection_label.setText(message)
        if not ok:
            QMessageBox.warning(self, "Контур не завершён", message)

    def _add_vertex(self):
        if not self.canvas.add_vertex():
            QMessageBox.information(self, "Вершины", "Сначала создай контур из нескольких точек.")

    def _remove_vertex(self):
        if not self.canvas.remove_vertex():
            QMessageBox.information(self, "Вершины", "Выбери вершину перетаскиванием; удалить можно, если останется минимум три.")

    def _cancel_selection(self):
        self.canvas.cancel_selection()
        self.selection_label.setText("Текущее выделение сброшено.")

    def save_region(self):
        selection = self.canvas.selected_region()
        if not selection:
            QMessageBox.information(self, "Выделение области", "Сначала создай и заверши область на чертеже.")
            return
        try:
            if selection.get("geometry_type") == "polygon":
                region_id = drawing_regions.add_polygon_region(
                    self.document_id, self.page_index + 1, selection["points"],
                    self.page_width, self.page_height, self.region_label.text(),
                )
            else:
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
