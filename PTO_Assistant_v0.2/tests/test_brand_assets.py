import importlib.util
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = PROJECT_ROOT / "build_brand_assets.py"
SPEC = importlib.util.spec_from_file_location("pto_build_brand_assets", SCRIPT_PATH)
brand_assets = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(brand_assets)


def png_bytes(color, size=(24, 24)):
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

    def test_existing_approved_pngs_are_preserved_byte_for_byte(self):
        logo = self.assets / "logo.png"
        icon = self.assets / "app_icon.png"
        approved_logo = png_bytes("#F8F2E2", (80, 40))
        approved_icon = png_bytes("#078D6D", (48, 48))
        logo.write_bytes(approved_logo)
        icon.write_bytes(approved_icon)

        result = brand_assets.build_assets(self.assets)

        self.assertEqual(logo.read_bytes(), approved_logo)
        self.assertEqual(icon.read_bytes(), approved_icon)
        self.assertTrue(result["ico"].is_file())
        with Image.open(result["ico"]) as generated_ico:
            self.assertEqual(generated_ico.format, "ICO")

    def test_missing_icon_is_generated_without_replacing_approved_logo(self):
        logo = self.assets / "logo.png"
        approved_logo = png_bytes("#29363D", (90, 50))
        logo.write_bytes(approved_logo)

        brand_assets.build_assets(self.assets)

        self.assertEqual(logo.read_bytes(), approved_logo)
        self.assertTrue((self.assets / "app_icon.png").is_file())
        self.assertTrue((self.assets / "app_icon.ico").is_file())

    def test_missing_logo_is_generated_without_replacing_approved_icon(self):
        icon = self.assets / "app_icon.png"
        approved_icon = png_bytes("#078D6D", (52, 52))
        icon.write_bytes(approved_icon)

        brand_assets.build_assets(self.assets)

        self.assertEqual(icon.read_bytes(), approved_icon)
        self.assertTrue((self.assets / "logo.png").is_file())
        self.assertTrue((self.assets / "app_icon.ico").is_file())

    def test_sidebar_logo_is_generated_from_the_same_icon_artwork(self):
        icon = self.assets / "app_icon.png"
        approved_icon = png_bytes("#078D6D", (52, 48))
        icon.write_bytes(approved_icon)

        brand_assets.build_assets(self.assets)

        self.assertEqual((self.assets / "logo.png").read_bytes(), approved_icon)
        with Image.open(self.assets / "app_icon.ico") as generated_ico:
            self.assertEqual(generated_ico.format, "ICO")

    def test_all_assets_are_generated_when_no_source_pngs_exist(self):
        result = brand_assets.build_assets(self.assets)

        for path in result.values():
            self.assertTrue(path.is_file())
        with Image.open(result["logo"]) as logo:
            self.assertEqual(logo.size, (900, 900))
        with Image.open(result["icon"]) as icon:
            self.assertEqual(icon.size, (512, 512))


if __name__ == "__main__":
    unittest.main()
