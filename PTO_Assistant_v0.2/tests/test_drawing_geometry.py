import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from app.drawing_geometry import DrawingGeometryError, analyze_drawing_image


class DrawingGeometryTests(unittest.TestCase):
    def make_drawing(self):
        image = Image.new("RGB", (1200, 800), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((80, 60, 1120, 740), outline="black", width=3)
        draw.rectangle((820, 600, 1100, 720), outline="black", width=3)
        draw.line((100, 180, 1080, 180), fill="black", width=2)
        draw.line((300, 100, 300, 700), fill="black", width=2)
        return image

    def test_detects_long_horizontal_and_vertical_lines(self):
        result = analyze_drawing_image(self.make_drawing())
        orientations = {line["orientation"] for line in result["lines"]}
        self.assertIn("horizontal", orientations)
        self.assertIn("vertical", orientations)

    def test_detects_rectangular_contour_as_unclassified_candidate(self):
        result = analyze_drawing_image(self.make_drawing())
        self.assertTrue(result["rectangular_contours"])
        candidate = result["rectangular_contours"][0]
        self.assertEqual(candidate["status"], "needs_review")
        self.assertEqual(candidate["confidence"], "low")
        self.assertIn("назначение не определялось", candidate["evidence"])

    def test_coordinates_are_normalized_and_source_size_is_preserved(self):
        result = analyze_drawing_image(self.make_drawing(), max_dimension=600)
        self.assertEqual(result["image_size"], {"width": 1200, "height": 800})
        self.assertEqual(result["analysis_size"], {"width": 600, "height": 400})
        for candidate in result["lines"] + result["rectangular_contours"]:
            bounds = candidate["bounds"]
            self.assertGreaterEqual(bounds["x"], 0)
            self.assertGreaterEqual(bounds["y"], 0)
            self.assertLessEqual(bounds["x"] + bounds["width"], 1.000001)
            self.assertLessEqual(bounds["y"] + bounds["height"], 1.000001)

    def test_blank_image_returns_no_geometry_candidates(self):
        result = analyze_drawing_image(Image.new("RGB", (640, 480), "white"))
        self.assertEqual(result["lines"], [])
        self.assertEqual(result["rectangular_contours"], [])

    def test_rejects_small_image_and_invalid_input(self):
        with self.assertRaises(DrawingGeometryError):
            analyze_drawing_image(Image.new("RGB", (20, 20), "white"))
        with self.assertRaises(DrawingGeometryError):
            analyze_drawing_image(object())

    def test_accepts_image_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "drawing.png"
            self.make_drawing().save(path)
            result = analyze_drawing_image(path)
        self.assertEqual(result["image_size"]["width"], 1200)
        self.assertTrue(result["lines"])


if __name__ == "__main__":
    unittest.main()
