"""Generate assets/icon.png dan assets/icon.ico sederhana."""

import os

from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
os.makedirs(OUT, exist_ok=True)

SIZES = [16, 24, 32, 48, 64, 128, 256]


def draw(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = max(1, size // 16)
    d.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=max(2, size // 6),
        fill=(15, 92, 158, 255),
    )
    # simbol jari (busur putih)
    ring = max(2, size // 10)
    box = [size * 0.2, size * 0.2, size * 0.8, size * 0.8]
    d.arc(box, start=210, end=510, fill=(255, 255, 255, 255), width=ring)
    d.arc(
        [size * 0.3, size * 0.3, size * 0.7, size * 0.7],
        start=220,
        end=500,
        fill=(255, 255, 255, 220),
        width=max(1, ring - 1),
    )
    return img


png = draw(256)
png.save(os.path.join(OUT, "icon.png"))

imgs = [draw(s) for s in SIZES]
imgs[-1].save(
    os.path.join(OUT, "icon.ico"),
    format="ICO",
    sizes=[(s, s) for s in SIZES],
)
print("icon written to", OUT)
