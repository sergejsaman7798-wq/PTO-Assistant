from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "app" / "assets"
SHELL = "#F8F2E2"
PAPER = "#FFFCF3"
GRAPHITE = "#29363D"
EMERALD = "#078D6D"

def font(size, bold=False):
    candidates = [
        Path("C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf"),
    ]
    for path in candidates:
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()

def make_art(size, compact=False):
    scale = size / 900
    im = Image.new("RGBA", (size, size), SHELL)
    d = ImageDraw.Draw(im)
    def xy(points):
        return [(round(x*scale), round(y*scale)) for x,y in points]
    def line(points, width=30):
        d.line(xy(points), fill=GRAPHITE, width=max(1,round(width*scale)), joint="curve")
    # Document outline and text
    line([(155,650),(155,305),(175,245),(205,225),(330,225)], 34)
    line([(205,390),(390,390)], 24)
    line([(205,445),(390,445)], 24)
    line([(205,500),(345,500)], 24)
    line([(425,365),(425,545)], 32)
    d.polygon(xy([(330,225),(445,340),(365,340),(330,305)]), fill=EMERALD)
    # Crane
    line([(475,265),(610,155),(790,265)], 30)
    line([(475,265),(810,265)], 32)
    line([(610,155),(610,555)], 30)
    line([(665,265),(665,555)], 28)
    line([(610,330),(665,275)], 25)
    line([(610,410),(665,350)], 25)
    line([(610,490),(665,430)], 25)
    line([(760,265),(760,330)], 25)
    # Hook and green lifting block
    d.rectangle((round(730*scale),round(350*scale),round(815*scale),round(390*scale)),fill=EMERALD)
    d.polygon(xy([(730,390),(815,390),(785,430),(760,430)]),fill=EMERALD)
    line([(785,430),(785,455),(810,480),(810,510),(785,535),(760,510),(760,490)], 22)
    # Green ground sweep
    d.arc((round(65*scale),round(405*scale),round(835*scale),round(650*scale)), start=195, end=345, fill=EMERALD, width=max(2,round(35*scale)))
    if compact:
        f=font(round(94*scale),True)
        d.text((size/2,round(690*scale)),"ПТО",font=f,fill=GRAPHITE,anchor="mm")
    else:
        f1=font(round(90*scale),True)
        f2=font(round(140*scale),True)
        d.text((size/2,round(680*scale)),"Emi Assistant",font=f1,fill=GRAPHITE,anchor="mm")
        d.text((size/2,round(805*scale)),"ПТО",font=f2,fill=EMERALD,anchor="mm")
    return im

def build_assets(assets_dir=ASSETS):
    """Create icon assets and derive the in-app logo from the exact same icon artwork."""
    assets_dir = Path(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)
    logo_path = assets_dir / "logo.png"
    icon_path = assets_dir / "app_icon.png"
    ico_path = assets_dir / "app_icon.ico"

    if not icon_path.exists():
        make_art(512, compact=False).save(icon_path)

    # The sidebar logo, Windows executable icon and installer icon must share
    # one source image so their artwork can never drift apart.
    with Image.open(icon_path) as source_icon:
        rgba_icon = source_icon.convert("RGBA")
        rgba_icon.save(logo_path, format="PNG")
        rgba_icon.save(
            ico_path,
            format="ICO",
            sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)],
        )
    return {"logo": logo_path, "icon": icon_path, "ico": ico_path}


if __name__ == "__main__":
    build_assets()
    print("Brand assets ready; sidebar, executable and installer icons use one source image.")
