from pathlib import Path
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PIL import Image

root = Path(__file__).resolve().parent
assets = root / "app" / "assets"
assets.mkdir(parents=True, exist_ok=True)

def render_svg(source: Path, target: Path, size: int):
    renderer = QSvgRenderer(str(source))
    if not renderer.isValid():
        raise RuntimeError(f"Invalid SVG brand asset: {source}")
    image = QImage(QSize(size, size), QImage.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    if not image.save(str(target), "PNG"):
        raise RuntimeError(f"Could not write generated image: {target}")

render_svg(assets / "brand.svg", assets / "logo.png", 720)
render_svg(assets / "app_icon.svg", assets / "app_icon.png", 512)
icon = Image.open(assets / "app_icon.png").convert("RGBA")
icon.save(assets / "app_icon.ico", format="ICO", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
print("Brand logo PNG and multi-resolution Windows icon generated.")
