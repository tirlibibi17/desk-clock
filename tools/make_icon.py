"""Draw the Desk Clock icon and save it as a multi-size .ico (16 to 256 px).

Original artwork: a blue rounded tile with a white clock dial at 10:10.
Small sizes get a simplified drawing (no minute dots, thicker hands) so
they stay readable in the taskbar and in Explorer.

Usage:  python tools/make_icon.py [desk_clock.ico]
Also writes docs/icon_preview.png (large icon and the small sizes).
Needs Pillow.
"""
import math
import os
import sys

from PIL import Image, ImageDraw, ImageFilter

SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
BG_TOP = (66, 133, 244)
BG_BOTTOM = (25, 62, 150)
DIAL = (255, 255, 255)
DIAL_RIM = (214, 226, 245)
INK = (24, 38, 72)
ACCENT = (255, 140, 0)


def vertical_gradient(size, top, bottom):
    col = Image.new("RGB", (1, 256))
    for y in range(256):
        t = y / 255
        col.putpixel((0, y), tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return col.resize((size, size), Image.BILINEAR)


def draw(target):
    """Icon drawn for a target size; rendered at 1024 px and scaled down."""
    S = 1024
    small = target <= 24
    medium = target <= 48
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # Tile: rounded square with a vertical gradient
    pad = 0 if small else 40
    radius = S * (0.20 if small else 0.22)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((pad, pad, S - pad, S - pad), radius=radius, fill=255)
    img.paste(vertical_gradient(S, BG_TOP, BG_BOTTOM), (0, 0), mask)
    # soft highlight on the upper half of the tile
    hl = Image.new("L", (S, S), 0)
    ImageDraw.Draw(hl).ellipse((-S * 0.3, -S * 0.75, S * 1.3, S * 0.45), fill=40)
    hl = Image.composite(hl, Image.new("L", (S, S), 0), mask)
    img.paste((255, 255, 255), (0, 0), hl)

    c = S / 2
    r = S * (0.40 if small else 0.34)

    # Dial shadow
    if not small:
        sh = Image.new("L", (S, S), 0)
        ImageDraw.Draw(sh).ellipse((c - r, c - r + 24, c + r, c + r + 24), fill=110)
        sh = sh.filter(ImageFilter.GaussianBlur(26))
        img.paste((8, 20, 50), (0, 0), sh)

    d = ImageDraw.Draw(img)
    rim = r * (0.06 if small else 0.07)
    d.ellipse((c - r, c - r, c + r, c + r), fill=DIAL_RIM)
    d.ellipse((c - r + rim, c - r + rim, c + r - rim, c + r - rim), fill=DIAL)
    rf = r - rim

    # Hour marks: 4 bars, plus dots for the other hours on bigger sizes
    if not small:
        for h in range(12):
            a = math.radians(h * 30)
            if h % 3 == 0:
                r1, r2, w = rf * 0.88, rf * 0.70, rf * 0.09
                d.line((c + r1 * math.sin(a), c - r1 * math.cos(a),
                        c + r2 * math.sin(a), c - r2 * math.cos(a)), fill=INK, width=round(w))
            elif not medium:
                rd, dr = rf * 0.80, rf * 0.035
                x, y = c + rd * math.sin(a), c - rd * math.cos(a)
                d.ellipse((x - dr, y - dr, x + dr, y + dr), fill=INK)

    # Hands at 10:10
    def hand(deg, length, width, color):
        a = math.radians(deg)
        x2, y2 = c + rf * length * math.sin(a), c - rf * length * math.cos(a)
        d.line((c, c, x2, y2), fill=color, width=round(width))
        for x, y in ((c, c), (x2, y2)):
            d.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=color)

    hw = rf * (0.20 if small else 0.13 if medium else 0.10)
    hand(-55, 0.52, hw, INK)                 # hour hand towards 10
    hand(60, 0.74 if small else 0.72, hw * 0.78, INK)   # minute hand towards 2
    if not medium:
        hand(195, 0.80, rf * 0.035, ACCENT)  # thin accent second hand
    cd = rf * (0.16 if small else 0.11)
    d.ellipse((c - cd, c - cd, c + cd, c + cd), fill=ACCENT)

    return img.resize((target, target), Image.LANCZOS)


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "desk_clock.ico")
    images = {s: draw(s) for s in SIZES}
    images[256].save(out, format="ICO", sizes=[(s, s) for s in SIZES],
                     append_images=[images[s] for s in SIZES if s != 256])

    # Preview: 256 px icon, then the small sizes on light and dark backgrounds
    docs = os.path.join(root, "docs")
    os.makedirs(docs, exist_ok=True)
    smalls = [16, 24, 32, 48, 64]
    strip_w = sum(smalls) + 12 * (len(smalls) + 1)
    W = 256 + 40 + strip_w
    prev = Image.new("RGBA", (W, 276), (255, 255, 255, 255))
    prev.alpha_composite(images[256], (10, 10))
    x0 = 256 + 30
    ImageDraw.Draw(prev).rectangle((x0, 140, W, 276), fill=(32, 32, 36, 255))
    x = x0 + 12
    for s in smalls:
        prev.alpha_composite(images[s], (x, 70 - s // 2))
        prev.alpha_composite(images[s], (x, 208 - s // 2))
        x += s + 12
    prev.save(os.path.join(docs, "icon_preview.png"))
    print("wrote", out)


if __name__ == "__main__":
    main()
