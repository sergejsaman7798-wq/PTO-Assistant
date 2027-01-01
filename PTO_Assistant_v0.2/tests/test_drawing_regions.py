import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import database as db
from app import drawing_regions


class DrawingRegionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = (db.APP_DIR, db.FILES_DIR, db.DB_PATH)
        db.APP_DIR = Path(self.temp.name) / "data"
        db.FILES_DIR = db.APP_DIR / "files"
        db.DB_PATH = db.APP_DIR / "test.sqlite3"
        db.init_db()
        self.project_id = db.add_project("Объект для областей чертежа")
        self.pdf_path = db.FILES_DIR / "drawing.pdf"
        self.pdf_path.parent.mkdir(parents=True, exist_ok=True)
        self.pdf_path.write_bytes(b"PDF fixture")
        self.document_id = db.add_document(
            self.project_id, "drawing.pdf", self.pdf_path,
            file_extension=".pdf", file_size=self.pdf_path.stat().st_size,
        )
        self.dwg_path = db.FILES_DIR / "drawing.dwg"
        self.dwg_path.write_bytes(b"DWG fixture")
        self.dwg_id = db.add_document(
            self.project_id, "drawing.dwg", self.dwg_path,
            file_extension=".dwg", file_size=self.dwg_path.stat().st_size,
        )

    def tearDown(self):
        db.APP_DIR, db.FILES_DIR, db.DB_PATH = self.old
        self.temp.cleanup()

    def test_saves_normalized_regions_and_lists_by_page(self):
        first = drawing_regions.add_region(
            self.document_id, 2, .1, .2, .3, .4, 841, 594, "Фундамент Фм-2"
        )
        drawing_regions.add_region(
            self.document_id, 1, .05, .1, .2, .2, 841, 594, "Узел 1"
        )
        rows = drawing_regions.list_regions(self.document_id)
        self.assertEqual([row["page_number"] for row in rows], [1, 2])
        self.assertEqual(rows[1]["id"], first)
        self.assertEqual(rows[1]["label"], "Фундамент Фм-2")
        self.assertAlmostEqual(rows[1]["x"], .1)
        self.assertEqual(len(drawing_regions.list_regions(self.document_id, 2)), 1)
        self.assertEqual(drawing_regions.list_regions(self.document_id, 3), [])

    def test_rejects_region_outside_page(self):
        with self.assertRaisesRegex(drawing_regions.DrawingRegionError, "границ"):
            drawing_regions.add_region(self.document_id, 1, .8, .2, .3, .2, 841, 594)

    def test_rejects_zero_or_negative_dimensions(self):
        for width, height in ((0, .2), (.2, 0), (-.1, .2)):
            with self.subTest(width=width, height=height):
                with self.assertRaises(drawing_regions.DrawingRegionError):
                    drawing_regions.add_region(
                        self.document_id, 1, .1, .1, width, height, 841, 594
                    )

    def test_rejects_non_finite_coordinates(self):
        with self.assertRaisesRegex(drawing_regions.DrawingRegionError, "конечным"):
            drawing_regions.add_region(
                self.document_id, 1, float("nan"), .1, .2, .2, 841, 594
            )

    def test_rejects_unsupported_dwg_documents(self):
        with self.assertRaisesRegex(drawing_regions.DrawingRegionError, "DWG пока не поддерживается"):
            drawing_regions.add_region(self.dwg_id, 1, .1, .1, .2, .2, 841, 594)

    def test_saves_regions_for_raster_scans(self):
        image_path = self.pdf_path.parent / "scan.png"
        image_path.write_bytes(b"PNG fixture")
        image_id = db.add_document(
            self.project_id, "scan.png", image_path,
            file_extension=".png", file_size=image_path.stat().st_size,
        )
        region_id = drawing_regions.add_region(
            image_id, 1, .1, .15, .4, .3, 2400, 1600, "Скан узла"
        )
        rows = drawing_regions.list_regions(image_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], region_id)
        self.assertEqual(rows[0]["label"], "Скан узла")
        self.assertAlmostEqual(rows[0]["x"], .1)
        self.assertEqual(rows[0]["page_width"], 2400)

    def test_delete_is_scoped_to_document(self):
        other = self.pdf_path.parent / "other.pdf"
        other.write_bytes(b"another PDF")
        other_id = db.add_document(
            self.project_id, "other.pdf", other,
            file_extension=".pdf", file_size=other.stat().st_size,
        )
        region_id = drawing_regions.add_region(
            self.document_id, 1, .1, .1, .2, .2, 841, 594
        )
        self.assertFalse(drawing_regions.delete_region(region_id, other_id))
        self.assertEqual(len(drawing_regions.list_regions(self.document_id)), 1)
        self.assertTrue(drawing_regions.delete_region(region_id, self.document_id))
        self.assertEqual(drawing_regions.list_regions(self.document_id), [])

    def test_project_deletion_cascades_regions(self):
        drawing_regions.add_region(self.document_id, 1, .1, .1, .2, .2, 841, 594)
        db.delete_project(self.project_id)
        with db.connect() as con:
            count = con.execute("SELECT COUNT(*) FROM drawing_regions").fetchone()[0]
        self.assertEqual(count, 0)

    def test_saves_and_reads_polygon_without_breaking_rectangles(self):
        polygon_id = drawing_regions.add_polygon_region(
            self.document_id, 1, [(0.1, 0.1), (0.8, 0.1), (0.7, 0.7), (0.1, 0.8)],
            2400, 1600, "Контур фундамента"
        )
        rectangle_id = drawing_regions.add_region(
            self.document_id, 1, .2, .2, .2, .2, 2400, 1600, "Старый прямоугольник"
        )
        rows = drawing_regions.list_regions(self.document_id, 1)
        polygon = next(row for row in rows if row["id"] == polygon_id)
        rectangle = next(row for row in rows if row["id"] == rectangle_id)
        self.assertEqual(polygon["geometry_type"], "polygon")
        self.assertEqual(len(polygon["points"]), 4)
        self.assertEqual(rectangle["geometry_type"], "rectangle")
        self.assertIsNone(rectangle["points"])

    def test_polygon_allows_collinear_intermediate_vertex(self):
        points = [
            (0.0, 0.0), (0.5, 0.0), (1.0, 0.0),
            (1.0, 1.0), (0.0, 1.0),
        ]
        self.assertEqual(drawing_regions.validate_polygon(points), points)

    def test_polygon_validation_rejects_invalid_shapes(self):
        invalid = [
            [(0.1, 0.1), (0.2, 0.2)],
            [(0.1, 0.1), (0.8, 0.8), (0.1, 0.1)],
            [(0.1, 0.1), (0.8, 0.8), (0.1, 0.8), (0.8, 0.1)],
            [(0.0, 0.0), (1.0, 0.0), (0.5, 0.0), (0.0, 1.0)],
            [(0.1, 0.1), (1.1, 0.2), (0.2, 0.8)],
            [(0.1, 0.1), (0.2, 0.2), (0.3, 0.3)],
        ]
        for points in invalid:
            with self.subTest(points=points):
                with self.assertRaises(drawing_regions.DrawingRegionError):
                    drawing_regions.add_polygon_region(
                        self.document_id, 1, points, 2400, 1600
                    )


if __name__ == "__main__":
    unittest.main()
