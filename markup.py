"""Markup document: vector marks and a crop over a screenshot, with undo/redo,
and one pure function, render(), that draws any region of it at any scale.

No Tk here, so it can be tested headless. All mark coordinates are in pixels
of the original (uncropped) screenshot. The screenshot itself is never
changed: marks are only painted onto copies made by render().

render() draws a box given in *output* pixels: the document (the cropped
screenshot) scaled by `scale` is an integer grid round(W*scale) x
round(H*scale), and the box is a rectangle of that grid. The viewer renders
its visible area this way; export renders the whole document at scale 1.
"""
import math
import os
import sys
from itertools import count

from PIL import Image, ImageChops, ImageDraw, ImageFont

PALETTE = [
    ("Black", "#1f1f1f"), ("Red", "#e5352b"), ("Orange", "#f58220"),
    ("Yellow", "#ffe600"), ("Green", "#2fa84f"), ("Blue", "#1e6fd9"),
    ("Purple", "#8e44c9"), ("Pink", "#ff5fa8"), ("White", "#ffffff"),
]
# Thin / medium / thick, in image pixels at 100% display scale.
SIZES = {"pen": (3, 5, 9), "highlighter": (16, 28, 44), "shapes": (3, 5, 9),
         "text": (18, 28, 40)}
SHAPES = ("arrow", "line", "rect", "oval")
KINDS = ("pen", "highlighter", "text") + SHAPES


def hex_rgb(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def highlight_tint(color):
    """The colour a highlighter multiplies the page by: the pen colour washed
    towards white until it is light enough that dark text stays readable."""
    r, g, b = hex_rgb(color)
    f = 0.25
    while True:
        t = tuple(round(v + (255 - v) * f) for v in (r, g, b))
        if 0.299 * t[0] + 0.587 * t[1] + 0.114 * t[2] >= 150 or f >= 1:
            return t
        f += 0.05


# ------------------------------------------------------------------ fonts
_FONT_FILES = (["segoeuib.ttf", "arialbd.ttf"] if sys.platform.startswith("win")
               else []) + ["DejaVuSans-Bold.ttf", "Arial Bold.ttf"]
_font_cache = {}


def _font_path():
    if "path" in _font_cache:
        return _font_cache["path"]
    dirs = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
            "/usr/share/fonts/truetype/dejavu", "/Library/Fonts",
            "/System/Library/Fonts/Supplemental"]
    found = None
    for name in _FONT_FILES:
        for d in dirs:
            p = os.path.join(d, name)
            if os.path.exists(p):
                found = p
                break
        if found:
            break
    if not found:
        for name in _FONT_FILES:          # let FreeType search its own paths
            try:
                ImageFont.truetype(name, 10)
                found = name
                break
            except OSError:
                pass
    _font_cache["path"] = found
    return found


def text_font(px):
    """Bold UI font at `px` pixels (cached)."""
    px = max(1, int(round(px)))
    f = _font_cache.get(px)
    if f is None:
        path = _font_path()
        f = (ImageFont.truetype(path, px) if path
             else ImageFont.load_default(px))
        _font_cache[px] = f
    return f


# ------------------------------------------------------------------ marks
class Mark:
    """One mark. Immutable once made.

    kind:   pen, highlighter, arrow, line, rect, oval, text
    points: [(x, y), ...] in image pixels. Shapes have two (start, end);
            text has one, the left end of the line's vertical middle.
    color:  "#rrggbb"
    width:  stroke width in image pixels (text: font size in pixels)
    text:   the note, for text marks
    """
    __slots__ = ("kind", "points", "color", "width", "text", "_bbox")

    def __init__(self, kind, points, color, width, text=None):
        assert kind in KINDS, kind
        self.kind = kind
        self.points = tuple((float(x), float(y)) for x, y in points)
        self.color = color
        self.width = float(width)
        self.text = text
        self._bbox = None

    def __repr__(self):
        return f"Mark({self.kind}, {len(self.points)} pts, {self.color})"

    def head_length(self):
        return 10 + 2.6 * self.width

    def bbox(self):
        """(x0, y0, x1, y1) in image pixels, covering everything drawn."""
        if self._bbox is None:
            if self.kind == "text":
                x, y = self.points[0]
                l, t, r, b = text_font(self.width).getbbox(self.text or " ",
                                                           anchor="lm")
                self._bbox = (x + l - 2, y + t - 2, x + r + 2, y + b + 2)
            else:
                xs = [p[0] for p in self.points]
                ys = [p[1] for p in self.points]
                pad = self.width / 2 + 2
                if self.kind == "highlighter":
                    pad = self.width * 0.75 + 2     # square caps reach out
                if self.kind == "arrow":
                    pad += self.head_length()
                self._bbox = (min(xs) - pad, min(ys) - pad,
                              max(xs) + pad, max(ys) + pad)
        return self._bbox

    def distance(self, x, y):
        """How far (x, y) is from the visible ink, in image pixels."""
        if self.kind == "text":
            x0, y0, x1, y1 = self.bbox()
            dx = max(x0 - x, 0, x - x1)
            dy = max(y0 - y, 0, y - y1)
            return math.hypot(dx, dy)
        half = self.width / 2
        if self.kind in ("rect", "oval"):
            (ax, ay), (bx, by) = self.points
            x0, x1 = sorted((ax, bx))
            y0, y1 = sorted((ay, by))
            if self.kind == "rect":
                inside = x0 <= x <= x1 and y0 <= y <= y1
                if inside:
                    d = min(x - x0, x1 - x, y - y0, y1 - y)
                else:
                    d = math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1))
                return max(0.0, d - half)
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            rx, ry = max((x1 - x0) / 2, 0.5), max((y1 - y0) / 2, 0.5)
            # Approximate distance to the ellipse outline.
            ang = math.atan2((y - cy) / ry, (x - cx) / rx)
            ex, ey = cx + rx * math.cos(ang), cy + ry * math.sin(ang)
            return max(0.0, math.hypot(x - ex, y - ey) - half)
        pts = self.points
        if len(pts) == 1:
            return max(0.0, math.hypot(x - pts[0][0], y - pts[0][1]) - half)
        best = min(_seg_dist(x, y, pts[i], pts[i + 1])
                   for i in range(len(pts) - 1))
        if self.kind == "arrow":
            best = min(best, math.hypot(x - pts[-1][0], y - pts[-1][1])
                       - self.head_length() / 2)
        return max(0.0, best - half)


def _seg_dist(x, y, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0 if L == 0 else max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / L))
    return math.hypot(x - (ax + t * dx), y - (ay + t * dy))


def smooth_stroke(points, min_step=1.5):
    """Drop points closer than min_step, then one pass of Chaikin smoothing
    (endpoints kept), so freehand strokes look clean without lagging."""
    out = []
    for p in points:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) >= min_step:
            out.append(p)
    if points and out[-1] != points[-1]:
        out.append(points[-1])
    if len(out) < 3:
        return out
    sm = [out[0]]
    for (ax, ay), (bx, by) in zip(out, out[1:]):
        sm.append((0.75 * ax + 0.25 * bx, 0.75 * ay + 0.25 * by))
        sm.append((0.25 * ax + 0.75 * bx, 0.25 * ay + 0.75 * by))
    sm.append(out[-1])
    return sm


def constrain(kind, a, b):
    """Shift held: squares, circles and lines in 45-degree steps."""
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    if kind in ("rect", "oval"):
        s = max(abs(dx), abs(dy))
        return (ax + math.copysign(s, dx or 1), ay + math.copysign(s, dy or 1))
    ang = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
    L = math.hypot(dx, dy)
    if abs(math.cos(ang)) > 0.5 and abs(math.sin(ang)) > 0.5:
        L = (abs(dx) + abs(dy)) / 2 * math.sqrt(2)
    return (ax + L * math.cos(ang), ay + L * math.sin(ang))


# ----------------------------------------------------------------- render
def doc_size(base, crop):
    if crop:
        return (int(crop[2] - crop[0]), int(crop[3] - crop[1]))
    return base.size


def scaled_size(base, crop, scale):
    w, h = doc_size(base, crop)
    return max(1, round(w * scale)), max(1, round(h * scale))


def pick_filter(scale):
    if scale >= 2:
        return Image.NEAREST
    if scale > 1:
        return Image.BILINEAR
    if scale == 1:
        return None
    return Image.BOX


def render(base, marks, crop, box, scale, pyramid=()):
    """Draw box (x0, y0, x1, y1), in output pixels of the document scaled by
    `scale`, as a new RGB image of the box's size.

    pyramid: optional [(factor, image reduced by that factor), ...] used
    instead of the full image when zoomed out, so far less is resampled."""
    x0, y0, x1, y1 = (int(v) for v in box)
    w, h = x1 - x0, y1 - y0
    cx, cy = (crop[0], crop[1]) if crop else (0, 0)
    W, H = doc_size(base, crop)
    # Base pixels.
    if scale == 1:
        out = base.crop((x0 + cx, y0 + cy, x1 + cx, y1 + cy))
    else:
        src = (cx + x0 / scale, cy + y0 / scale,
               cx + min(x1 / scale, W), cy + min(y1 / scale, H))
        img, f = base, 1
        for factor, reduced in pyramid:
            if scale * factor <= 1.0 and factor > f:
                img, f = reduced, factor
        if f > 1:
            src = tuple(min(v / f, lim) for v, lim in
                        zip(src, (img.width, img.height) * 2))
        out = img.resize((w, h), pick_filter(scale), box=src)
    if out.mode != "RGB":
        out = out.convert("RGB")
    for m in marks:
        _draw_mark(out, m, cx, cy, x0, y0, scale)
    return out


def _supersample(mark, scale):
    bx0, by0, bx1, by1 = mark.bbox()
    area = (bx1 - bx0) * (by1 - by0) * scale * scale
    return 4 if area <= 400_000 else 3 if area <= 1_500_000 else 2


def _draw_mark(out, m, cx, cy, ox, oy, scale):
    """Paint mark m onto `out`, whose top-left is output pixel (ox, oy)."""
    w, h = out.size
    if m.kind == "text":
        _draw_text(out, m, cx, cy, ox, oy, scale)
        return
    bx0, by0, bx1, by1 = m.bbox()
    # The mark's area in output pixels, clipped to this region.
    ix0 = max(math.floor((bx0 - cx) * scale) - ox, 0)
    iy0 = max(math.floor((by0 - cy) * scale) - oy, 0)
    ix1 = min(math.ceil((bx1 - cx) * scale) - ox, w)
    iy1 = min(math.ceil((by1 - cy) * scale) - oy, h)
    if ix1 <= ix0 or iy1 <= iy0:
        return
    ss = _supersample(m, scale)
    mw, mh = ix1 - ix0, iy1 - iy0
    big = Image.new("L", (mw * ss, mh * ss), 0)
    d = ImageDraw.Draw(big)
    k = scale * ss
    offx, offy = (ox + ix0) * ss, (oy + iy0) * ss

    def tr(p):
        return ((p[0] - cx) * k - offx, (p[1] - cy) * k - offy)

    pts = [tr(p) for p in m.points]
    lw = max(1.0, m.width * k)
    if m.kind == "pen":
        _round_polyline(d, pts, lw)
    elif m.kind == "highlighter":
        _square_polyline(d, pts, lw)
    elif m.kind == "line":
        _round_polyline(d, pts, lw)
    elif m.kind == "arrow":
        _arrow(d, pts[0], pts[1], lw, m.head_length() * k)
    elif m.kind == "rect":
        (ax, ay), (bx, by) = pts
        ax, bx = sorted((ax, bx))
        ay, by = sorted((ay, by))
        hw = lw / 2
        d.rectangle((ax - hw, ay - hw, bx + hw, by + hw), outline=255,
                    width=max(1, round(lw)))
    elif m.kind == "oval":
        (ax, ay), (bx, by) = pts
        ax, bx = sorted((ax, bx))
        ay, by = sorted((ay, by))
        hw = lw / 2
        d.ellipse((ax - hw, ay - hw, bx + hw, by + hw), outline=255,
                  width=max(1, round(lw)))
    mask = big.reduce(ss) if ss > 1 else big
    box = (ix0, iy0, ix1, iy1)
    if m.kind == "highlighter":
        region = out.crop(box)
        if m.color.lower() == "#ffffff":
            painted = ImageChops.screen(region, Image.new("RGB", region.size,
                                                          (120, 120, 120)))
        else:
            painted = ImageChops.multiply(
                region, Image.new("RGB", region.size, highlight_tint(m.color)))
        out.paste(painted, box, mask)
    else:
        out.paste(hex_rgb(m.color), box, mask)


def _round_polyline(d, pts, lw):
    r = lw / 2
    if len(pts) == 1 or all(p == pts[0] for p in pts):
        x, y = pts[0]
        d.ellipse((x - r, y - r, x + r, y + r), fill=255)
        return
    d.line(pts, fill=255, width=max(1, round(lw)), joint="curve")
    for x, y in (pts[0], pts[-1]):
        d.ellipse((x - r, y - r, x + r, y + r), fill=255)


def _square_polyline(d, pts, lw):
    r = lw / 2
    if len(pts) == 1 or all(p == pts[0] for p in pts):
        x, y = pts[0]
        d.rectangle((x - r, y - r, x + r, y + r), fill=255)
        return
    pts = list(pts)
    # Square caps: extend both ends by half the width.
    for i, j in ((0, 1), (-1, -2)):
        k = j
        while abs(k) < len(pts) and pts[k] == pts[i]:
            k += 1 if j > 0 else -1
        (ax, ay), (bx, by) = pts[i], pts[k]
        L = math.hypot(ax - bx, ay - by) or 1
        pts[i] = (ax + (ax - bx) / L * r, ay + (ay - by) / L * r)
    d.line(pts, fill=255, width=max(1, round(lw)), joint="curve")


def _arrow(d, a, b, lw, head):
    (ax, ay), (bx, by) = a, b
    L = math.hypot(bx - ax, by - ay)
    if L < 0.5:
        _round_polyline(d, [a], lw)
        return
    head = min(head, L)
    ux, uy = (bx - ax) / L, (by - ay) / L
    px, py = -uy, ux
    hw = head * 0.55
    base_x, base_y = bx - ux * head, by - uy * head
    shaft_end = (bx - ux * head * 0.6, by - uy * head * 0.6)
    _round_polyline(d, [a, shaft_end], lw)
    d.polygon([(bx, by), (base_x + px * hw, base_y + py * hw),
               (base_x - px * hw, base_y - py * hw)], fill=255)


def _draw_text(out, m, cx, cy, ox, oy, scale):
    font = text_font(m.width * scale)
    x = (m.points[0][0] - cx) * scale - ox
    y = (m.points[0][1] - cy) * scale - oy
    l, t, r, b = font.getbbox(m.text or "", anchor="lm")
    w, h = out.size
    ix0, iy0 = max(math.floor(x + l) - 2, 0), max(math.floor(y + t) - 2, 0)
    ix1, iy1 = min(math.ceil(x + r) + 2, w), min(math.ceil(y + b) + 2, h)
    if ix1 <= ix0 or iy1 <= iy0 or not m.text:
        return
    mask = Image.new("L", (ix1 - ix0, iy1 - iy0), 0)
    # Whole-pixel origin, so a region renders the same wherever it is cut.
    ImageDraw.Draw(mask).text((round(x) - ix0, round(y) - iy0), m.text,
                              fill=255, font=font, anchor="lm")
    out.paste(hex_rgb(m.color), (ix0, iy0, ix1, iy1), mask)


# --------------------------------------------------------------- document
_ids = count(1)


class Document:
    """A screenshot plus marks and crop, with unlimited undo/redo.

    Every change pushes a new state (marks tuple, crop); a state's id lets
    the editor tell whether anything changed since the last Save or Copy,
    even after undoing back to it."""

    def __init__(self, base):
        if base.mode not in ("RGB", "L"):
            if "A" in base.mode or base.mode == "P":
                bg = Image.new("RGB", base.size, "white")
                rgba = base.convert("RGBA")
                bg.paste(rgba, mask=rgba.getchannel("A"))
                base = bg
            else:
                base = base.convert("RGB")
        self.base = base
        self._pyramid = None
        self._states = [((), None, next(_ids))]
        self._pos = 0

    # state
    @property
    def marks(self):
        return self._states[self._pos][0]

    @property
    def crop(self):
        return self._states[self._pos][1]

    @property
    def state_id(self):
        return self._states[self._pos][2]

    @property
    def size(self):
        return doc_size(self.base, self.crop)

    @property
    def offset(self):
        c = self.crop
        return (c[0], c[1]) if c else (0, 0)

    def has_edits(self):
        return bool(self.marks) or self.crop is not None

    def can_undo(self):
        return self._pos > 0

    def can_redo(self):
        return self._pos < len(self._states) - 1

    def _push(self, marks, crop):
        del self._states[self._pos + 1:]
        self._states.append((tuple(marks), crop, next(_ids)))
        self._pos += 1

    # changes
    def add(self, mark):
        self._push(self.marks + (mark,), self.crop)

    def erase(self, marks):
        """Remove the given Mark objects (one undo step)."""
        gone = set(map(id, marks))
        keep = [m for m in self.marks if id(m) not in gone]
        if len(keep) != len(self.marks):
            self._push(keep, self.crop)
            return True
        return False

    def clear(self):
        if self.marks:
            self._push((), self.crop)
            return True
        return False

    def set_crop(self, box):
        """box in image pixels (x0, y0, x1, y1); clamped to the image."""
        W, H = self.base.size
        x0, y0, x1, y1 = (int(round(v)) for v in box)
        x0, x1 = sorted((max(0, min(W, x0)), max(0, min(W, x1))))
        y0, y1 = sorted((max(0, min(H, y0)), max(0, min(H, y1))))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return False
        crop = None if (x0, y0, x1, y1) == (0, 0, W, H) else (x0, y0, x1, y1)
        if crop == self.crop:
            return False
        self._push(self.marks, crop)
        return True

    def reset_crop(self):
        if self.crop is not None:
            self._push(self.marks, None)
            return True
        return False

    def undo(self):
        if self.can_undo():
            self._pos -= 1
            return True
        return False

    def redo(self):
        if self.can_redo():
            self._pos += 1
            return True
        return False

    # queries
    def to_image(self, x, y):
        """Document (cropped) pixel -> image pixel."""
        ox, oy = self.offset
        return (x + ox, y + oy)

    def hit(self, x, y, tolerance=6):
        """Topmost mark within `tolerance` image pixels of image pixel (x, y)."""
        for m in reversed(self.marks):
            bx0, by0, bx1, by1 = m.bbox()
            if not (bx0 - tolerance <= x <= bx1 + tolerance
                    and by0 - tolerance <= y <= by1 + tolerance):
                continue
            if m.distance(x, y) <= tolerance:
                return m
        return None

    def pyramid(self):
        """Half- and quarter-size copies for zoomed-out views (built on first
        use, about a third of the original's memory in all)."""
        if self._pyramid is None:
            levels, img, f = [], self.base, 1
            while f < 8 and min(img.size) >= 256:
                img = img.reduce(2)
                f *= 2
                levels.append((f, img))
            self._pyramid = levels
        return self._pyramid

    def render(self, box, scale, marks=None):
        pyr = self.pyramid() if scale <= 0.5 else ()
        return render(self.base, self.marks if marks is None else marks,
                      self.crop, box, scale, pyr)

    def export(self):
        """The whole document at full size, marks and crop applied. With no
        edits this is the original image object itself (no copy)."""
        if not self.has_edits():
            return self.base
        w, h = self.size
        return render(self.base, self.marks, self.crop, (0, 0, w, h), 1)
