"""Shared look for every ScrollShot window: colours, fonts, display scale,
icons drawn with PIL at the display scale, and a few custom widgets (accent
button, outlined button, flat icon-and-text button, tool toggle, colour
swatch) with hover and pressed states. Standard controls use ttk."""
import os
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

IS_WIN = sys.platform.startswith("win")

ACCENT = "#1e6fd9"
ACCENT_HOVER = "#1a62c2"
ACCENT_PRESS = "#1556ad"
SEL_BG = "#dbe7fb"
SEL_FG = "#0b4fb3"
TOOLBAR = "#ffffff"
STRIP = "#fafafa"
BORDER = "#dcdee2"
TEXT = "#1f1f1f"
TEXT2 = "#5a5e66"
DISABLED = "#b4b7bd"
HOVER = "#eef0f3"
PRESS = "#e2e5e9"
BACKDROP = "#26282c"
ERROR = "#a8261b"
WHITE = "#ffffff"

_state = {"scale": 1.0, "family": "Segoe UI", "root": None}


def base_dir():
    """Folder holding bundled files (icon) - works for script and .exe."""
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def init(root):
    """Call once with the Tk root: works out the display scale, fonts and
    ttk styles. SCROLLSHOT_SCALE=1.5 forces a scale (for testing)."""
    _state["root"] = root
    forced = os.environ.get("SCROLLSHOT_SCALE")
    if forced:
        sc = float(forced)
        root.tk.call("tk", "scaling", sc * 96 / 72)
    else:
        sc = root.winfo_fpixels("1i") / 96
    _state["scale"] = max(1.0, sc) if not forced else sc
    fams = set(tkfont.families(root))
    for f in ("Segoe UI", "Inter", "DejaVu Sans", "Helvetica"):
        if f in fams:
            _state["family"] = f
            break
    fam = _state["family"]
    for name, size, weight in (("body", 10, "normal"), ("small", 9, "normal"),
                               ("bold", 10, "bold"), ("title", 12, "bold"),
                               ("big", 11, "bold"), ("tool", 9, "normal")):
        try:
            f = tkfont.nametofont("ss." + name)
            f.configure(family=fam, size=size, weight=weight)
        except tk.TclError:
            f = tkfont.Font(root, name="ss." + name, family=fam, size=size,
                            weight=weight)
        _state.setdefault("fonts", {})[name] = f   # keep: Tk drops it on GC
    st = ttk.Style(root)
    if IS_WIN and "vista" in st.theme_names():
        st.theme_use("vista")
    elif "clam" in st.theme_names() and not IS_WIN:
        st.theme_use("clam")
    for w in ("TFrame", "TLabel", "TCheckbutton", "TRadiobutton"):
        st.configure(w, background=WHITE, foreground=TEXT, font="ss.body")
    st.configure("Secondary.TLabel", foreground=TEXT2, font="ss.small")
    st.configure("Heading.TLabel", font="ss.bold")
    st.configure("TButton", font="ss.body")
    st.configure("TEntry", font="ss.body")
    st.configure("TSpinbox", font="ss.body")
    root.option_add("*Font", "ss.body")
    return sc


def scale():
    return _state["scale"]


def S(n):
    """Pixels at 100% -> pixels on this display."""
    return int(round(n * _state["scale"]))


def family():
    return _state["family"]


def font(name):
    return _state["fonts"][name]


def set_app_icon(win):
    """Use the real app icon in a window's title bar and the taskbar."""
    try:
        if not hasattr(set_app_icon, "photo"):
            p = os.path.join(base_dir(), "icon.png")
            img = Image.open(p).convert("RGBA")
            set_app_icon.photo = [ImageTk.PhotoImage(img.resize((s, s), Image.LANCZOS),
                                                     master=_state["root"])
                                  for s in (64, 32, 16)]
        win.iconphoto(False, *set_app_icon.photo)
    except Exception:
        pass


# ------------------------------------------------------------------ icons
def _stroke(d, pts, w, k):
    pts = [(x * k, y * k) for x, y in pts]
    r = w * k / 2
    if len(pts) > 1:
        d.line(pts, fill=255, width=max(1, round(w * k)), joint="curve")
    for x, y in pts:
        d.ellipse((x - r, y - r, x + r, y + r), fill=255)


def _arc_pts(cx, cy, r, a0, a1, n=14):
    import math
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n)))
            for i in range(n + 1)]


def _icon_paths(name):
    """(polylines, filled polygons, ellipses-outline, stroke width) on 24 grid."""
    import math
    P, F, E, w = [], [], [], 1.8
    if name == "pen":
        P = [[(4, 20), (5.2, 15.2), (15.5, 4.9), (19.1, 8.5), (8.8, 18.8), (4, 20)],
             [(13.4, 7), (17, 10.6)]]
    elif name == "highlighter":
        P = [[(6.5, 15.5), (15.5, 6.5), (19.5, 10.5), (10.5, 19.5), (6.5, 15.5)],
             [(6.5, 15.5), (4, 18), (6, 20), (8.5, 17.5)]]
        F = [[(2.5, 21), (21.5, 21), (21.5, 22.6), (2.5, 22.6)]]
    elif name == "eraser":
        P = [[(3.5, 15), (13, 5.5), (20.5, 13), (13.5, 20), (8.5, 20), (3.5, 15)],
             [(8.3, 10.2), (15.8, 17.7)], [(13.5, 20), (21, 20)]]
    elif name == "shapes":
        P = [[(3, 10), (13, 10), (13, 21), (3, 21), (3, 10)]]
        E = [(9.5, 3, 21, 14.5)]
    elif name == "text":
        P = [[(5, 5), (19, 5)], [(12, 5), (12, 19.5)], [(9, 19.5), (15, 19.5)]]
        w = 2.1
    elif name == "crop":
        P = [[(7, 2.5), (7, 17), (21.5, 17)], [(2.5, 7), (17, 7), (17, 21.5)]]
    elif name in ("undo", "redo"):
        pts = [(9, 4.5), (4.5, 9), (9, 13.5)]
        body = [(4.5, 9), (14, 9)] + _arc_pts(14, 14, 5, -90, 90) + [(8, 19)]
        P = [pts, body]
        if name == "redo":
            P = [[(24 - x, y) for x, y in p] for p in P]
    elif name == "prev":
        P = [[(15, 5), (8, 12), (15, 19)]]
        w = 2
    elif name == "next":
        P = [[(9, 5), (16, 12), (9, 19)]]
        w = 2
    elif name == "minus":
        P = [[(6, 12), (18, 12)]]
        w = 2
    elif name == "plus":
        P = [[(6, 12), (18, 12)], [(12, 6), (12, 18)]]
        w = 2
    elif name == "plus_big":
        P = [[(5, 12), (19, 12)], [(12, 5), (12, 19)]]
        w = 2.6
    elif name == "arrow":
        P = [[(5, 19), (18.5, 5.5)], [(10.5, 5.5), (18.5, 5.5), (18.5, 13.5)]]
    elif name == "line":
        P = [[(5, 19), (19, 5)]]
    elif name == "rect":
        P = [[(3.5, 6), (20.5, 6), (20.5, 18), (3.5, 18), (3.5, 6)]]
    elif name == "oval":
        E = [(3, 5.5, 21, 18.5)]
    elif name == "gear":
        pts = []
        for i in range(48):
            a = math.radians(i * 7.5)
            r = 9.3 if (i // 3) % 2 == 0 else 7.2
            pts.append((12 + r * math.cos(a + 0.13), 12 + r * math.sin(a + 0.13)))
        P = [pts + [pts[0]]]
        E = [(8.8, 8.8, 15.2, 15.2)]
        w = 1.6
    elif name == "folder":
        P = [[(3, 6), (9, 6), (11, 8.5), (21, 8.5), (21, 19), (3, 19), (3, 6)]]
    elif name == "copy":
        P = [[(8.5, 8.5), (20, 8.5), (20, 20), (8.5, 20), (8.5, 8.5)],
             [(4, 15.5), (4, 4), (15.5, 4)]]
    elif name == "save":
        P = [[(12, 3.5), (12, 15)], [(7, 10), (12, 15), (17, 10)],
             [(4, 16.5), (4, 20.5), (20, 20.5), (20, 16.5)]]
    elif name in ("w1", "w2", "w3"):
        P = [[(4, 12), (20, 12)]]
        w = {"w1": 1.4, "w2": 3, "w3": 5.5}[name]
    elif name == "check":
        P = [[(5, 12.5), (10, 17.5), (19, 7)]]
        w = 2.2
    return P, F, E, w


_icon_cache = {}


def icon_image(name, size, color):
    """Anti-aliased RGBA icon `size` px square in `color`."""
    key = (name, size, color)
    if key in _icon_cache:
        return _icon_cache[key]
    ss = 4
    k = size * ss / 24
    mask = Image.new("L", (size * ss, size * ss), 0)
    d = ImageDraw.Draw(mask)
    P, F, E, w = _icon_paths(name)
    for p in P:
        _stroke(d, p, w, k)
    for poly in F:
        d.polygon([(x * k, y * k) for x, y in poly], fill=255)
    for (x0, y0, x1, y1) in E:
        d.ellipse((x0 * k, y0 * k, x1 * k, y1 * k), outline=255,
                  width=max(1, round(w * k)))
    mask = mask.resize((size, size), Image.LANCZOS)
    img = Image.new("RGBA", (size, size), color)
    img.putalpha(mask)
    _icon_cache[key] = img
    return img


_photo_cache = {}


def photo(img, key=None):
    if key is not None and key in _photo_cache:
        return _photo_cache[key]
    p = ImageTk.PhotoImage(img, master=_state["root"])
    if key is not None:
        _photo_cache[key] = p
    return p


def icon(name, size, color):
    return photo(icon_image(name, size, color), ("icon", name, size, color))


def rounded(w, h, r, fill, outline=None, width=1, bg=None, dash=False):
    """Anti-aliased rounded rectangle as a PhotoImage (cached)."""
    key = ("rr", w, h, r, fill, outline, width, bg, dash)
    if key in _photo_cache:
        return _photo_cache[key]
    ss = 4
    img = Image.new("RGBA", (w * ss, h * ss), bg or (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    box = (0, 0, w * ss - 1, h * ss - 1)
    if fill:
        d.rounded_rectangle(box, r * ss, fill=fill)
    if outline and not dash:
        d.rounded_rectangle(box, r * ss, outline=outline, width=width * ss)
    img = img.resize((w, h), Image.LANCZOS)
    if outline and dash:
        d2 = ImageDraw.Draw(img)
        seg, gap = S(5), S(4)
        for x in range(r, w - r, seg + gap):
            d2.line((x, 0, min(x + seg, w - r), 0), fill=outline, width=width)
            d2.line((x, h - 1, min(x + seg, w - r), h - 1), fill=outline, width=width)
        for y in range(r, h - r, seg + gap):
            d2.line((0, y, 0, min(y + seg, h - r)), fill=outline, width=width)
            d2.line((w - 1, y, w - 1, min(y + seg, h - r)), fill=outline, width=width)
    p = ImageTk.PhotoImage(img, master=_state["root"])
    _photo_cache[key] = p
    return p


# ---------------------------------------------------------------- widgets
STYLES = {
    # state: (background, foreground, border)
    "accent": {"normal": (ACCENT, WHITE, None), "hover": (ACCENT_HOVER, WHITE, None),
               "press": (ACCENT_PRESS, WHITE, None), "disabled": ("#a9c4ec", WHITE, None)},
    "outline": {"normal": (WHITE, TEXT, BORDER), "hover": ("#f4f5f7", TEXT, "#c9ccd1"),
                "press": (PRESS, TEXT, "#c2c5ca"), "disabled": (WHITE, DISABLED, BORDER)},
    "flat": {"normal": (None, TEXT, None), "hover": (HOVER, TEXT, None),
             "press": (PRESS, TEXT, None), "disabled": (None, DISABLED, None),
             "selected": (SEL_BG, SEL_FG, None)},
    "link": {"normal": (None, ACCENT, None), "hover": (HOVER, ACCENT_PRESS, None),
             "press": (PRESS, ACCENT_PRESS, None), "disabled": (None, DISABLED, None)},
}


class Button(tk.Canvas):
    """Custom button drawn at the display scale.

    style:  accent | outline | flat | link
    layout: row (icon left of text) | column (icon above text, for tools)
    """

    def __init__(self, parent, text="", command=None, style="flat", icon=None,
                 layout="row", bg=WHITE, width=None, height=None, font_name=None,
                 icon_size=None, padx=None, tooltip=None):
        self.text, self.command, self.style = text, command, style
        self.icon_name, self.layout = icon, layout
        self.bgc = bg
        self.enabled, self.selected = True, False
        self._hover = self._pressed = False
        self.fnt = font(font_name or ("tool" if layout == "column" else
                                      "bold" if style == "accent" else "body"))
        self.isz = icon_size or S(22 if layout == "column" else 18)
        padx = S(12) if padx is None else padx
        tw = self.fnt.measure(text) if text else 0
        lh = self.fnt.metrics("linespace")
        if layout == "column":
            w = max(tw, self.isz) + 2 * S(8)
            h = self.isz + lh + S(14)
        else:
            gap = S(6) if (icon and text) else 0
            w = tw + (self.isz if icon else 0) + gap + 2 * padx
            h = max(lh, self.isz if icon else 0) + 2 * S(8)
        w = max(w, width or 0)
        h = max(h, height or 0)
        super().__init__(parent, width=w, height=h, bg=bg, highlightthickness=0,
                         bd=0, cursor="hand2")
        self.w, self.h = w, h
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, pressed=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(pressed=True))
        self.bind("<ButtonRelease-1>", self._release)
        self._draw()

    def _state_name(self):
        if not self.enabled:
            return "disabled"
        if self.selected and "selected" in STYLES[self.style]:
            return "selected"
        if self._pressed:
            return "press"
        if self._hover:
            return "hover"
        return "normal"

    def _set(self, hover=None, pressed=None):
        if hover is not None:
            self._hover = hover
        if pressed is not None:
            self._pressed = pressed
        self._draw()

    def _release(self, e):
        was = self._pressed
        self._set(pressed=False)
        inside = 0 <= e.x < self.w and 0 <= e.y < self.h
        if was and inside and self.enabled and self.command:
            self.command()

    def _draw(self):
        self.delete("all")
        st = self._state_name()
        bg, fg, border = STYLES[self.style][st]
        if st == "selected" and self._hover:
            bg = "#cfdef8"
        if bg or border:
            img = rounded(self.w, self.h, S(6), bg, border, max(1, S(1)), self.bgc)
            self.create_image(0, 0, image=img, anchor="nw")
        ic = icon(self.icon_name, self.isz, fg) if self.icon_name else None
        if self.layout == "column":
            lh = self.fnt.metrics("linespace")
            top = (self.h - self.isz - lh - S(3)) // 2
            if ic:
                self.create_image(self.w // 2, top, image=ic, anchor="n")
            self.create_text(self.w // 2, top + self.isz + S(3), text=self.text,
                             font=self.fnt, fill=fg, anchor="n")
        else:
            tw = self.fnt.measure(self.text) if self.text else 0
            gap = S(6) if (ic and self.text) else 0
            total = tw + (self.isz if ic else 0) + gap
            x = (self.w - total) // 2
            if ic:
                self.create_image(x, self.h // 2, image=ic, anchor="w")
                x += self.isz + gap
            if self.text:
                self.create_text(x, self.h // 2, text=self.text, font=self.fnt,
                                 fill=fg, anchor="w")

    def set_enabled(self, on):
        on = bool(on)
        if on != self.enabled:
            self.enabled = on
            self.configure(cursor="hand2" if on else "arrow")
            self._draw()

    def set_selected(self, on):
        on = bool(on)
        if on != self.selected:
            self.selected = on
            self._draw()

    def set_text(self, text):
        self.text = text
        self._draw()


class Swatch(tk.Canvas):
    """Round colour swatch; the selected one gets an accent ring."""

    def __init__(self, parent, color, command, bg=STRIP, tooltip=None):
        self.d = S(28)
        super().__init__(parent, width=self.d, height=self.d, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.color, self.command, self.bgc = color, command, bg
        self.selected = self._hover = False
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", lambda e: command(color))
        self._draw()

    def _set_hover(self, h):
        self._hover = h
        self._draw()

    def set_selected(self, on):
        self.selected = bool(on)
        self._draw()

    def _draw(self):
        key = ("sw", self.d, self.color, self.selected, self._hover, self.bgc)
        if key not in _photo_cache:
            ss = 4
            D = self.d * ss
            img = Image.new("RGBA", (D, D), self.bgc)
            dr = ImageDraw.Draw(img)
            if self.selected:
                dr.ellipse((0, 0, D - 1, D - 1), fill=ACCENT)
                dr.ellipse((S(2.2) * ss, S(2.2) * ss, D - 1 - S(2.2) * ss,
                            D - 1 - S(2.2) * ss), fill=self.bgc)
            elif self._hover:
                dr.ellipse((0, 0, D - 1, D - 1), fill="#d5d8dd")
                dr.ellipse((S(1.5) * ss, S(1.5) * ss, D - 1 - S(1.5) * ss,
                            D - 1 - S(1.5) * ss), fill=self.bgc)
            m = S(4.5) * ss
            light = self.color.lower() in ("#ffffff", "#ffe600")
            dr.ellipse((m, m, D - 1 - m, D - 1 - m), fill=self.color,
                       outline="#b9bcc2" if light else None,
                       width=max(1, round(ss * scale())))
            _photo_cache[key] = ImageTk.PhotoImage(
                img.resize((self.d, self.d), Image.LANCZOS), master=_state["root"])
        self.delete("all")
        self.create_image(0, 0, image=_photo_cache[key], anchor="nw")


def vsep(parent, bg=WHITE, height=None):
    f = tk.Frame(parent, bg=bg)
    tk.Frame(f, bg=BORDER, width=max(1, S(1)), height=height or S(36)).pack(
        padx=S(6))
    return f


def hline(parent):
    return tk.Frame(parent, bg=BORDER, height=max(1, S(1)))


def ask_save(parent, title="Save a marked copy?",
             message="Your marks haven't been saved or copied."):
    """Save / Don't save / Cancel. Returns 'save', 'discard' or 'cancel'."""
    win = tk.Toplevel(parent)
    win.withdraw()
    win.title("ScrollShot")
    set_app_icon(win)
    win.configure(bg=WHITE)
    win.resizable(False, False)
    win.transient(parent)
    result = {"v": "cancel"}
    body = tk.Frame(win, bg=WHITE, padx=S(20), pady=S(18))
    body.pack(fill="both")
    tk.Label(body, text=title, font="ss.big", bg=WHITE, fg=TEXT).pack(anchor="w")
    tk.Label(body, text=message, font="ss.body", bg=WHITE, fg=TEXT2,
             wraplength=S(340), justify="left").pack(anchor="w", pady=(S(6), S(16)))
    row = tk.Frame(body, bg=WHITE)
    row.pack(fill="x")

    def done(v):
        result["v"] = v
        win.destroy()
    Button(row, "Cancel", lambda: done("cancel"), style="outline").pack(side="right")
    Button(row, "Don't save", lambda: done("discard"), style="outline").pack(
        side="right", padx=(0, S(8)))
    Button(row, "Save", lambda: done("save"), style="accent").pack(
        side="right", padx=(0, S(8)))
    win.bind("<Return>", lambda e: done("save"))
    win.bind("<Escape>", lambda e: done("cancel"))
    win.protocol("WM_DELETE_WINDOW", lambda: done("cancel"))
    win.update_idletasks()
    px = parent.winfo_rootx() + (parent.winfo_width() - win.winfo_reqwidth()) // 2
    py = parent.winfo_rooty() + (parent.winfo_height() - win.winfo_reqheight()) // 3
    win.geometry(f"+{max(0, px)}+{max(0, py)}")
    win.deiconify()
    win.lift()
    win.focus_force()
    try:
        win.grab_set()
    except tk.TclError:
        pass
    parent.wait_window(win)
    return result["v"]
