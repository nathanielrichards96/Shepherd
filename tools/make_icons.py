"""Make the app icons.

assets/shepherd.ico  original crook-in-radar mark (shipped with the shared Shepherd build).
assets/coach.ico     personal: Sheppard from portrait.png (the player's own game frame),
                     only if portrait.png exists. Never shipped (build_export refuses it).
"""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
BG, RING, TEAL = (16, 24, 32, 255), (34, 65, 74, 255), (88, 216, 188, 255)


def crook_image(size=256):
    image = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    d.ellipse((4, 4, 252, 252), fill=BG, outline=RING, width=10)
    d.line((104, 210, 104, 88), fill=TEAL, width=24)
    d.arc((92, 42, 196, 146), start=180, end=360, fill=TEAL, width=24)
    d.line((184, 92, 184, 122), fill=TEAL, width=24)
    return image


def make_shepherd_icon(path):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    crook_image().save(path, sizes=SIZES)
    return path


def make_portrait_icon(portrait, path, box=(37, 0, 177, 140)):
    face = Image.open(portrait).convert('RGB').crop(box).resize((232, 232), Image.LANCZOS)
    image = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
    mask = Image.new('L', (232, 232), 0); ImageDraw.Draw(mask).ellipse((0, 0, 231, 231), fill=255)
    image.paste(face, (12, 12), mask)
    ImageDraw.Draw(image).ellipse((6, 6, 249, 249), outline=TEAL, width=12)
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, sizes=SIZES)
    return path


if __name__ == '__main__':
    print(make_shepherd_icon(ROOT / 'assets/shepherd.ico'))
    if (ROOT / 'portrait.png').is_file():
        print(make_portrait_icon(ROOT / 'portrait.png', ROOT / 'assets/coach.ico'))
