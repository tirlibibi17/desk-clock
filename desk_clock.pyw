"""
desk_clock.pyw - analog, digital or LED desktop clock, always on top, click-through.
Antialiased rendering with Pillow, per-pixel transparency on Windows.

Requirements: Windows 10/11, Python 3.9+, Pillow and tzdata
              (pip install pillow tzdata)

Hotkeys (global):
    Ctrl+Alt+Shift+C   toggle edit mode
    Ctrl+Alt+Shift+Q   quit
    Ctrl+Alt+Shift+Up / Down   bigger / smaller (works any time)
    Ctrl+Alt+Shift+D   cycle analog / digital / LED

Quick edit: hold Ctrl over the clock (blue ring appears), then
    Ctrl + drag          move
    Ctrl + right-click   menu
    Ctrl + wheel         resize,  Ctrl + Shift + wheel: opacity
Release Ctrl and the clock is click-through again.

In edit mode (clock becomes opaque with a blue ring):
    drag            move
    mouse wheel, +/- or Up/Down keys    resize
    Shift + wheel                       opacity
    right-click     menu (style, LED colour, seconds, date, 24-hour, size, opacity, quit)
    Esc / Enter     lock again (back to click-through)

Several clocks: Ctrl + right-click a clock, then "New clock". Each clock has
its own time zone ("Time zone" menu), label, style, size and position.
"Close this clock" removes one. Hotkeys for size and style act on the clock
under the mouse, or on all clocks if the mouse is elsewhere.

Time zones on Windows need:  pip install tzdata

Settings are saved in %APPDATA%\\desk_clock.json.
Run with pythonw (double-click the .pyw) so no console window appears.
Only one copy runs at a time; "Start with Windows" is in the right-click menu.
Updates: checked at startup and once a day (installed version), or with "Check for updates..."
in the right-click menu (updater.py).

Preview without Windows:  python desk_clock.pyw --preview clock.png [size] [digital|led-red|led-green|led-amber]
Self-test (used by CI):   python desk_clock.pyw --selftest [out.png]
Smoke test (used by CI):  python desk_clock.pyw --smoketest   (starts the app ~3 s)

https://github.com/tirlibibi17/desk-clock  (MIT license)
"""
import ctypes
import json
import math
import os
import queue
import sys
import threading
import time
import traceback

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

IS_WIN = sys.platform == "win32"
FROZEN = getattr(sys, "frozen", False)   # packaged as an .exe (PyInstaller)
# The .exe itself when packaged, this .pyw file otherwise
SCRIPT_PATH = sys.executable if FROZEN else os.path.abspath(__file__)
APP_DIR = os.path.dirname(SCRIPT_PATH)
APP_NAME = "Desk Clock"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "DeskClock"                  # same value the installer writes
MUTEX_NAME = "DeskClock_SingleInstance"  # the installer stops the app with taskkill
REPO = "tirlibibi17/desk-clock"
INSTALLER_NAME = "DeskClock-Setup-{version}.exe"   # release file name

# desk_clock_version.py is written by the release build (GitHub Actions)
try:
    from desk_clock_version import __version__
except ImportError:
    __version__ = "dev"

# ---------------------------------------------------------------- settings
CONFIG_PATH = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")), "desk_clock.json"
)
UPDATE_STATE_PATH = os.path.join(          # date of the last automatic update check
    os.environ.get("APPDATA", os.path.expanduser("~")), "desk_clock_update.json"
)
DEFAULTS = {
    "x": None,          # None = top-right corner on first run
    "y": 40,
    "size": 200,        # clock diameter in pixels
    "alpha": 0.85,      # opacity when locked, 0.2 .. 1.0
    "seconds": True,    # show second hand
    "smooth": False,    # sweeping second hand instead of ticking
    "style": "analog",  # "analog" or "digital"
    "h24": True,        # digital: 24-hour format
    "date": True,       # digital: show the date
    "led_colour": "red",  # LED: red, green or amber
    "blink": True,      # LED: blinking colon
    "tz": "",           # IANA time zone, "" = this PC's zone
    "label": "",        # text shown on the clock (city name...)
}

# Colours (close to the xwidgets look)
RIM_TOP = (238, 238, 240)
RIM_BOTTOM = (172, 172, 176)
RIM_EDGE = (140, 140, 144)
FACE = (255, 255, 255)
FACE_EDGE = (175, 175, 180)
TICK = (55, 55, 60)
NUMBER = (35, 35, 40)
HAND = (30, 30, 34)
SECOND = (214, 58, 52)
EDIT_RING = (47, 124, 246)


def load_font(px):
    for name in ("segoeui.ttf", "segoeuisl.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, px)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=px)
    except TypeError:
        return ImageFont.load_default()


# ---------------------------------------------------------------- time zones
try:
    from zoneinfo import ZoneInfo          # Python 3.9+; on Windows also: pip install tzdata
except ImportError:                        # pragma: no cover
    ZoneInfo = None

from datetime import datetime

TZ_PRESETS = [
    ("Local", ""), ("UTC", "UTC"),
    ("London", "Europe/London"), ("Paris", "Europe/Paris"),
    ("Dubai", "Asia/Dubai"), ("Mumbai", "Asia/Kolkata"),
    ("Singapore", "Asia/Singapore"), ("Shanghai", "Asia/Shanghai"),
    ("Tokyo", "Asia/Tokyo"), ("Sydney", "Australia/Sydney"),
    ("São Paulo", "America/Sao_Paulo"), ("New York", "America/New_York"),
    ("Chicago", "America/Chicago"), ("Los Angeles", "America/Los_Angeles"),
]

_zones = {}


def get_zone(name):
    """Return a ZoneInfo, or raise ValueError with a readable message."""
    if name in _zones:
        return _zones[name]
    if ZoneInfo is None:
        raise ValueError("Time zones need Python 3.9 or later.")
    try:
        z = ZoneInfo(name)
    except Exception:
        raise ValueError(f"Unknown time zone '{name}'.\n"
                         "Use an IANA name like Europe/Paris or America/New_York.\n"
                         "On Windows, also run: pip install tzdata")
    _zones[name] = z
    return z


def local_struct(t, tz=""):
    """struct_time for timestamp t in time zone tz ('' = this PC's zone)."""
    if not tz:
        return time.localtime(t)
    try:
        return datetime.fromtimestamp(t, get_zone(tz)).timetuple()
    except ValueError:
        return time.localtime(t)


def default_label(tz):
    if not tz:
        return ""
    for name, z in TZ_PRESETS:
        if z == tz:
            return name
    return tz.split("/")[-1].replace("_", " ")


# ---------------------------------------------------------------- rendering
class ClockRenderer:
    """Draws the clock as an RGBA image. Shapes are drawn oversized and
    scaled down, which gives smooth antialiased edges."""

    def __init__(self):
        self._static_key = None
        self._static = None

    @staticmethod
    def layout(size):
        margin = max(6, round(size * 0.07))   # room for the drop shadow
        return margin, size + 2 * margin

    def static_layer(self, size, edit):
        key = (size, edit)
        if key == self._static_key:
            return self._static
        ss = 4
        margin, W = self.layout(size)
        big = W * ss
        c = big / 2
        ro = size * ss / 2 - ss          # outer rim radius
        rf = ro * 0.88                   # face radius
        img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        def disc_box(r):
            return (c - r, c - r, c + r, c + r)

        # rim: vertical gradient clipped to a disc
        grad = Image.linear_gradient("L").resize((int(2 * ro), int(2 * ro)))
        rim = ImageOps.colorize(grad, RIM_TOP, RIM_BOTTOM).convert("RGBA")
        mask = Image.new("L", rim.size, 0)
        ImageDraw.Draw(mask).ellipse((0, 0, rim.size[0] - 1, rim.size[1] - 1), fill=255)
        img.paste(rim, (int(c - ro), int(c - ro)), mask)
        d.ellipse(disc_box(ro), outline=RIM_EDGE, width=max(1, int(ss * size / 220)))

        # face: inverted gradient lip, then white disc
        lip = rf + ro * 0.025
        grad2 = Image.linear_gradient("L").resize((int(2 * lip), int(2 * lip)))
        lipimg = ImageOps.colorize(grad2, RIM_BOTTOM, RIM_TOP).convert("RGBA")
        mask2 = Image.new("L", lipimg.size, 0)
        ImageDraw.Draw(mask2).ellipse((0, 0, lipimg.size[0] - 1, lipimg.size[1] - 1), fill=255)
        img.paste(lipimg, (int(c - lip), int(c - lip)), mask2)
        d.ellipse(disc_box(rf), fill=FACE, outline=FACE_EDGE, width=max(1, ss))

        # ticks
        for i in range(60):
            a = math.radians(i * 6)
            major = i % 5 == 0
            r1 = rf * 0.95
            r2 = rf * (0.86 if major else 0.905)
            w = rf * (0.026 if major else 0.011)
            d.line((c + r1 * math.sin(a), c - r1 * math.cos(a),
                    c + r2 * math.sin(a), c - r2 * math.cos(a)),
                   fill=TICK, width=max(1, round(w)))

        # numbers
        font = load_font(max(8, int(rf * 0.22)))
        for h in range(1, 13):
            a = math.radians(h * 30)
            rn = rf * 0.71
            d.text((c + rn * math.sin(a), c - rn * math.cos(a)), str(h),
                   fill=NUMBER, font=font, anchor="mm")

        if edit:
            d.ellipse(disc_box(ro + ss), outline=EDIT_RING, width=max(2, int(ss * 2.5)))

        face = img.resize((W, W), Image.LANCZOS)

        # soft drop shadow under the whole clock
        shadow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
        sm = Image.new("L", (W, W), 0)
        off = size * 0.02
        r = size / 2
        ImageDraw.Draw(sm).ellipse((W / 2 - r, W / 2 - r + off, W / 2 + r, W / 2 + r + off), fill=70)
        sm = sm.filter(ImageFilter.GaussianBlur(max(1, size * 0.03)))
        shadow.putalpha(sm)
        out = Image.alpha_composite(shadow, face)

        self._static_key, self._static = key, out
        return out

    def render(self, size, t, seconds=True, smooth=False, edit=False, tz="", label=""):
        base = self.static_layer(size, edit)
        if label:
            base = base.copy()
            _, Wl = self.layout(size)
            rfl = (size / 2 - 1) * 0.88
            ImageDraw.Draw(base).text((Wl / 2, Wl / 2 + rfl * 0.40), label, fill=TICK,
                                      font=load_font(max(7, round(rfl * 0.13))), anchor="mm")
        margin, W = self.layout(size)
        ss = 3 if size <= 300 else 2
        big = W * ss
        c = big / 2
        rf = (size * ss / 2 - ss) * 0.88

        lt = local_struct(t, tz)
        sec = lt.tm_sec + ((t % 1) if smooth else 0)
        minute = lt.tm_min + sec / 60
        hour = lt.tm_hour % 12 + minute / 60

        layer = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)

        def hand(deg, length, tail, width, color):
            a = math.radians(deg)
            x1, y1 = c - rf * tail * math.sin(a), c + rf * tail * math.cos(a)
            x2, y2 = c + rf * length * math.sin(a), c - rf * length * math.cos(a)
            w = rf * width
            d.line((x1, y1, x2, y2), fill=color, width=max(1, round(w)))
            for x, y in ((x1, y1), (x2, y2)):          # round caps
                d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=color)

        hand(hour * 30, 0.50, 0.10, 0.060, HAND)
        hand(minute * 6, 0.80, 0.12, 0.042, HAND)
        if seconds:
            hand(sec * 6, 0.88, 0.20, 0.014, SECOND)
            r = rf * 0.040
            d.ellipse((c - r, c - r, c + r, c + r), fill=SECOND)
        else:
            r = rf * 0.045
            d.ellipse((c - r, c - r, c + r, c + r), fill=HAND)

        hands = layer.resize((W, W), Image.LANCZOS)

        # hand shadow: blurred, offset copy of the hands' alpha
        a = hands.getchannel("A").point(lambda v: v * 0.35)
        a = a.filter(ImageFilter.GaussianBlur(max(1, size * 0.01)))
        shadow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
        dx, dy = round(size * 0.008), round(size * 0.016)
        shadow.paste((0, 0, 0, 255), (dx, dy), a)

        out = Image.alpha_composite(base, shadow)
        return Image.alpha_composite(out, hands)


class DigitalRenderer:
    """Digital variant: a rounded panel with the time, seconds and date."""

    def __init__(self):
        self._static_key = None
        self._static = None
        self._fonts = {}

    @staticmethod
    def layout(size):
        margin = max(6, round(size * 0.07))
        pw, ph = round(size * 1.4), round(size * 0.56)
        return margin, pw, ph, pw + 2 * margin, ph + 2 * margin

    def font(self, kind, px):
        key = (kind, px)
        if key not in self._fonts:
            names = {
                "time": ("seguisb.ttf", "segoeui.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"),
                "small": ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"),
            }[kind]
            f = None
            for n in names:
                try:
                    f = ImageFont.truetype(n, px)
                    break
                except OSError:
                    pass
            self._fonts[key] = f or load_font(px)
        return self._fonts[key]

    PALETTE = dict(rim_top=RIM_TOP, rim_bottom=RIM_BOTTOM, rim_edge=RIM_EDGE,
                   face=FACE, face_edge=FACE_EDGE)

    def static_layer(self, size, edit):
        pal = self.PALETTE
        key = (size, edit, tuple(pal.values()))
        if key == self._static_key:
            return self._static
        ss = 4
        margin, pw, ph, W, H = self.layout(size)
        img = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        x0, y0, x1, y1 = margin * ss, margin * ss, (margin + pw) * ss, (margin + ph) * ss
        rad = ph * ss * 0.22
        bezel = ph * ss * 0.06

        # bezel with a vertical gradient
        grad = Image.linear_gradient("L").resize((x1 - x0, y1 - y0))
        rim = ImageOps.colorize(grad, pal["rim_top"], pal["rim_bottom"]).convert("RGBA")
        mask = Image.new("L", rim.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, rim.size[0] - 1, rim.size[1] - 1),
                                               radius=rad, fill=255)
        img.paste(rim, (x0, y0), mask)
        d.rounded_rectangle((x0, y0, x1, y1), radius=rad, outline=pal["rim_edge"],
                            width=max(1, int(ss * size / 220)))
        # inner face
        d.rounded_rectangle((x0 + bezel, y0 + bezel, x1 - bezel, y1 - bezel),
                            radius=rad - bezel, fill=pal["face"], outline=pal["face_edge"],
                            width=max(1, ss))
        if edit:
            g = ss * 1.5
            d.rounded_rectangle((x0 - g, y0 - g, x1 + g, y1 + g), radius=rad + g,
                                outline=EDIT_RING, width=max(2, int(ss * 2.5)))
        face = img.resize((W, H), Image.LANCZOS)

        sm = Image.new("L", (W, H), 0)
        off = size * 0.02
        ImageDraw.Draw(sm).rounded_rectangle((margin, margin + off, margin + pw, margin + ph + off),
                                             radius=ph * 0.22, fill=70)
        sm = sm.filter(ImageFilter.GaussianBlur(max(1, size * 0.03)))
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        shadow.putalpha(sm)
        out = Image.alpha_composite(shadow, face)
        self._static_key, self._static = key, out
        return out

    def render(self, size, t, seconds=True, h24=True, date=True, edit=False, tz="", label=""):
        img = self.static_layer(size, edit).copy()
        margin, pw, ph, W, H = self.layout(size)
        d = ImageDraw.Draw(img)
        lt = local_struct(t, tz)
        line = ", ".join(p for p in (label, time.strftime("%a %d %b %Y", lt) if date else "") if p)
        date = bool(line)

        if h24:
            main = f"{lt.tm_hour:02d}:{lt.tm_min:02d}"
            suffix = f":{lt.tm_sec:02d}" if seconds else ""
        else:
            h = lt.tm_hour % 12 or 12
            main = f"{h}:{lt.tm_min:02d}"
            suffix = (f":{lt.tm_sec:02d} " if seconds else " ") + ("PM" if lt.tm_hour >= 12 else "AM")

        f_main = self.font("time", round(ph * (0.50 if date else 0.58)))
        f_small = self.font("small", round(ph * (0.24 if date else 0.28)))
        f_date = self.font("small", round(ph * 0.15))

        base_y = margin + ph * (0.60 if date else 0.71)
        w_main = f_main.getlength(main)
        w_suf = f_small.getlength(suffix) if suffix else 0
        gap = ph * 0.03 if suffix else 0
        x = margin + pw / 2 - (w_main + gap + w_suf) / 2
        d.text((x, base_y), main, font=f_main, fill=NUMBER, anchor="ls")
        if suffix:
            d.text((x + w_main + gap, base_y), suffix, font=f_small, fill=TICK, anchor="ls")
        if line:
            d.text((margin + pw / 2, margin + ph * 0.80), line, font=f_date, fill=TICK, anchor="mm")
        return img


LED_COLOURS = {
    "red": (255, 38, 28),
    "green": (40, 255, 90),
    "amber": (255, 160, 20),
}

# segments lit for each digit (a=top, b=top right, c=bottom right, d=bottom,
# e=bottom left, f=top left, g=middle)
SEGMENTS = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc",
    "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg",
    " ": "",
}


class LedRenderer(DigitalRenderer):
    """Retro seven-segment LED display on a dark panel."""

    PALETTE = dict(rim_top=(70, 70, 74), rim_bottom=(22, 22, 24), rim_edge=(10, 10, 12),
                   face=(12, 12, 13), face_edge=(0, 0, 0))
    SLANT = math.tan(math.radians(7))

    def seg_polys(self, x, y, w, h, t):
        """Polygons of the 7 segments of a digit whose box is (x, y, w, h)."""
        gap = t * 0.18
        half = t / 2
        top, mid, bot = y + half, y + h / 2, y + h - half
        left, right = x + half, x + w - half

        def hseg(cy):
            l, r = left + gap, right - gap
            return [(l, cy), (l + half, cy - half), (r - half, cy - half),
                    (r, cy), (r - half, cy + half), (l + half, cy + half)]

        def vseg(cx, y0, y1):
            a, b = y0 + gap, y1 - gap
            return [(cx, a), (cx + half, a + half), (cx + half, b - half),
                    (cx, b), (cx - half, b - half), (cx - half, a + half)]

        polys = {"a": hseg(top), "g": hseg(mid), "d": hseg(bot),
                 "f": vseg(left, top, mid), "b": vseg(right, top, mid),
                 "e": vseg(left, mid, bot), "c": vseg(right, mid, bot)}
        base = y + h  # slant: shift x by the height above the baseline
        return {k: [(px + (base - py) * self.SLANT, py) for px, py in v]
                for k, v in polys.items()}

    def render(self, size, t, seconds=True, h24=True, colour="red", blink=True, edit=False,
               tz="", label=""):
        img = self.static_layer(size, edit).copy()
        margin, pw, ph, W, H = self.layout(size)
        lt = local_struct(t, tz)

        if h24:
            hh = f"{lt.tm_hour:02d}"
        else:
            hh = f"{lt.tm_hour % 12 or 12:>2d}"       # blank leading digit, like old clocks
        mm, sec = f"{lt.tm_min:02d}", f"{lt.tm_sec:02d}"
        colon_on = (t % 1 < 0.5) if blink else True

        # --- layout in final pixels, then scaled up for drawing
        dh = ph * (0.46 if label else 0.58)   # main digit height
        dw = dh * 0.50
        th = dh * 0.14                 # segment thickness
        sp = dw * 0.30                 # space between digits
        cw = dw * 0.80                 # colon slot
        sdh, sdw = dh * 0.50, dw * 0.50
        sth, ssp = th * 0.55, sp * 0.5
        right_w = 0
        if seconds:
            right_w = 2 * sdw + ssp
        elif not h24:
            right_w = sdw * 1.6
        gap_r = sp * 1.2 if right_w else 0
        total = 4 * dw + 2 * sp + 2 * cw + gap_r + right_w
        scale = min(1.0, pw * 0.84 / total)
        dh, dw, th, sp, cw, sdh, sdw, sth, ssp, gap_r, right_w, total = (
            v * scale for v in (dh, dw, th, sp, cw, sdh, sdw, sth, ssp, gap_r, right_w, total))

        ss = 3
        lit = Image.new("L", (W * ss, H * ss), 0)
        dim = Image.new("L", (W * ss, H * ss), 0)
        dl, dd = ImageDraw.Draw(lit), ImageDraw.Draw(dim)

        def digit(ch, x, y, w, h, t_):
            polys = self.seg_polys(x * ss, y * ss, w * ss, h * ss, t_ * ss)
            on = SEGMENTS[ch]
            for k, poly in polys.items():
                (dl if k in on else dd).polygon(poly, fill=255)

        def dot(x, y, r, on):
            (dl if on else dd).ellipse(((x - r) * ss, (y - r) * ss, (x + r) * ss, (y + r) * ss),
                                       fill=255)

        x = margin + pw / 2 - total / 2 + dh * self.SLANT * 0.4
        y = margin + ph * (0.42 if label else 0.5) - dh / 2
        digit(hh[0], x, y, dw, dh, th); x += dw + sp
        digit(hh[1], x, y, dw, dh, th); x += dw
        # colon (dots slanted like the digits)
        cx = x + cw / 2
        for fy in (0.32, 0.70):
            py = y + dh * fy
            dot(cx + (y + dh - py) * self.SLANT, py, th * 0.5, colon_on)
        x += cw
        digit(mm[0], x, y, dw, dh, th); x += dw + sp
        digit(mm[1], x, y, dw, dh, th); x += dw + gap_r

        if seconds:
            sy = y + dh - sdh
            digit(sec[0], x, sy, sdw, sdh, sth)
            digit(sec[1], x + sdw + ssp, sy, sdw, sdh, sth)
        if not h24:   # AM / PM indicator lamps above the seconds
            f = self.font("time", max(6, round(dh * 0.17)))
            pm = lt.tm_hour >= 12
            ix = x + dh * 0.1
            for lamp, on, fy in (("AM", not pm, 0.02), ("PM", pm, 0.22)):
                (dl if on else dd).text((ix * ss, (y + dh * fy) * ss), lamp,
                                        font=self.font("time", max(6, round(dh * 0.17 * ss))),
                                        fill=255)

        lit = lit.resize((W, H), Image.LANCZOS)
        dim = dim.resize((W, H), Image.LANCZOS)

        col = LED_COLOURS.get(colour, LED_COLOURS["red"])
        # unlit segments: faint ghost of the colour
        ghost = Image.new("RGBA", (W, H), col + (0,))
        ghost.putalpha(dim.point(lambda v: v * 0.10))
        img = Image.alpha_composite(img, ghost)
        # glow
        glow = Image.new("RGBA", (W, H), col + (0,))
        glow.putalpha(lit.filter(ImageFilter.GaussianBlur(max(1, th * 0.9))).point(lambda v: v * 0.7))
        img = Image.alpha_composite(img, glow)
        # lit segments, with a slightly brighter core
        on = Image.new("RGBA", (W, H), col + (0,))
        on.putalpha(lit)
        img = Image.alpha_composite(img, on)
        core_col = tuple(min(255, c + 90) for c in col)
        core = Image.new("RGBA", (W, H), core_col + (0,))
        core.putalpha(lit.filter(ImageFilter.MinFilter(3)).point(lambda v: v * 0.45))
        img = Image.alpha_composite(img, core)
        if label:
            ImageDraw.Draw(img).text((margin + pw / 2, margin + ph * 0.83), label.upper(),
                                     fill=tuple(int(c * 0.75) for c in col),
                                     font=self.font("time", max(6, round(ph * 0.13))), anchor="mm")
        return img


# ---------------------------------------------------------------- Windows API
if IS_WIN:
    from ctypes import wintypes as wt

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                    ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                    ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                    ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

    # Explicit signatures so 64-bit handles are not truncated
    user32.GetDC.restype = wt.HDC
    user32.GetDC.argtypes = [wt.HWND]
    user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    user32.GetAncestor.restype = wt.HWND
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    user32.SetWindowLongW.restype = ctypes.c_long
    user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
    user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wt.UINT]
    user32.UpdateLayeredWindow.argtypes = [
        wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE),
        wt.HDC, ctypes.POINTER(wt.POINT), wt.COLORREF,
        ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateDIBSection.restype = wt.HBITMAP
    gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT,
                                       ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
    gdi32.SelectObject.restype = wt.HGDIOBJ
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wt.HDC]

    GWL_EXSTYLE = -20
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_LAYERED = 0x00080000
    WS_EX_NOACTIVATE = 0x08000000
    GA_ROOT = 2
    ULW_ALPHA = 2
    AC_SRC_ALPHA = 1
    SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x1, 0x4, 0x10
    WM_HOTKEY = 0x0312
    VK_CONTROL = 0x11
    user32.GetAsyncKeyState.restype = ctypes.c_short
    VK_UP, VK_DOWN = 0x26, 0x28
    MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000

    def update_layered(hwnd, img, x, y, alpha):
        """Show an RGBA Pillow image as the window's content (per-pixel alpha)."""
        w, h = img.size
        r, g, b, a = img.convert("RGBa").split()        # premultiplied alpha
        data = Image.merge("RGBA", (b, g, r, a)).tobytes()  # BGRA byte order

        hdc_screen = user32.GetDC(None)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h                     # top-down rows
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc_screen, ctypes.byref(bmi), 0,
                                      ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, data, len(data))
        old = gdi32.SelectObject(hdc_mem, hbmp)
        blend = BLENDFUNCTION(0, 0, max(0, min(255, int(alpha * 255))), AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(wt.POINT(x, y)),
                                   ctypes.byref(wt.SIZE(w, h)), hdc_mem,
                                   ctypes.byref(wt.POINT(0, 0)), 0,
                                   ctypes.byref(blend), ULW_ALPHA)
        gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)

    def hotkey_listener(q):
        """Register global hotkeys and forward them to the Tk thread."""
        mods = MOD_ALT | MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT
        ok1 = user32.RegisterHotKey(None, 1, mods, ord("C"))
        ok2 = user32.RegisterHotKey(None, 2, mods, ord("Q"))
        ok3 = user32.RegisterHotKey(None, 3, mods & ~MOD_NOREPEAT, VK_UP)
        ok4 = user32.RegisterHotKey(None, 4, mods & ~MOD_NOREPEAT, VK_DOWN)
        ok5 = user32.RegisterHotKey(None, 5, mods, ord("D"))
        if not (ok1 and ok2 and ok3 and ok4 and ok5):
            q.put("hotkey_error")
        names = {1: "edit", 2: "quit", 3: "bigger", 4: "smaller", 5: "style"}
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in names:
                q.put(names[msg.wParam])


def load_config():
    """Returns a list of clock settings. Old single-clock files are migrated."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    if "clocks" in data:
        clocks = data["clocks"]
    elif data:
        clocks = [data]                     # file from the single-clock version
    else:
        clocks = [{}]
    return [dict(DEFAULTS, **c) for c in clocks] or [dict(DEFAULTS)]


# ---------------------------------------------------------------- program files
def app_icon_path():
    """desk_clock.ico next to the program, else the icon inside the .exe."""
    ico = os.path.join(APP_DIR, "desk_clock.ico")
    if os.path.exists(ico):
        return ico
    if FROZEN:
        return sys.executable                 # Tk can read the exe's own icon
    return None


def pythonw_exe():
    folder, name = os.path.split(sys.executable)
    if name.lower() == "python.exe":
        candidate = os.path.join(folder, "pythonw.exe")
        if os.path.exists(candidate):
            return candidate
    return sys.executable


def autostart_command():
    if FROZEN:
        return f'"{SCRIPT_PATH}"'
    return f'"{pythonw_exe()}" "{SCRIPT_PATH}"'


def autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, RUN_VALUE)[0])
    except OSError:
        return False


def set_autostart(enabled):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_VALUE)
                except FileNotFoundError:
                    pass
    except OSError as err:
        from tkinter import messagebox
        messagebox.showerror(APP_NAME, f"Could not change the startup entry:\n{err}")


def message_box(text, icon=0x40):
    """Native message box usable before Tk starts (0x40 info, 0x10 error)."""
    if IS_WIN:
        ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, icon)
    else:
        print(text)


def selftest(out=None):
    """Renders every style in another time zone. Exit code 0 = OK.
    CI runs it on the built .exe to check that Pillow and tzdata are bundled."""
    t = time.time()
    from updater import parse_version         # raises if the updater is missing
    if parse_version("v1.2.3") != (1, 2, 3):
        raise RuntimeError("updater.parse_version is broken")
    get_zone("Asia/Tokyo")                    # raises if tzdata is missing
    tokyo = datetime.fromtimestamp(t, get_zone("Asia/Tokyo")).utcoffset()
    if tokyo is None or tokyo.total_seconds() != 9 * 3600:
        raise RuntimeError(f"unexpected Tokyo offset: {tokyo}")
    imgs = [ClockRenderer().render(200, t, tz="America/New_York", label="New York"),
            DigitalRenderer().render(200, t, tz="Asia/Tokyo", label="Tokyo"),
            LedRenderer().render(200, t, tz="Europe/Paris", label="Paris", colour="green")]
    W = sum(i.width for i in imgs)
    H = max(i.height for i in imgs)
    sheet = Image.new("RGBA", (W, H), (235, 235, 235, 255))
    x = 0
    for i in imgs:
        sheet.alpha_composite(i, (x, (H - i.height) // 2))
        x += i.width
    if out:
        sheet.save(out)
    return 0


# ---------------------------------------------------------------- the app
class App:
    """Owns the hidden Tk root, the global hotkeys and all clock windows."""

    def __init__(self, smoke=False):
        import tkinter as tk
        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        icon = app_icon_path()
        if icon:                              # used by dialogs and message boxes
            try:
                self.root.iconbitmap(default=icon)
            except Exception:
                pass
        self.events = queue.Queue()
        self.edit = False
        self.smoke = smoke
        self.errors = []
        if smoke:                             # record errors from Tk callbacks
            self.root.report_callback_exception = \
                lambda *exc: self.errors.append("".join(traceback.format_exception(*exc)))
        # Created before the clocks: their menus refer to it
        from updater import Updater
        # quit_app goes through the event queue: the updater runs in a thread
        self.updater = Updater(APP_NAME, REPO, __version__, INSTALLER_NAME,
                               UPDATE_STATE_PATH, lambda: self.events.put("quit"))
        self.clocks = []
        for cfg in load_config():
            self.clocks.append(ClockWindow(self, cfg))
        threading.Thread(target=hotkey_listener, args=(self.events,), daemon=True).start()
        if not smoke:                         # no network calls or dialogs in CI
            self.updater.start_daily_check(on_start=True)
        self.poll_events()
        self.poll_ctrl()
        self.keep_on_top()

    # ----- shared actions -----
    def save(self):
        data = {"clocks": [c.snapshot() for c in self.clocks]}
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def quit(self):
        self.save()
        self.root.destroy()

    def set_edit(self, on):
        self.edit = on
        for c in self.clocks:
            c.set_edit(on)
        if not on:
            self.save()

    def add_clock(self, source):
        cfg = source.snapshot()
        W, H = source.window_size()
        cfg["x"] = max(0, source.x - W - 10)
        cfg["tz"], cfg["label"] = "UTC", "UTC"
        clock = ClockWindow(self, cfg)
        self.clocks.append(clock)
        if self.edit:
            clock.set_edit(True)
        self.save()
        clock.show_flash("UTC")

    def remove_clock(self, clock):
        if len(self.clocks) == 1:
            self.quit()
            return
        self.clocks.remove(clock)
        clock.win.destroy()
        self.save()

    def targets(self):
        """Clock under the mouse if any, else all clocks."""
        for c in self.clocks:
            if c.cursor_on_clock():
                return [c]
        return list(self.clocks)

    # ----- loops -----
    def poll_events(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev == "edit":
                    self.set_edit(not self.edit)
                elif ev == "quit":
                    self.quit()
                    return
                elif ev in ("bigger", "smaller"):
                    for c in self.targets():
                        c.resize(+10 if ev == "bigger" else -10)
                elif ev == "style":
                    order = ["analog", "digital", "led"]
                    for c in self.targets():
                        cur = c.cfg["style"]
                        c.set_style(order[(order.index(cur) + 1) % 3] if cur in order else "analog")
                elif ev == "hotkey_error" and not self.smoke:
                    from tkinter import messagebox
                    messagebox.showwarning(
                        "Desk clock",
                        "One of the Ctrl+Alt+Shift + C / Q / D / Up / Down hotkeys\n"
                        "is already used by another app.\n"
                        "Change the letters in hotkey_listener().")
        except queue.Empty:
            pass
        self.root.after(100, self.poll_events)

    def poll_ctrl(self):
        """Ctrl held over a clock: make it clickable until Ctrl is released."""
        ctrl = user32.GetAsyncKeyState(VK_CONTROL) & 0x8000
        for c in self.clocks:
            if not c.edit:
                c.set_ctrl_mode(bool(ctrl and c.cursor_on_clock()) or c.dragging)
        self.root.after(50, self.poll_ctrl)

    def keep_on_top(self):
        for c in self.clocks:
            c.win.attributes("-topmost", True)
        self.root.after(5000, self.keep_on_top)

    def run(self):
        self.root.mainloop()


class ClockWindow:
    """One clock: its own window, settings, time zone and menu."""

    def __init__(self, app, cfg):
        tk = app.tk
        self.app = app
        self.cfg = cfg
        self.analog, self.digital, self.led = ClockRenderer(), DigitalRenderer(), LedRenderer()
        self.edit = False
        self.ctrl_mode = False
        self.dragging = False
        self.alpha_mask = None
        self.flash = None
        self.drag_offset = (0, 0)
        if cfg["tz"]:
            try:
                get_zone(cfg["tz"])
            except ValueError:
                cfg["tz"] = ""

        self.win = tk.Toplevel(app.root)
        self.win.title("Desk clock")
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)

        W, H = self.window_size()
        if cfg["x"] is None:
            cfg["x"] = self.win.winfo_screenwidth() - W - 30
        self.x, self.y = int(cfg["x"]), int(cfg["y"])
        self.win.geometry(f"{W}x{H}+{self.x}+{self.y}")
        self.win.update_idletasks()
        self.hwnd = user32.GetAncestor(self.win.winfo_id(), GA_ROOT)
        self.set_styles(clickthrough=True)

        self.build_menu()
        w = self.win
        w.bind("<ButtonPress-1>", self.on_press)
        w.bind("<B1-Motion>", self.on_drag)
        w.bind("<ButtonRelease-1>", self.on_release)
        w.bind("<MouseWheel>", self.on_wheel)
        for k in ("<plus>", "<KP_Add>", "<equal>", "<Up>"):
            w.bind(k, lambda e: self.interactive() and self.resize(+10))
        for k in ("<minus>", "<KP_Subtract>", "<Down>"):
            w.bind(k, lambda e: self.interactive() and self.resize(-10))
        w.bind("<Button-3>", self.on_menu)
        w.bind("<Escape>", lambda e: self.app.edit and self.app.set_edit(False))
        w.bind("<Return>", lambda e: self.app.edit and self.app.set_edit(False))
        self.tick()

    def snapshot(self):
        cfg = dict(self.cfg)
        cfg["x"], cfg["y"] = self.x, self.y
        return cfg

    # ----- window -----
    def set_styles(self, clickthrough):
        style = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        style |= WS_EX_LAYERED | WS_EX_TOOLWINDOW
        if clickthrough:
            style |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        else:
            style &= ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, style)

    def window_size(self, size=None, style=None):
        size = size or self.cfg["size"]
        if (style or self.cfg["style"]) in ("digital", "led"):
            return DigitalRenderer.layout(size)[3:]
        _, W = ClockRenderer.layout(size)
        return W, W

    def present(self):
        if not self.win.winfo_exists():
            return
        c = self.cfg
        ring = self.interactive()
        t = time.time()
        if c["style"] == "led":
            img = self.led.render(c["size"], t, c["seconds"], c["h24"], c["led_colour"],
                                  c["blink"], ring, c["tz"], c["label"])
        elif c["style"] == "digital":
            img = self.digital.render(c["size"], t, c["seconds"], c["h24"], c["date"],
                                      ring, c["tz"], c["label"])
        else:
            img = self.analog.render(c["size"], t, c["seconds"], c["smooth"], ring,
                                     c["tz"], c["label"])
        self.alpha_mask = img.getchannel("A")
        if self.flash:
            d = ImageDraw.Draw(img)
            d.text((img.width / 2, img.height * 0.68), self.flash, fill=EDIT_RING,
                   font=load_font(max(10, c["size"] // 11)), anchor="mm")
        alpha = 1.0 if self.edit else c["alpha"]
        update_layered(self.hwnd, img, self.x, self.y, alpha)

    def tick(self):
        if not self.win.winfo_exists():
            return
        self.present()
        c = self.cfg
        if c["style"] == "analog" and c["smooth"] and c["seconds"]:
            delay = 50
        elif c["style"] == "led" and c["blink"]:
            delay = int((0.5 - time.time() % 0.5) * 1000) + 5
        else:
            delay = int((1 - time.time() % 1) * 1000) + 5
        self.win.after(delay, self.tick)

    def interactive(self):
        return self.edit or self.ctrl_mode

    def cursor_on_clock(self):
        if self.alpha_mask is None:
            return False
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        x, y = pt.x - self.x, pt.y - self.y
        m = self.alpha_mask
        return 0 <= x < m.width and 0 <= y < m.height and m.getpixel((x, y)) > 40

    def set_ctrl_mode(self, on):
        if on != self.ctrl_mode:
            self.ctrl_mode = on
            self.set_styles(clickthrough=not on)
            self.present()

    def set_edit(self, on):
        self.edit = on
        self.set_styles(clickthrough=not on)
        if on:
            user32.SetForegroundWindow(self.hwnd)
            self.win.focus_force()
        self.present()

    def show_flash(self, text):
        self.flash = text
        self.present()
        self.win.after(900, self.clear_flash)

    def clear_flash(self):
        self.flash = None
        self.present()

    # ----- mouse -----
    def on_press(self, e):
        if self.interactive():
            self.dragging = True
            self.drag_offset = (e.x_root - self.x, e.y_root - self.y)

    def on_release(self, e):
        if self.dragging:
            self.dragging = False
            self.app.save()

    def on_drag(self, e):
        if self.dragging:
            self.x = e.x_root - self.drag_offset[0]
            self.y = e.y_root - self.drag_offset[1]
            user32.SetWindowPos(self.hwnd, None, self.x, self.y, 0, 0,
                                SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)

    def on_wheel(self, e):
        if not self.interactive():
            return
        step = 1 if e.delta > 0 else -1
        if e.state & 0x0001:                       # Shift: opacity
            self.set_alpha(round(min(1.0, max(0.2, self.cfg["alpha"] + 0.05 * step)), 2))
        else:
            self.resize(10 * step)

    def on_menu(self, e):
        if self.interactive():
            self.var_tz.set(self.cfg["tz"])
            self.var_autostart.set(autostart_enabled())
            self.menu.tk_popup(e.x_root, e.y_root)

    # ----- settings -----
    def resize(self, delta=0, absolute=None):
        """Change the size, keeping the clock centred where it is."""
        old = self.cfg["size"]
        new = min(800, max(80, absolute if absolute else old + delta))
        if new == old:
            return
        W_old, H_old = self.window_size(old)
        W_new, H_new = self.window_size(new)
        self.x -= (W_new - W_old) // 2
        self.y -= (H_new - H_old) // 2
        self.cfg["size"] = new
        self.show_flash(f"{new} px")
        self.app.save()

    def set_style(self, style):
        if style == self.cfg["style"]:
            return
        W_old, H_old = self.window_size()
        W_new, H_new = self.window_size(style=style)
        self.x -= (W_new - W_old) // 2
        self.y -= (H_new - H_old) // 2
        self.cfg["style"] = style
        self.var_style.set(style)
        self.present()
        self.app.save()

    def set_alpha(self, a):
        self.cfg["alpha"] = a
        self.var_alpha.set(round(a * 100))   # moves the checkmark in the menu
        self.show_flash(f"{round(a * 100)} %")
        self.app.save()

    def set_timezone(self, tz, label=None):
        try:
            if tz:
                get_zone(tz)
        except ValueError as err:
            from tkinter import messagebox
            messagebox.showerror("Desk clock", str(err), parent=self.win)
            return False
        self.cfg["tz"] = tz
        self.cfg["label"] = default_label(tz) if label is None else label
        self.var_tz.set(tz)
        self.present()
        self.app.save()
        return True

    def choose_timezone_dialog(self):
        from tkinter import simpledialog
        tz = simpledialog.askstring(
            "Time zone", "IANA time zone (e.g. Europe/Paris, America/New_York, Asia/Tokyo).\n"
                         "Leave empty for this PC's time zone.",
            initialvalue=self.cfg["tz"], parent=self.win)
        if tz is not None:
            self.set_timezone(tz.strip())

    def edit_label_dialog(self):
        from tkinter import simpledialog
        label = simpledialog.askstring("Label", "Text shown on this clock (empty = none):",
                                       initialvalue=self.cfg["label"], parent=self.win)
        if label is not None:
            self.cfg["label"] = label.strip()
            self.present()
            self.app.save()

    def build_menu(self):
        tk = self.app.tk
        c = self.cfg
        self.var_seconds = tk.BooleanVar(value=c["seconds"])
        self.var_smooth = tk.BooleanVar(value=c["smooth"])
        self.var_style = tk.StringVar(value=c["style"])
        self.var_h24 = tk.BooleanVar(value=c["h24"])
        self.var_date = tk.BooleanVar(value=c["date"])
        self.var_led = tk.StringVar(value=c["led_colour"])
        self.var_blink = tk.BooleanVar(value=c["blink"])
        self.var_alpha = tk.IntVar(value=round(c["alpha"] * 100))
        self.var_tz = tk.StringVar(value=c["tz"])

        m = tk.Menu(self.win, tearoff=0)
        for label, value in (("Analog", "analog"), ("Digital", "digital"), ("LED", "led")):
            m.add_radiobutton(label=label, value=value, variable=self.var_style,
                              command=lambda: self.set_style(self.var_style.get()))
        lc = tk.Menu(m, tearoff=0)
        for name in LED_COLOURS:
            lc.add_radiobutton(label=name.capitalize(), value=name, variable=self.var_led,
                               command=self.on_options)
        m.add_cascade(label="LED colour", menu=lc)
        m.add_separator()

        tzm = tk.Menu(m, tearoff=0)
        for label, tz in TZ_PRESETS:
            tzm.add_radiobutton(label=label, value=tz, variable=self.var_tz,
                                command=lambda z=tz: self.set_timezone(z))
        tzm.add_separator()
        tzm.add_command(label="Other...", command=self.choose_timezone_dialog)
        m.add_cascade(label="Time zone", menu=tzm)
        m.add_command(label="Label...", command=self.edit_label_dialog)
        m.add_separator()

        m.add_checkbutton(label="Seconds", variable=self.var_seconds, command=self.on_options)
        m.add_checkbutton(label="Smooth sweep (analog)", variable=self.var_smooth,
                          command=self.on_options)
        m.add_checkbutton(label="24-hour (digital, LED)", variable=self.var_h24,
                          command=self.on_options)
        m.add_checkbutton(label="Date (digital)", variable=self.var_date, command=self.on_options)
        m.add_checkbutton(label="Blinking colon (LED)", variable=self.var_blink,
                          command=self.on_options)

        op = tk.Menu(m, tearoff=0)
        for pct in (100, 90, 85, 80, 75, 70, 60, 50, 40, 30):
            op.add_radiobutton(label=f"{pct} %", value=pct, variable=self.var_alpha,
                               command=lambda p=pct: self.set_alpha(p / 100))
        m.add_cascade(label="Opacity when locked", menu=op)
        sz = tk.Menu(m, tearoff=0)
        sz.add_command(label="Bigger  (+)", command=lambda: self.resize(+20))
        sz.add_command(label="Smaller  (-)", command=lambda: self.resize(-20))
        sz.add_separator()
        for px in (100, 150, 200, 250, 300, 400, 500):
            sz.add_command(label=f"{px} px", command=lambda p=px: self.resize(absolute=p))
        m.add_cascade(label="Size", menu=sz)
        m.add_separator()
        m.add_command(label="New clock", command=lambda: self.app.add_clock(self))
        m.add_command(label="Close this clock", command=lambda: self.app.remove_clock(self))
        m.add_separator()
        self.var_autostart = tk.BooleanVar(value=autostart_enabled())
        m.add_checkbutton(label="Start with Windows", variable=self.var_autostart,
                          command=lambda: set_autostart(self.var_autostart.get()))
        m.add_separator()
        m.add_command(label="Lock all  (Esc)", command=lambda: self.app.set_edit(False))
        m.add_command(label=f"Check for updates...  ({__version__})",
                      command=lambda: self.app.updater.check_in_background())
        m.add_command(label="Quit", command=self.app.quit)
        self.menu = m

    def on_options(self):
        c = self.cfg
        c["seconds"] = self.var_seconds.get()
        c["smooth"] = self.var_smooth.get()
        c["h24"] = self.var_h24.get()
        c["date"] = self.var_date.get()
        c["led_colour"] = self.var_led.get()
        c["blink"] = self.var_blink.get()
        self.present()
        self.app.save()


# ---------------------------------------------------------------- entry point
def run_app():
    try:  # date in the Windows language (e.g. "dim. 20 déc. 2026")
        import locale
        locale.setlocale(locale.LC_TIME, "")
    except Exception:
        pass
    try:  # crisp rendering on high-DPI screens
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    # Single instance: a second launch just exits
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wt.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == 183:        # ERROR_ALREADY_EXISTS
        message_box("Desk Clock is already running.\n\n"
                    "Hold Ctrl and right-click a clock to open its menu.")
        return
    try:
        App().run()
    finally:
        kernel32.CloseHandle(mutex)


def smoketest():
    """Starts the real app for a few seconds with a throwaway settings file,
    exercises styles, edit mode, a second clock and the menus, then quits.
    Exit code 0 = OK. CI runs it on the built .exe: --selftest only draws
    the clocks and missed a crash in App.__init__."""
    global CONFIG_PATH, UPDATE_STATE_PATH
    import tempfile
    tmp = tempfile.mkdtemp(prefix="deskclock-smoke-")
    CONFIG_PATH = os.path.join(tmp, "desk_clock.json")
    UPDATE_STATE_PATH = os.path.join(tmp, "desk_clock_update.json")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    app = App(smoke=True)

    def exercise():
        c = app.clocks[0]
        for style in ("digital", "led", "analog"):
            c.set_style(style)
        c.resize(+20)
        c.set_timezone("Asia/Tokyo")
        app.set_edit(True)
        app.set_edit(False)
        app.add_clock(c)
        for clock in app.clocks:
            clock.present()
            if not clock.menu.index("end"):
                raise RuntimeError("empty menu")
        app.remove_clock(app.clocks[-1])

    def step():
        try:
            exercise()
        except Exception:
            app.errors.append(traceback.format_exc())
        app.root.after(1500, app.quit)

    app.root.after(1000, step)
    app.run()
    if not os.path.exists(CONFIG_PATH):
        app.errors.append("settings file was not written")
    if app.errors:
        log = os.path.join(os.getcwd(), "smoketest-errors.txt")
        with open(log, "w", encoding="utf-8") as f:
            f.write("\n\n".join(app.errors))
        if sys.stderr:
            print("\n\n".join(app.errors), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) >= 2 and args[0] == "--preview":
        size = int(args[2]) if len(args) > 2 else 200
        t = time.mktime((2026, 1, 1, 10, 9, 37, 0, 0, -1))
        if len(args) > 3 and args[3].startswith("led"):
            colour = args[3].split("-")[1] if "-" in args[3] else "red"
            LedRenderer().render(size, t, colour=colour).save(args[1])
        elif len(args) > 3 and args[3] == "digital":
            DigitalRenderer().render(size, t).save(args[1])
        else:
            ClockRenderer().render(size, t).save(args[1])
    elif args and args[0] == "--selftest":
        try:
            sys.exit(selftest(args[1] if len(args) > 1 else None))
        except Exception as err:
            if sys.stderr:
                print(f"selftest failed: {err!r}", file=sys.stderr)
            sys.exit(1)
    elif args and args[0] == "--smoketest":
        try:
            sys.exit(smoketest())
        except Exception:
            with open("smoketest-errors.txt", "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
            sys.exit(1)
    elif not IS_WIN:
        sys.exit("desk_clock needs Windows (use --preview out.png to render an image).")
    else:
        run_app()
