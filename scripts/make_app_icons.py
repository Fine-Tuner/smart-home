"""Draw the PWA / home-screen icons from the same shapes as webapp/static/icon.svg (house + flame).

    uv run python scripts/make_app_icons.py      # writes webapp/static/icons/*.png

The SVG has a 32x32 viewBox: house "M4 15 16 5l12 10v13H4z", flame "M11 24c0-4 5-5 5-10 3 3 5 6 5 10a5 5 0 0 1-10 0z".
Drawn 4x oversized and downsampled for smooth edges. "Maskable" keeps the glyph inside the 80% safe circle.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "webapp" / "static" / "icons"
BG = (247, 248, 250)  # --gray-50
HOUSE = (36, 89, 194)  # --blue-600
FLAME = (255, 195, 163)
SS = 4  # supersampling


def cubic(p0, p1, p2, p3, n=24):
    return [tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t**2 * c + t**3 * d
                  for a, b, c, d in zip(p0, p1, p2, p3)) for t in (i / n for i in range(1, n + 1))]


def flame_path():
    # M11 24 c0-4 5-5 5-10   (relative cubic from (11,24))
    pts = [(11, 24)]
    pts += cubic((11, 24), (11, 20), (16, 19), (16, 14))
    # c3 3 5 6 5 10  (from (16,14))
    pts += cubic((16, 14), (19, 17), (21, 20), (21, 24))
    # a5 5 0 0 1 -10 0: lower half circle centred (16,24), radius 5, from (21,24) to (11,24) through (16,29)
    pts += [(16 + 5 * math.cos(a), 24 + 5 * math.sin(a)) for a in (i * math.pi / 24 for i in range(1, 25))]
    return pts


HOUSE_PTS = [(4, 15), (16, 5), (28, 15), (28, 28), (4, 28)]


def icon(size: int, glyph: float, background=True) -> Image.Image:
    """glyph: share of the icon width the 32-unit artwork (24 units of drawing, 4..28) takes."""
    big = size * SS
    img = Image.new("RGBA", (big, big), BG + (255,) if background else (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    scale = big * glyph / 24  # artwork spans x 4..28 and y 5..29 → 24 units
    ox = (big - 24 * scale) / 2 - 4 * scale
    oy = (big - 24 * scale) / 2 - 5 * scale

    def tr(pts):
        return [(ox + x * scale, oy + y * scale) for x, y in pts]

    d.polygon(tr(HOUSE_PTS), fill=HOUSE)
    d.polygon(tr(flame_path()), fill=FLAME)
    return img.resize((size, size), Image.LANCZOS)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    icon(192, 0.72).save(OUT / "icon-192.png")
    icon(512, 0.72).save(OUT / "icon-512.png")
    icon(512, 0.56).save(OUT / "maskable-512.png")  # glyph inside the 80% safe zone
    icon(180, 0.72).convert("RGB").save(OUT / "apple-touch-icon.png")  # iOS: no transparency
    print("wrote", *sorted(p.name for p in OUT.glob("*.png")))


if __name__ == "__main__":
    main()
