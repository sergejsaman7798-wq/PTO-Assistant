import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QGraphicsRectItem, QGraphicsPolygonItem
from PySide6.QtGui import QPixmap
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from app.drawing_viewer import DrawingCanvas


class DrawingCanvasGeometryOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.canvas = DrawingCanvas()
        self.pixmap = QPixmap(1000, 800)

    def test_geometry_candidates_are_drawn_over_page(self):
        candidates = [
            {"type": "line", "bounds": {"x": .1, "y": .2, "width": .7, "height": .01}},
            {"type": "rectangular_contour", "bounds": {"x": .3, "y": .4, "width": .2, "height": .15}},
        ]
        self.canvas.set_page(self.pixmap, geometry_candidates=candidates)
        overlays = [item for item in self.canvas.scene().items() if isinstance(item, QGraphicsRectItem)]
        self.assertEqual(len(overlays), 2)
        colors = {item.pen().color().name() for item in overlays}
        self.assertEqual(colors, {"#f2c14e", "#55a7e8"})

    def test_saved_regions_and_candidates_remain_separate_overlays(self):
        saved = [{"x": .05, "y": .05, "width": .1, "height": .1}]
        candidates = [{"type": "line", "bounds": {"x": .2, "y": .3, "width": .5, "height": .01}}]
        self.canvas.set_page(self.pixmap, saved, candidates)
        overlays = [item for item in self.canvas.scene().items() if isinstance(item, QGraphicsRectItem)]
        self.assertEqual(len(overlays), 2)
        colors = {item.pen().color().name() for item in overlays}
        self.assertEqual(colors, {"#159b75", "#f2c14e"})

    def test_invalid_or_empty_candidates_are_ignored(self):
        candidates = [
            {"type": "line", "bounds": {"x": .1, "y": .1, "width": 0, "height": .01}},
            {"type": "line", "bounds": {"x": .1, "y": .1}},
            {"type": "rectangular_contour", "bounds": {"x": .2, "y": .2, "width": .1, "height": .1}},
        ]
        self.canvas.set_page(self.pixmap, geometry_candidates=candidates)
        overlays = [item for item in self.canvas.scene().items() if isinstance(item, QGraphicsRectItem)]
        self.assertEqual(len(overlays), 1)
        self.assertEqual(overlays[0].pen().color().name(), "#55a7e8")

    def test_polygon_selection_closes_and_uses_normalized_coordinates(self):
        self.canvas.set_page(self.pixmap)
        self.canvas.set_mode("polygon")
        self.canvas._points = [QPointF(100, 100), QPointF(800, 120), QPointF(700, 600), QPointF(120, 650)]
        ok, message = self.canvas.finish_polygon()
        self.assertTrue(ok, message)
        selected = self.canvas.selected_region()
        self.assertEqual(selected["geometry_type"], "polygon")
        self.assertEqual(len(selected["points"]), 4)
        self.assertAlmostEqual(selected["points"][0][0], .1)
        self.assertIn("замк", message.lower())

    def test_polygon_rejects_self_intersection_and_keeps_editable_points(self):
        self.canvas.set_page(self.pixmap)
        self.canvas.set_mode("polygon")
        self.canvas._points = [QPointF(100, 100), QPointF(800, 600), QPointF(100, 600), QPointF(800, 100)]
        ok, message = self.canvas.finish_polygon()
        self.assertFalse(ok)
        self.assertIn("пересекает", message.lower())
        self.assertIsNone(self.canvas.selected_region())
        self.assertEqual(len(self.canvas._points), 4)

    def test_add_vertex_requires_existing_segment_and_does_not_duplicate_single_point(self):
        self.canvas.set_page(self.pixmap)
        self.canvas.set_mode("polygon")
        self.canvas._points = [QPointF(120, 140)]
        self.assertFalse(self.canvas.add_vertex())
        self.assertEqual(len(self.canvas._points), 1)
        self.assertEqual((self.canvas._points[0].x(), self.canvas._points[0].y()), (120, 140))
        self.assertEqual(self.canvas._undo, [])

    def test_polygon_vertex_undo_and_redo(self):
        self.canvas.set_page(self.pixmap)
        self.canvas.set_mode("polygon")
        self.canvas._points = [QPointF(100, 100), QPointF(800, 100), QPointF(800, 600), QPointF(100, 600)]
        self.canvas._selected_vertex = 1
        self.assertTrue(self.canvas.add_vertex())
        self.assertEqual(len(self.canvas._points), 5)
        self.canvas.undo()
        self.assertEqual(len(self.canvas._points), 4)
        self.canvas.redo()
        self.assertEqual(len(self.canvas._points), 5)

    def test_polygon_vertex_can_be_dragged_with_mouse(self):
        self.canvas.resize(1000, 800)
        self.canvas.set_page(self.pixmap)
        self.canvas.resetTransform()
        self.canvas.set_mode("polygon")
        self.canvas._points = [
            QPointF(100, 100), QPointF(800, 100),
            QPointF(800, 600), QPointF(100, 600),
        ]
        self.canvas._draw_selection()
        self.canvas.show()
        self.app.processEvents()

        start = self.canvas.mapFromScene(QPointF(800, 100))
        finish = self.canvas.mapFromScene(QPointF(700, 180))
        QTest.mousePress(self.canvas.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(self.canvas.viewport(), finish, 50)
        QTest.mouseRelease(self.canvas.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, finish)
        self.app.processEvents()

        moved = self.canvas._points[1]
        self.assertAlmostEqual(moved.x(), 700, delta=2)
        self.assertAlmostEqual(moved.y(), 180, delta=2)
        self.assertIsNone(self.canvas.selected_region())

    def test_invalid_freehand_contour_can_be_switched_to_polygon_editing(self):
        self.canvas.set_page(self.pixmap)
        self.canvas.set_mode("freehand")
        invalid_points = [
            QPointF(100, 100), QPointF(800, 600),
            QPointF(100, 600), QPointF(800, 100),
        ]
        self.canvas._points = list(invalid_points)
        self.canvas._selection = None

        self.canvas.set_mode("polygon")

        self.assertEqual(self.canvas.mode(), "polygon")
        self.assertEqual(self.canvas._points, invalid_points)
        self.assertIsNone(self.canvas.selected_region())
        self.assertTrue(self.canvas.add_vertex())
        self.assertEqual(len(self.canvas._points), 5)
        self.assertIsNone(self.canvas.selected_region())

    def test_freehand_contour_supports_undo_and_redo(self):
        self.canvas.resize(1000, 800)
        self.canvas.set_page(self.pixmap)
        self.canvas.resetTransform()
        self.canvas.set_mode("freehand")
        self.canvas.show()
        self.app.processEvents()

        points = [
            QPointF(100, 100), QPointF(800, 100),
            QPointF(800, 600), QPointF(100, 600),
        ]
        start = self.canvas.mapFromScene(points[0])
        QTest.mousePress(
            self.canvas.viewport(), Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier, start,
        )
        for point in points[1:]:
            QTest.mouseMove(self.canvas.viewport(), self.canvas.mapFromScene(point), 20)
        QTest.mouseRelease(
            self.canvas.viewport(), Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier, self.canvas.mapFromScene(points[-1]),
        )
        self.app.processEvents()

        selected = self.canvas.selected_region()
        self.assertIsNotNone(selected)
        self.assertEqual(selected["geometry_type"], "polygon")
        self.assertGreaterEqual(len(selected["points"]), 3)

        self.canvas.undo()
        self.assertIsNone(self.canvas.selected_region())
        self.assertEqual(self.canvas._points, [])

        self.canvas.redo()
        restored = self.canvas.selected_region()
        self.assertIsNotNone(restored)
        self.assertEqual(restored["geometry_type"], "polygon")
        self.assertEqual(restored["points"], selected["points"])

    def test_cancel_selection_clears_open_and_completed_contours(self):
        self.canvas.set_page(self.pixmap)
        self.canvas.set_mode("polygon")
        self.canvas._points = [
            QPointF(100, 100), QPointF(800, 100), QPointF(800, 600),
        ]
        ok, message = self.canvas.finish_polygon()
        self.assertTrue(ok, message)
        self.assertIsNotNone(self.canvas.selected_region())

        self.canvas.cancel_selection()

        self.assertIsNone(self.canvas.selected_region())
        self.assertEqual(self.canvas._points, [])
        self.assertEqual(self.canvas._undo, [])
        self.assertEqual(self.canvas._redo, [])

    def test_page_change_discards_temporary_selection_and_candidates(self):
        self.canvas.set_page(
            self.pixmap,
            geometry_candidates=[
                {"type": "line", "bounds": {"x": .1, "y": .2, "width": .7, "height": .01}},
            ],
        )
        self.canvas.set_mode("polygon")
        self.canvas._points = [
            QPointF(100, 100), QPointF(800, 100), QPointF(800, 600),
        ]
        ok, message = self.canvas.finish_polygon()
        self.assertTrue(ok, message)

        second_page = QPixmap(1200, 900)
        saved = [{
            "geometry_type": "polygon",
            "points": [(0.1, 0.1), (0.8, 0.1), (0.7, 0.7), (0.1, 0.8)],
            "x": .1, "y": .1, "width": .7, "height": .7,
        }]
        self.canvas.set_page(second_page, saved_regions=saved)

        self.assertIsNone(self.canvas.selected_region())
        self.assertEqual(self.canvas._points, [])
        polygons = [
            item for item in self.canvas.scene().items()
            if isinstance(item, QGraphicsPolygonItem)
        ]
        rectangles = [
            item for item in self.canvas.scene().items()
            if isinstance(item, QGraphicsRectItem)
        ]
        self.assertEqual(len(polygons), 1)
        self.assertEqual(len(rectangles), 0)
        restored = polygons[0].polygon()
        self.assertAlmostEqual(restored.at(0).x(), 120, places=5)
        self.assertAlmostEqual(restored.at(0).y(), 90, places=5)

    def test_saved_polygon_is_rendered_as_polygon_overlay(self):
        saved = [{"geometry_type": "polygon", "points": [(0.1, 0.1), (0.8, 0.1), (0.7, 0.7), (0.1, 0.8)],
                  "x": .1, "y": .1, "width": .7, "height": .7}]
        self.canvas.set_page(self.pixmap, saved)
        overlays = [item for item in self.canvas.scene().items() if isinstance(item, QGraphicsPolygonItem)]
        self.assertEqual(len(overlays), 1)
        self.assertEqual(overlays[0].pen().color().name(), "#159b75")


class DrawingCanvasPersistenceIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import tempfile
        from app import database as db
        self.db = db
        self.temp = tempfile.TemporaryDirectory()
        self.old_paths = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = Path(self.temp.name) / "data"
        db.FILES_DIR = db.APP_DIR / "files"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.init_db()
        project_id = db.add_project("Интеграционная проверка контуров")
        drawing_path = db.FILES_DIR / "drawing.pdf"
        drawing_path.parent.mkdir(parents=True, exist_ok=True)
        drawing_path.write_bytes(b"PDF fixture")
        self.document_id = db.add_document(
            project_id, "drawing.pdf", drawing_path,
            file_extension=".pdf", file_size=drawing_path.stat().st_size,
        )
        from app import drawing_regions
        self.drawing_regions = drawing_regions

    def tearDown(self):
        self.db.APP_DIR, self.db.FILES_DIR, self.db.DB_PATH = self.old_paths
        self.temp.cleanup()

    def test_polygon_survives_database_reload_and_canvas_recreation(self):
        expected = [(0.12, 0.15), (0.82, 0.18), (0.74, 0.76), (0.16, 0.84)]
        self.drawing_regions.add_polygon_region(
            self.document_id, 1, expected, 1000, 800, "Контур опоры"
        )
        self.drawing_regions.add_region(
            self.document_id, 1, 0.2, 0.2, 0.1, 0.1, 1000, 800, "Старый прямоугольник"
        )

        # Читаем данные заново из SQLite — это имитирует повторное открытие проекта.
        saved = self.drawing_regions.list_regions(self.document_id, 1)
        polygon_row = next(row for row in saved if row["geometry_type"] == "polygon")
        self.assertEqual(len(polygon_row["points"]), len(expected))
        for actual, wanted in zip(polygon_row["points"], expected):
            self.assertAlmostEqual(actual[0], wanted[0], places=7)
            self.assertAlmostEqual(actual[1], wanted[1], places=7)

        first_canvas = DrawingCanvas()
        first_canvas.set_page(QPixmap(1000, 800), saved)
        polygon_items = [
            item for item in first_canvas.scene().items()
            if isinstance(item, QGraphicsPolygonItem)
        ]
        self.assertEqual(len(polygon_items), 1)
        first_polygon = polygon_items[0].polygon()
        self.assertEqual(first_polygon.count(), len(expected))
        self.assertAlmostEqual(first_polygon.at(0).x(), expected[0][0] * 1000, places=5)
        self.assertAlmostEqual(first_polygon.at(0).y(), expected[0][1] * 800, places=5)

        # Масштабирование меняет только вид, а не сохранённые координаты сцены.
        first_canvas.zoom(1.75)
        first_canvas.fit_page()
        self.assertAlmostEqual(first_polygon.at(0).x(), expected[0][0] * 1000, places=5)
        self.assertAlmostEqual(first_polygon.at(0).y(), expected[0][1] * 800, places=5)

        # Повторно создаём полотно и передаём снова прочитанные из БД области.
        reopened_canvas = DrawingCanvas()
        reopened_canvas.set_page(QPixmap(1000, 800), saved)
        restored = [
            item for item in reopened_canvas.scene().items()
            if isinstance(item, QGraphicsPolygonItem)
        ]
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0].polygon().count(), len(expected))
        self.assertAlmostEqual(restored[0].polygon().at(2).x(), expected[2][0] * 1000, places=5)
        self.assertAlmostEqual(restored[0].polygon().at(2).y(), expected[2][1] * 800, places=5)




if __name__ == "__main__":
    unittest.main()
