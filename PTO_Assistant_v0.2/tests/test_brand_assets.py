import importlib.util
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = PROJECT_ROOT / "build_brand_assets.py"
SPEC = importlib.util.spec_from_file_location("pto_build_brand_assets", SCRIPT_PATH)
brand_assets = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(brand_assets)


def png_bytes(color, size=(24, 24)):
    from io import BytesIO
    image = Image.new("RGBA", size, color)
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


class BrandAssetBuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.assets = Path(self.temp.name) / "assets"
        self.assets.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def assert_same_pixels(self, first, second):
        with Image.open(first) as left, Image.open(second) as right:
            self.assertEqual(left.convert("RGBA").size, right.convert("RGBA").size)
            self.assertIsNone(ImageChops.difference(
                left.convert("RGBA"), right.convert("RGBA")
            ).getbbox())

    def test_icon_is_preserved_and_sidebar_logo_uses_same_artwork(self):
        icon = self.assets / "app_icon.png"
        approved_icon = png_bytes("#078D6D", (48, 48))
        icon.write_bytes(approved_icon)

        result = brand_assets.build_assets(self.assets)

        self.assertEqual(icon.read_bytes(), approved_icon)
        self.assert_same_pixels(result["logo"], icon)
        with Image.open(result["ico"]) as generated_ico:
            self.assertEqual(generated_ico.format, "ICO")

    def test_missing_icon_uses_fallback_and_derives_logo_from_it(self):
        result = brand_assets.build_assets(self.assets)

        self.assertTrue(result["icon"].is_file())
        self.assertTrue(result["ico"].is_file())
        self.assert_same_pixels(result["logo"], result["icon"])

    def test_existing_logo_is_replaced_by_the_single_icon_source(self):
        logo = self.assets / "logo.png"
        icon = self.assets / "app_icon.png"
        logo.write_bytes(png_bytes("#F8F2E2", (80, 40)))
        approved_icon = png_bytes("#078D6D", (52, 52))
        icon.write_bytes(approved_icon)

        result = brand_assets.build_assets(self.assets)

        self.assertEqual(icon.read_bytes(), approved_icon)
        self.assert_same_pixels(result["logo"], icon)

    def test_all_assets_are_generated_when_no_source_pngs_exist(self):
        result = brand_assets.build_assets(self.assets)

        for path in result.values():
            self.assertTrue(path.is_file())
        with Image.open(result["logo"]) as logo, Image.open(result["icon"]) as icon:
            self.assertEqual(logo.size, icon.size)
            self.assertEqual(icon.size, (512, 512))


if __name__ == "__main__":
    unittest.main()
