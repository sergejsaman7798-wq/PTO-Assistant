import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QGraphicsRectItem
from PySide6.QtGui import QPixmap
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


if __name__ == "__main__":
    unittest.main()
