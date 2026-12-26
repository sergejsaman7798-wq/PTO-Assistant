from pathlib import Path
import cairosvg
from PIL import Image

root = Path(__file__).resolve().parent
assets = root / "app" / "assets"
assets.mkdir(parents=True, exist_ok=True)
cairosvg.svg2png(url=str(assets / "brand.svg"), write_to=str(assets / "logo.png"), output_width=720, output_height=720)
cairosvg.svg2png(url=str(assets / "app_icon.svg"), write_to=str(assets / "app_icon.png"), output_width=512, output_height=512)
icon = Image.open(assets / "app_icon.png").convert("RGBA")
icon.save(assets / "app_icon.ico", format="ICO", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
print("Brand logo PNG and multi-resolution Windows icon generated.")
