#!/usr/bin/env python3
"""ScrollShot viewer and markup editor: one window that shows a screenshot
and lets you mark it up (pen, highlighter, eraser, shapes, text, crop), then
copy or save the marked image.

Run on its own for development:  python viewer.py some.png

Only the visible part of the image is drawn: the document is cut into
512-px tiles at the current zoom, each rendered by markup.render() and shown
as its own PhotoImage. Changes repaint only the tiles (and the parts of
tiles) they touch.
"""
import math
import os
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

import ui
from markup import (PALETTE, SIZES, Document, Mark, constrain, scaled_size,
                    smooth_stroke)

IS_WIN = sys.platform.startswith("win")
TILE = 512
MIN_ZOOM, MAX_ZOOM = 0.1, 4.0
ZOOM_STEPS = [0.1, 0.125, 0.167, 0.25, 0.333, 0.5, 0.667, 0.75, 1.0, 1.25,
              1.5, 2.0, 3.0, 4.0]
TOOLS = [("pen", "Pen"), ("highlighter", "Highlighter"), ("eraser", "Eraser"),
         ("shapes", "Shapes"), ("text", "Text"), ("crop", "Crop")]
SHAPE_NAMES = [("arrow", "Arrow"), ("line", "Line"), ("rect", "Rectangle"),
               ("oval", "Oval")]
DEFAULT_EDITOR = {
    "tool": "pen", "shape": "arrow",
    "pen": {"color": "#e5352b", "size": 1},
    "highlighter": {"color": "#ffe600", "size": 1},
    "shapes": {"color": "#1e6fd9", "size": 1},
    "text": {"color": "#e5352b", "size": 1},
}
CURSORS = {"pen": "tcross", "highlighter": "tcross", "eraser": "circle",
           "shapes": "crosshair", "text": "xterm", "crop": "crosshair"}


def editor_settings(s):
    """Fill in and clean the 'editor' part of the settings (in place)."""
    ed = s.get("editor")
    if not isinstance(ed, dict):
        ed = {}
    colors = {c for _, c in PALETTE}
    out = {"tool": ed.get("tool") if ed.get("tool") in dict(TOOLS) else "pen",
           "shape": ed.get("shape") if ed.get("shape") in dict(SHAPE_NAMES)
           else "arrow"}
    for t in ("pen", "highlighter", "shapes", "text"):
        d = ed.get(t) if isinstance(ed.get(t), dict) else {}
        c = d.get("color")
        sz = d.get("size")
        out[t] = {"color": c if c in colors else DEFAULT_EDITOR[t]["color"],
                  "size": sz if sz in (0, 1, 2) else 1}
    s["editor"] = out
    return out


def list_pngs(folder):
    """PNG files in folder, newest first."""
    try:
        names = [n for n in os.listdir(folder) if n.lower().endswith(".png")]
    except OSError:
        return []
    paths = [os.path.join(folder, n) for n in names]
    def key(p):
        try:
            return (os.path.getmtime(p), os.path.basename(p))
        except OSError:
            return (0, p)
    return sorted(paths, key=key, reverse=True)


def short_folder(folder):
    home = os.path.expanduser("~")
    try:
        rel = os.path.relpath(folder, home)
        if not rel.startswith(".."):
            return rel
    except ValueError:
        pass
    return folder


def load_image(path):
    img = Image.open(path)
    img.load()
    if img.mode not in ("RGB", "L"):
        if "A" in img.mode or img.mode == "P":
            bg = Image.new("RGB", img.size, "white")
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.getchannel("A"))
            img = bg
        else:
            img = img.convert("RGB")
    return img


class Viewer:
    def __init__(self, root, settings, on_settings=None, standalone=False):
        self.root = root
        self.settings = settings
        self.ed = editor_settings(settings)
        self.on_settings = on_settings or (lambda: None)
        self.standalone = standalone
        self.win = None
        self.doc = None
        self.path = None
        self.files = []
        self.marked_path = None
        self.clean_id = None
        self.scale = 1.0
        self.fit_mode = False
        self.tiles = {}             # (col, row) -> (PhotoImage, canvas item)
        self.sr = (0, 0, 1, 1)
        self.drag = None            # the stroke / shape / crop being dragged
        self.temp_mark = None       # highlighter stroke in progress
        self.erasing = []           # marks being erased by the current drag
        self.entry = None           # (Entry, canvas item, image point)
        self.crop_rect = None       # pending crop, image coords
        self._prefetch_job = None
        self._msg_job = None
        self._placed = False

    # ----------------------------------------------------------- building
    def build(self):
        if self.win is not None:
            return
        S = ui.S
        win = self.win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("ScrollShot")
        ui.set_app_icon(win)
        win.configure(bg=ui.TOOLBAR)
        win.minsize(S(980), S(520))
        win.protocol("WM_DELETE_WINDOW", self.close)

        bar = tk.Frame(win, bg=ui.TOOLBAR, padx=S(8), pady=S(5))
        bar.pack(fill="x")
        self.tool_btns = {}
        for key, label in TOOLS:
            b = ui.Button(bar, label, lambda k=key: self.set_tool(k),
                          icon=key, layout="column", width=S(66))
            b.pack(side="left", padx=(0, S(2)))
            self.tool_btns[key] = b
        ui.vsep(bar).pack(side="left", padx=S(4))
        self.undo_btn = ui.Button(bar, "Undo", self.undo, icon="undo",
                                  layout="column", width=S(52))
        self.undo_btn.pack(side="left")
        self.redo_btn = ui.Button(bar, "Redo", self.redo, icon="redo",
                                  layout="column", width=S(52))
        self.redo_btn.pack(side="left")
        ui.vsep(bar).pack(side="left", padx=S(4))
        self.prev_btn = ui.Button(bar, "", lambda: self.step(-1), icon="prev",
                                  padx=S(8), height=S(34))
        self.prev_btn.pack(side="left")
        self.next_btn = ui.Button(bar, "", lambda: self.step(1), icon="next",
                                  padx=S(8), height=S(34))
        self.next_btn.pack(side="left")
        ui.vsep(bar).pack(side="left", padx=S(4))
        ui.Button(bar, "", self.zoom_out, icon="minus", padx=S(8),
                  height=S(34)).pack(side="left")
        self.zoom_btn = ui.Button(bar, "100%", self.toggle_fit, width=S(58),
                                  height=S(34), padx=S(4))
        self.zoom_btn.pack(side="left")
        ui.Button(bar, "", self.zoom_in, icon="plus", padx=S(8),
                  height=S(34)).pack(side="left")
        self.copy_btn = ui.Button(bar, "Copy", self.copy, style="accent",
                                  icon="copy", height=S(36), padx=S(16))
        self.copy_btn.pack(side="right")
        self.save_btn = ui.Button(bar, "Save", self.save, style="outline",
                                  icon="save", height=S(36), padx=S(14))
        self.save_btn.pack(side="right", padx=(0, S(8)))
        ui.hline(win).pack(fill="x")

        self.strip = tk.Frame(win, bg=ui.STRIP, height=S(46))
        self.strip.pack(fill="x")
        self.strip.pack_propagate(False)
        self.strip_inner = None
        ui.hline(win).pack(fill="x")

        status = tk.Frame(win, bg=ui.TOOLBAR)
        status.pack(side="bottom", fill="x")
        ui.hline(status).pack(side="top", fill="x")
        row = tk.Frame(status, bg=ui.TOOLBAR, padx=S(12), pady=S(5))
        row.pack(fill="x")
        self.status_l = tk.Label(row, text="", font="ss.small", bg=ui.TOOLBAR,
                                 fg=ui.TEXT2, anchor="w")
        self.status_l.pack(side="left")
        tk.Label(row, text="Ctrl+C copy  ·  Ctrl+S save  ·  Ctrl+Z undo",
                 font="ss.small", bg=ui.TOOLBAR, fg=ui.TEXT2).pack(side="right")

        area = tk.Frame(win, bg=ui.BACKDROP)
        area.pack(fill="both", expand=True)
        area.rowconfigure(0, weight=1)
        area.columnconfigure(0, weight=1)
        c = self.canvas = tk.Canvas(area, bg=ui.BACKDROP, highlightthickness=0,
                                    bd=0, xscrollincrement=1, yscrollincrement=1)
        c.grid(row=0, column=0, sticky="nsew")
        self.vbar = ttk.Scrollbar(area, orient="vertical", command=self._yview)
        self.vbar.grid(row=0, column=1, sticky="ns")
        self.hbar = ttk.Scrollbar(area, orient="horizontal", command=self._xview)
        self.hbar.grid(row=1, column=0, sticky="ew")
        self.hbar.grid_remove()
        c.configure(yscrollcommand=self.vbar.set, xscrollcommand=self.hbar.set)

        c.bind("<Configure>", self._on_configure)
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._motion)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Motion>", self._hover)
        c.bind("<ButtonPress-2>", lambda e: (c.scan_mark(e.x, e.y), "break")[1])
        c.bind("<B2-Motion>", self._pan)
        win.bind("<MouseWheel>", self._wheel)
        win.bind("<Button-4>", self._wheel)
        win.bind("<Button-5>", self._wheel)
        win.bind("<Control-KeyPress>", self._ctrl_key)
        win.bind("<KeyPress-Left>", lambda e: self._nav_key(lambda: self.step(-1)))
        win.bind("<KeyPress-Right>", lambda e: self._nav_key(lambda: self.step(1)))
        win.bind("<KeyPress-Prior>", lambda e: self._nav_key(
            lambda: self._scroll_pages(-1)))
        win.bind("<KeyPress-Next>", lambda e: self._nav_key(
            lambda: self._scroll_pages(1)))
        win.bind("<KeyPress-Home>", lambda e: self._nav_key(lambda: self._jump(0)))
        win.bind("<KeyPress-End>", lambda e: self._nav_key(lambda: self._jump(1)))
        win.bind("<KeyPress-Up>", lambda e: self._nav_key(lambda: self._scroll_px(-S(60))))
        win.bind("<KeyPress-Down>", lambda e: self._nav_key(lambda: self._scroll_px(S(60))))
        win.bind("<Escape>", self._escape)
        win.bind("<Return>", self._return)
        self.set_tool(self.ed["tool"], save=False)

    # --------------------------------------------------------- public API
    def is_visible(self):
        return bool(self.win) and self.win.winfo_exists() and \
            self.win.state() not in ("withdrawn", "iconic")

    def dirty(self):
        return self.doc is not None and self.doc.state_id != self.clean_id

    def open_capture(self, path, img, monitor=None):
        """A capture just finished: never ask anything. Unsaved, uncopied
        marks on the current image are saved as a marked copy first."""
        self.build()
        self._commit_text()
        if self.dirty():
            self._save_marked(quiet=True)
        self.show_image(path, img, monitor)

    def open_path(self, path):
        """Open a file (card, tray): asks about unsaved marks first."""
        self.build()
        if self.doc is not None and path == self.path:
            self._present()
            return True
        self._commit_text()
        if not self._confirm_leave():
            self._present()
            return False
        self.show_image(path)
        return True

    def hide_for_capture(self):
        """Hide while a capture runs; returns whether it was visible."""
        if not self.is_visible():
            return False
        self.win.withdraw()
        return True

    def restore(self, was_visible):
        if was_visible and self.win is not None:
            self.win.deiconify()

    def close(self):
        self._commit_text()
        if not self._confirm_leave():
            return
        self._drop()
        self.win.withdraw()
        if self.standalone:
            self.root.destroy()

    # -------------------------------------------------------- loading
    def show_image(self, path, img=None, monitor=None):
        self.build()
        self._cancel_crop()
        self._end_drag()
        if img is None:
            self._message("Loading…", keep=True)
            self.win.configure(cursor="watch")
            self.win.update_idletasks()
            try:
                img = load_image(path)
            except Exception as e:
                self.win.configure(cursor="")
                self._message(f"Couldn't open {os.path.basename(path)}: {e}",
                              error=True)
                return False
            finally:
                self.win.configure(cursor="")
        self._drop()
        self.doc = Document(img)
        self.path = path
        self.clean_id = self.doc.state_id
        self.marked_path = None
        self.files = list_pngs(os.path.dirname(path))
        self._update_title()
        if monitor or not self._placed:
            self._place(monitor)
        self._present()
        cw = self._canvas_size()[0]
        W = self.doc.size[0]
        self.fit_mode = W > cw - 2 * ui.S(16)
        self.scale = self._fit_scale() if self.fit_mode else 1.0
        self._refresh_all(top=True)
        self._update_controls()
        self._message(None)
        return True

    def _place(self, monitor):
        if monitor:
            mx, my, mw, mh = (monitor["left"], monitor["top"],
                              monitor["width"], monitor["height"])
        else:
            mx, my = 0, 0
            mw, mh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if self.win.state() == "zoomed" and self._placed:
            return
        w = max(int(mw * 0.85), min(ui.S(980), mw))
        h = max(int(mh * 0.85), min(ui.S(520), mh))
        x = mx + (mw - w) // 2
        y = my + max(0, (mh - h) // 2 - ui.S(16))
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self._placed = True

    def _present(self):
        w = self.win
        w.deiconify()
        w.lift()
        try:
            w.attributes("-topmost", True)
            w.after(150, lambda: w.attributes("-topmost", False))
        except tk.TclError:
            pass
        w.focus_force()
        self.canvas.focus_set()
        w.update_idletasks()

    def _drop(self):
        """Forget the current image (frees its memory)."""
        self._reset_tiles()
        self.canvas.delete("all") if self.win else None
        self.entry = None
        self.doc = None

    def _update_title(self):
        name = os.path.basename(self.path) if self.path else ""
        n = len(self.files)
        try:
            i = [os.path.normcase(p) for p in self.files].index(
                os.path.normcase(self.path)) + 1
            pos = f" · {i} of {n}"
        except ValueError:
            pos = ""
        self.win.title(f"{name}{pos} · ScrollShot")

    # ------------------------------------------------------------ files
    def step(self, d):
        if self.doc is None:
            return
        self._commit_text()
        self.files = list_pngs(os.path.dirname(self.path))
        norm = [os.path.normcase(p) for p in self.files]
        try:
            i = norm.index(os.path.normcase(self.path))
        except ValueError:
            i = -1 if d > 0 else len(self.files)
        j = i + d
        if not 0 <= j < len(self.files):
            self._message("This is the newest screenshot" if d < 0
                          else "This is the oldest screenshot")
            return
        if not self._confirm_leave():
            return
        self.show_image(self.files[j])

    def _confirm_leave(self):
        """True when it's fine to drop the current image's marks."""
        if not self.dirty():
            return True
        ans = ui.ask_save(self.win)
        if ans == "cancel":
            return False
        if ans == "save":
            return self._save_marked() is not None
        return True

    # ------------------------------------------------------- copy & save
    def copy(self):
        if self.doc is None:
            return
        self._commit_text()
        t = time.time()
        img = self.doc.export()
        try:
            if IS_WIN:
                from clipboard import copy_image
                copy_image(self.path, img)
            else:
                from clipboard import copy_image
                path = self.path
                if self.doc.has_edits():
                    path = os.path.join(tempfile.gettempdir(),
                                        "ScrollShot_clipboard.png")
                    img.save(path, compress_level=1)
                copy_image(path, img)
        except Exception as e:
            self._message(f"Couldn't copy: {e}", error=True)
            return
        self.clean_id = self.doc.state_id
        self.last_copy_s = time.time() - t
        self._message("Copied with marks" if self.doc.has_edits()
                      else "Copied")

    def save(self):
        if self.doc is None:
            return
        self._commit_text()
        if not self.doc.has_edits():
            self._message("Nothing to save: no marks or crop. The original is "
                          "already saved.")
            return
        self._save_marked()

    def _marked_name(self):
        stem, _ = os.path.splitext(self.path)
        p = f"{stem}_marked.png"
        n = 2
        while os.path.exists(p):
            p = f"{stem}_marked{n}.png"
            n += 1
        return p

    def _save_marked(self, quiet=False):
        """Write the marked copy. Returns its path, or None on failure."""
        if not self.doc.has_edits():
            self.clean_id = self.doc.state_id
            return self.path
        path = self.marked_path or self._marked_name()
        self.win.configure(cursor="watch")
        self.win.update_idletasks()
        try:
            self.doc.export().save(path, compress_level=3)
        except Exception as e:
            self._message(f"Couldn't save the marked copy: {e}", error=True)
            return None
        finally:
            self.win.configure(cursor="")
        self.marked_path = path
        self.clean_id = self.doc.state_id
        self.files = list_pngs(os.path.dirname(self.path))
        if not quiet:
            self._update_title()
            self._message(f"Saved {os.path.basename(path)}")
        return path

    # ------------------------------------------------------- undo / redo
    def _change(self, fn):
        """Run a document change and repaint what it touched."""
        old_marks, old_crop = self.doc.marks, self.doc.crop
        if not fn():
            return False
        if self.doc.crop != old_crop:
            if self.fit_mode:
                self.scale = self._fit_scale()
            self._refresh_all(top=True)
        else:
            a, b = set(map(id, old_marks)), set(map(id, self.doc.marks))
            for m in list(old_marks) + list(self.doc.marks):
                if (id(m) in a) != (id(m) in b):
                    self._update_region(m.bbox())
        self._update_controls()
        return True

    def undo(self):
        if self.doc is None or self.entry:
            return
        self._cancel_crop()
        self._change(self.doc.undo)

    def redo(self):
        if self.doc is None or self.entry:
            return
        self._cancel_crop()
        self._change(self.doc.redo)

    def clear_all(self):
        if self.doc is not None:
            self._change(self.doc.clear)

    def _update_controls(self):
        if self.doc is None:
            return
        self.undo_btn.set_enabled(self.doc.can_undo())
        self.redo_btn.set_enabled(self.doc.can_redo())
        self.zoom_btn.set_text(f"{round(self.scale * 100)}%")
        if getattr(self, "clear_btn", None) is not None and \
                self.clear_btn.winfo_exists():
            self.clear_btn.set_enabled(bool(self.doc.marks))
        if self.ed["tool"] == "crop":
            self._build_options()
        self._message(None)

    # ------------------------------------------------------------- tools
    def set_tool(self, tool, save=True):
        self._commit_text()
        if tool != "crop":
            self._cancel_crop()
        self.ed["tool"] = tool
        for k, b in self.tool_btns.items():
            b.set_selected(k == tool)
        self.canvas.configure(cursor=CURSORS[tool])
        self._build_options()
        if save:
            self.on_settings()

    def _build_options(self):
        S = ui.S
        if self.strip_inner is not None:
            self.strip_inner.destroy()
        f = self.strip_inner = tk.Frame(self.strip, bg=ui.STRIP, padx=S(14))
        f.pack(fill="both", expand=True)
        tool = self.ed["tool"]
        self.clear_btn = None
        tk.Label(f, text=dict(TOOLS)[tool], font="ss.bold", bg=ui.STRIP,
                 fg=ui.TEXT, width=11, anchor="w").pack(side="left")
        if tool in ("pen", "highlighter", "shapes", "text"):
            opts = self.ed[tool]
            if tool == "shapes":
                self.shape_btns = {}
                for key, label in SHAPE_NAMES:
                    b = ui.Button(f, "", lambda k=key: self._set_shape(k),
                                  icon=key, bg=ui.STRIP, padx=S(7), height=S(34))
                    b.set_selected(self.ed["shape"] == key)
                    b.pack(side="left", padx=(0, S(2)))
                    self.shape_btns[key] = b
                ui.vsep(f, ui.STRIP, S(26)).pack(side="left", padx=S(6))
            self.swatches = []
            for name, col in PALETTE:
                sw = ui.Swatch(f, col, self._set_color, bg=ui.STRIP)
                sw.set_selected(col == opts["color"])
                sw.pack(side="left", padx=S(1))
                self.swatches.append(sw)
            ui.vsep(f, ui.STRIP, S(26)).pack(side="left", padx=S(8))
            tk.Label(f, text="Size" if tool == "text" else "Thickness",
                     font="ss.body", bg=ui.STRIP, fg=ui.TEXT2).pack(
                side="left", padx=(0, S(8)))
            names = (("Small", "Medium", "Large") if tool == "text"
                     else ("Thin", "Medium", "Thick"))
            self.size_btns = []
            for i, n in enumerate(names):
                b = ui.Button(f, n, lambda i=i: self._set_size(i), bg=ui.STRIP,
                              icon=None if tool == "text" else f"w{i + 1}",
                              padx=S(10), height=S(32))
                b.set_selected(opts["size"] == i)
                b.pack(side="left", padx=(0, S(2)))
                self.size_btns.append(b)
        elif tool == "eraser":
            tk.Label(f, text="Click or drag over a mark to remove it. "
                     "The screenshot itself is never changed.",
                     font="ss.body", bg=ui.STRIP, fg=ui.TEXT2).pack(side="left")
            self.clear_btn = ui.Button(f, "Clear all marks", self.clear_all,
                                       style="outline", bg=ui.STRIP,
                                       height=S(32))
            self.clear_btn.pack(side="left", padx=S(16))
            self.clear_btn.set_enabled(bool(self.doc and self.doc.marks))
        elif tool == "crop":
            tk.Label(f, text="Drag to choose the part to keep, then press "
                     "Enter. Drag the edges to adjust.", font="ss.body",
                     bg=ui.STRIP, fg=ui.TEXT2).pack(side="left")
            b = ui.Button(f, "Apply", self.apply_crop, style="accent",
                          bg=ui.STRIP, height=S(32))
            b.pack(side="left", padx=(S(16), S(6)))
            b.set_enabled(self.crop_rect is not None)
            b = ui.Button(f, "Cancel", self._cancel_crop, style="outline",
                          bg=ui.STRIP, height=S(32))
            b.pack(side="left")
            b.set_enabled(self.crop_rect is not None)
            if self.doc is not None and self.doc.crop:
                ui.Button(f, "Reset crop", self.reset_crop, style="outline",
                          bg=ui.STRIP, height=S(32)).pack(side="left",
                                                           padx=S(6))

    def _set_color(self, col):
        tool = self.ed["tool"]
        self.ed[tool]["color"] = col
        for sw in self.swatches:
            sw.set_selected(sw.color == col)
        if self.entry:
            self.entry[0].configure(fg=col, insertbackground=col)
        self.on_settings()

    def _set_size(self, i):
        tool = self.ed["tool"]
        self.ed[tool]["size"] = i
        for j, b in enumerate(self.size_btns):
            b.set_selected(i == j)
        if self.entry:
            self.entry[0].configure(font=self._entry_font())
        self.on_settings()

    def _set_shape(self, k):
        self.ed["shape"] = k
        for key, b in self.shape_btns.items():
            b.set_selected(key == k)
        self.on_settings()

    def _width(self, tool):
        return SIZES[tool][self.ed[tool]["size"]] * ui.scale()

    # ----------------------------------------------------------- the view
    def _canvas_size(self):
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w <= 1 or h <= 1:                 # not laid out yet
            self.win.update_idletasks()
            w, h = c.winfo_width(), c.winfo_height()
        if w <= 1 or h <= 1:
            gw, gh = (int(v) for v in
                      self.win.geometry().split("+")[0].split("x"))
            w, h = gw - ui.S(18), gh - ui.S(160)
        return max(w, 50), max(h, 50)

    def _fit_scale(self):
        cw = self._canvas_size()[0]
        W = self.doc.size[0]
        return max(MIN_ZOOM, min(MAX_ZOOM, (cw - 2 * ui.S(16)) / W))

    def _doc_px(self):
        return scaled_size(self.doc.base, self.doc.crop, self.scale)

    def _update_scrollregion(self):
        cw, ch = self._canvas_size()
        Ws, Hs = self._doc_px()
        m = ui.S(16)
        if Ws + 2 * m <= cw:
            x0 = -((cw - Ws) // 2)
            x1 = x0 + cw
            self.hbar.grid_remove()
        else:
            x0, x1 = -m, Ws + m
            self.hbar.grid()
        if Hs + 2 * m <= ch:
            y0 = -((ch - Hs) // 2)
            y1 = y0 + ch
        else:
            y0, y1 = -m, Hs + m
        self.sr = (x0, y0, x1, y1)
        self.canvas.configure(scrollregion=self.sr)

    def _scroll_to(self, left, top):
        x0, y0, x1, y1 = self.sr
        self.canvas.xview_moveto((left - x0) / (x1 - x0))
        self.canvas.yview_moveto((top - y0) / (y1 - y0))

    def _refresh_all(self, top=False):
        """Scale or crop changed: rebuild tiles and scroll region."""
        self._reset_tiles()
        self._update_scrollregion()
        if top:
            self.canvas.xview_moveto(0)
            self.canvas.yview_moveto(0)
        self._ensure_tiles()
        self._draw_crop()
        self.zoom_btn.set_text(f"{round(self.scale * 100)}%")

    def _on_configure(self, e):
        if self.doc is None:
            return
        if self.fit_mode:
            s = self._fit_scale()
            if abs(s - self.scale) > 1e-3:
                self._zoom_to(s, keep_fit=True)
                return
        self._update_scrollregion()
        self._ensure_tiles()

    def _yview(self, *a):
        self.canvas.yview(*a)
        self._after_scroll()

    def _xview(self, *a):
        self.canvas.xview(*a)
        self._after_scroll()

    def _after_scroll(self):
        self._ensure_tiles()

    def _scroll_px(self, dy):
        self.canvas.yview_scroll(int(dy), "units")
        self._after_scroll()

    def _scroll_pages(self, n):
        ch = self._canvas_size()[1]
        self._scroll_px(n * max(ch - ui.S(60), ch // 2))

    def _jump(self, frac):
        self.canvas.yview_moveto(frac)
        self._after_scroll()

    def _wheel(self, e):
        if self.doc is None:
            return
        c = self.canvas
        under = self.win.winfo_containing(e.x_root, e.y_root)
        if under is not c and (self.entry is None or under is not self.entry[0]):
            return
        if e.num == 4:
            delta = 120
        elif e.num == 5:
            delta = -120
        else:
            delta = e.delta if IS_WIN or abs(e.delta) >= 120 else e.delta * 120
        notches = delta / 120
        x, y = e.x_root - c.winfo_rootx(), e.y_root - c.winfo_rooty()
        if e.state & 0x4:
            self._commit_text()
            self._zoom_to(self.scale * (1.15 ** notches), (x, y))
        elif e.state & 0x1:
            c.xview_scroll(int(-notches * ui.S(100)), "units")
            self._after_scroll()
        else:
            c.yview_scroll(int(-notches * ui.S(100)), "units")
            self._after_scroll()
        return "break"

    def _pan(self, e):
        self.canvas.scan_dragto(e.x, e.y, gain=1)
        self._after_scroll()

    def _zoom_to(self, z, anchor=None, keep_fit=False):
        if self.doc is None:
            return
        z = max(MIN_ZOOM, min(MAX_ZOOM, z))
        if not keep_fit:
            self.fit_mode = False
        if abs(z - self.scale) < 1e-4:
            self.zoom_btn.set_text(f"{round(self.scale * 100)}%")
            return
        self._commit_text()
        c = self.canvas
        cw, ch = self._canvas_size()
        ax, ay = anchor or (cw / 2, ch / 2)
        dx = c.canvasx(ax) / self.scale
        dy = c.canvasy(ay) / self.scale
        self.scale = z
        self._reset_tiles()
        self._update_scrollregion()
        self._scroll_to(dx * z - ax, dy * z - ay)
        self._ensure_tiles()
        self._draw_crop()
        self.zoom_btn.set_text(f"{round(z * 100)}%")

    def zoom_in(self):
        nxt = [z for z in ZOOM_STEPS if z > self.scale * 1.01]
        self._zoom_to(nxt[0] if nxt else MAX_ZOOM)

    def zoom_out(self):
        prv = [z for z in ZOOM_STEPS if z < self.scale / 1.01]
        self._zoom_to(prv[-1] if prv else MIN_ZOOM)

    def fit_width(self):
        if self.doc is None:
            return
        self.fit_mode = True
        self._zoom_to(self._fit_scale(), keep_fit=True)

    def actual_size(self):
        self._zoom_to(1.0)

    def toggle_fit(self):
        if self.doc is None:
            return
        if abs(self.scale - 1) < 1e-3:
            self.fit_width()
        else:
            self.actual_size()

    # ------------------------------------------------------------- tiles
    def _reset_tiles(self):
        if self.win is not None:
            self.canvas.delete("tile")
        self.tiles = {}
        if self._prefetch_job:
            self.root.after_cancel(self._prefetch_job)
            self._prefetch_job = None

    def _visible_tiles(self, margin=0):
        c = self.canvas
        cw, ch = self._canvas_size()
        Ws, Hs = self._doc_px()
        vx0, vy0 = c.canvasx(0), c.canvasy(0)
        cols = range(max(0, int(vx0 // TILE) - margin),
                     min((Ws - 1) // TILE, int((vx0 + cw - 1) // TILE) + margin) + 1)
        rows = range(max(0, int(vy0 // TILE) - margin),
                     min((Hs - 1) // TILE, int((vy0 + ch - 1) // TILE) + margin) + 1)
        return [(i, j) for j in rows for i in cols]

    def _tile_box(self, i, j):
        Ws, Hs = self._doc_px()
        return (i * TILE, j * TILE, min((i + 1) * TILE, Ws),
                min((j + 1) * TILE, Hs))

    def _render_marks(self):
        marks = self.doc.marks
        if self.erasing:
            gone = set(map(id, self.erasing))
            marks = tuple(m for m in marks if id(m) not in gone)
        if self.temp_mark is not None:
            marks = marks + (self.temp_mark,)
        return marks

    def _make_tile(self, i, j):
        box = self._tile_box(i, j)
        img = self.doc.render(box, self.scale, self._render_marks())
        ph = ImageTk.PhotoImage(img, master=self.win)
        item = self.canvas.create_image(box[0], box[1], image=ph, anchor="nw",
                                        tags="tile")
        self.canvas.tag_lower(item)
        self.tiles[(i, j)] = (ph, item)

    def _ensure_tiles(self):
        if self.doc is None:
            return
        for key in self._visible_tiles():
            if key not in self.tiles:
                self._make_tile(*key)
        if self._prefetch_job is None:
            self._prefetch_job = self.root.after(30, self._prefetch)

    def _prefetch(self):
        """In idle moments, render the tiles just outside the view, one at a
        time, so scrolling rarely waits; forget tiles far away."""
        self._prefetch_job = None
        if self.doc is None or self.drag is not None:
            return
        want = self._visible_tiles(margin=2)
        for key in want:
            if key not in self.tiles:
                self._make_tile(*key)
                self._prefetch_job = self.root.after(1, self._prefetch)
                return
        if len(self.tiles) > len(want) + 8:
            keep = set(want)
            for key in list(self.tiles):
                if key not in keep:
                    self.canvas.delete(self.tiles.pop(key)[1])

    def _update_region(self, bbox):
        """Repaint the tiles' pixels inside bbox (image coords)."""
        if self.doc is None:
            return
        s = self.scale
        ox, oy = self.doc.offset
        Ws, Hs = self._doc_px()
        x0 = max(0, math.floor((bbox[0] - ox) * s) - 1)
        y0 = max(0, math.floor((bbox[1] - oy) * s) - 1)
        x1 = min(Ws, math.ceil((bbox[2] - ox) * s) + 1)
        y1 = min(Hs, math.ceil((bbox[3] - oy) * s) + 1)
        if x1 <= x0 or y1 <= y0:
            return
        marks = self._render_marks()
        for (i, j), (ph, item) in self.tiles.items():
            tx0, ty0, tx1, ty1 = self._tile_box(i, j)
            ix0, iy0 = max(x0, tx0), max(y0, ty0)
            ix1, iy1 = min(x1, tx1), min(y1, ty1)
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            sub = self.doc.render((ix0, iy0, ix1, iy1), s, marks)
            small = ImageTk.PhotoImage(sub, master=self.win)
            self.canvas.tk.call(str(ph), "copy", str(small), "-to",
                                ix0 - tx0, iy0 - ty0)

    # ---------------------------------------------------- coordinates
    def _to_image(self, e):
        c = self.canvas
        ox, oy = self.doc.offset
        W, H = self.doc.size
        x = min(max(c.canvasx(e.x) / self.scale, 0), W)
        y = min(max(c.canvasy(e.y) / self.scale, 0), H)
        return (x + ox, y + oy)

    def _to_canvas(self, p):
        ox, oy = self.doc.offset
        return ((p[0] - ox) * self.scale, (p[1] - oy) * self.scale)

    # ------------------------------------------------------------ mouse
    def _press(self, e):
        if self.doc is None:
            return
        self.canvas.focus_set()
        tool = self.ed["tool"]
        if self.entry is not None:
            self._commit_text()
            if tool == "text":
                return
        p = self._to_image(e)
        if tool in ("pen", "highlighter"):
            self.drag = {"pts": [p], "item": None}
            if tool == "pen":
                x, y = self._to_canvas(p)
                w = self._width("pen") * self.scale
                self.drag["item"] = self.canvas.create_line(
                    x, y, x + 0.01, y, fill=self.ed["pen"]["color"],
                    width=max(1, w), capstyle="round", joinstyle="round",
                    tags="overlay")
            else:
                self._hl_update(p, p)
        elif tool == "eraser":
            self.drag = {"last": p}
            self._erase_at(p, p)
        elif tool == "shapes":
            self.drag = {"start": p, "end": p, "item": None}
        elif tool == "text":
            self._start_text(p)
        elif tool == "crop":
            self._crop_press(e, p)

    def _motion(self, e):
        if self.doc is None or self.drag is None:
            return
        tool = self.ed["tool"]
        p = self._to_image(e)
        shift = bool(e.state & 0x1)
        d = self.drag
        if tool in ("pen", "highlighter"):
            pts = d["pts"]
            prev = pts[-1]
            if shift:
                d["pts"] = pts = [pts[0], p]
                d["straight"] = True
            else:
                if d.get("straight"):
                    d["pts"] = pts = [pts[0]]
                    d["straight"] = False
                pts.append(p)
            if tool == "pen":
                coords = [v for q in pts for v in self._to_canvas(q)]
                if len(coords) == 2:
                    coords += [coords[0] + 0.01, coords[1]]
                self.canvas.coords(d["item"], *coords)
            else:
                self._hl_update(prev, p)
        elif tool == "eraser":
            self._erase_at(d["last"], p)
            d["last"] = p
        elif tool == "shapes":
            shape = self.ed["shape"]
            end = constrain(shape, d["start"], p) if shift else p
            d["end"] = end
            self._shape_preview(shape, d)
        elif tool == "crop":
            self._crop_motion(p)

    def _release(self, e):
        if self.doc is None or self.drag is None:
            return
        tool = self.ed["tool"]
        d = self.drag
        if tool == "pen":
            self.canvas.delete(d["item"])
            pts = d["pts"] if d.get("straight") else smooth_stroke(
                d["pts"], 1.0 / max(self.scale, 0.25))
            m = Mark("pen", pts, self.ed["pen"]["color"], self._width("pen"))
            self.drag = None
            self._change(lambda: self.doc.add(m) or True)
        elif tool == "highlighter":
            m = self.temp_mark
            self.temp_mark = None
            self.drag = None
            if m is not None:
                self._change(lambda: self.doc.add(m) or True)
        elif tool == "eraser":
            gone = self.erasing
            self.drag = None
            if gone:
                self._change(lambda: self.doc.erase(gone))
            self.erasing = []
        elif tool == "shapes":
            if d["item"]:
                self.canvas.delete(d["item"])
            self.drag = None
            a, b = d["start"], d["end"]
            if math.hypot(b[0] - a[0], b[1] - a[1]) * self.scale >= 3:
                m = Mark(self.ed["shape"], [a, b], self.ed["shapes"]["color"],
                         self._width("shapes"))
                self._change(lambda: self.doc.add(m) or True)
        elif tool == "crop":
            self._crop_release()

    def _end_drag(self):
        if self.drag and self.drag.get("item") and self.win:
            self.canvas.delete(self.drag["item"])
        self.drag = None
        self.temp_mark = None
        self.erasing = []

    def _hl_update(self, prev, p):
        d = self.drag
        old = self.temp_mark
        self.temp_mark = Mark("highlighter", d["pts"],
                              self.ed["highlighter"]["color"],
                              self._width("highlighter"))
        if d.get("straight") or old is None or len(d["pts"]) < 3:
            # the whole stroke may have moved: repaint old and new areas
            if old is not None:
                self._update_region(old.bbox())
            self._update_region(self.temp_mark.bbox())
        else:
            w = self.temp_mark.width
            self._update_region((min(prev[0], p[0]) - w, min(prev[1], p[1]) - w,
                                 max(prev[0], p[0]) + w, max(prev[1], p[1]) + w))

    def _erase_at(self, a, b):
        tol = max(ui.S(6) / self.scale, 2)
        steps = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / max(tol, 1)))
        for k in range(steps + 1):
            t = k / steps
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            gone = set(map(id, self.erasing))
            for m in reversed(self.doc.marks):
                if id(m) in gone:
                    continue
                bx0, by0, bx1, by1 = m.bbox()
                if bx0 - tol <= x <= bx1 + tol and by0 - tol <= y <= by1 + tol \
                        and m.distance(x, y) <= tol:
                    self.erasing.append(m)
                    self._update_region(m.bbox())
                    break

    def _shape_preview(self, shape, d):
        c = self.canvas
        if d["item"]:
            c.delete(d["item"])
        (x0, y0), (x1, y1) = self._to_canvas(d["start"]), self._to_canvas(d["end"])
        w = max(1, self._width("shapes") * self.scale)
        col = self.ed["shapes"]["color"]
        if shape in ("arrow", "line"):
            kw = {}
            if shape == "arrow":
                hl = (10 + 2.6 * self._width("shapes")) * self.scale
                kw = {"arrow": "last", "arrowshape": (hl, hl, hl * 0.55)}
            d["item"] = c.create_line(x0, y0, x1, y1, fill=col, width=w,
                                      capstyle="round", tags="overlay", **kw)
        elif shape == "rect":
            d["item"] = c.create_rectangle(x0, y0, x1, y1, outline=col, width=w,
                                           tags="overlay")
        else:
            d["item"] = c.create_oval(x0, y0, x1, y1, outline=col, width=w,
                                      tags="overlay")

    def _hover(self, e):
        if self.doc is None or self.ed["tool"] != "crop" or self.drag:
            return
        mode = self._crop_hit(e)
        cur = {"move": "fleur", "l": "sb_h_double_arrow", "r": "sb_h_double_arrow",
               "t": "sb_v_double_arrow", "b": "sb_v_double_arrow"}
        if mode in ("lt", "rb"):
            c = "size_nw_se" if IS_WIN else "bottom_right_corner"
        elif mode in ("rt", "lb"):
            c = "size_ne_sw" if IS_WIN else "bottom_left_corner"
        else:
            c = cur.get(mode, "crosshair")
        self.canvas.configure(cursor=c)

    # -------------------------------------------------------------- text
    def _entry_font(self):
        px = max(6, round(self._width("text") * self.scale))
        return (ui.family(), -px, "bold")

    def _start_text(self, p):
        col = self.ed["text"]["color"]
        var = tk.StringVar(self.win)
        ent = tk.Entry(self.canvas, textvariable=var, font=self._entry_font(), fg=col,
                       insertbackground=col, bg="#ffffff", relief="flat", bd=0,
                       highlightthickness=max(1, ui.S(1)),
                       highlightcolor=ui.ACCENT, highlightbackground=ui.ACCENT,
                       width=4)
        x, y = self._to_canvas(p)
        pad = max(1, ui.S(1)) + 1
        item = self.canvas.create_window(x - pad, y, window=ent, anchor="w",
                                         tags="overlay")
        self.entry = (ent, item, p)
        ent.bind("<Return>", lambda e: (self._commit_text(), "break")[1])
        ent.bind("<KP_Enter>", lambda e: (self._commit_text(), "break")[1])
        ent.bind("<Escape>", lambda e: (self._cancel_text(), "break")[1])
        ent._var = var
        var.trace_add("write", lambda *a: ent.configure(
            width=max(4, len(var.get()) + 2)))
        ent.focus_set()

    def _commit_text(self):
        if self.entry is None:
            return
        ent, item, p = self.entry
        text = ent.get().strip()
        self.entry = None
        try:
            self.canvas.delete(item)
            ent.destroy()
        except tk.TclError:
            pass
        if text and self.doc is not None:
            m = Mark("text", [p], self.ed["text"]["color"], self._width("text"),
                     text=text)
            self._change(lambda: self.doc.add(m) or True)
        self.canvas.focus_set()

    def _cancel_text(self):
        if self.entry is None:
            return
        ent, item, _ = self.entry
        self.entry = None
        self.canvas.delete(item)
        ent.destroy()
        self.canvas.focus_set()

    # -------------------------------------------------------------- crop
    def _crop_hit(self, e):
        if self.crop_rect is None:
            return None
        c = self.canvas
        x, y = c.canvasx(e.x), c.canvasy(e.y)
        (x0, y0), (x1, y1) = (self._to_canvas(self.crop_rect[:2]),
                              self._to_canvas(self.crop_rect[2:]))
        t = ui.S(8)
        if not (x0 - t <= x <= x1 + t and y0 - t <= y <= y1 + t):
            return None
        h = ("l" if abs(x - x0) <= t else "r" if abs(x - x1) <= t else "")
        v = ("t" if abs(y - y0) <= t else "b" if abs(y - y1) <= t else "")
        if h or v:
            return h + v
        return "move"

    def _crop_press(self, e, p):
        mode = self._crop_hit(e)
        if mode is None:
            self.drag = {"mode": "new", "start": p}
            self.crop_rect = (p[0], p[1], p[0], p[1])
        else:
            self.drag = {"mode": mode, "start": p, "rect": self.crop_rect}
        self._draw_crop()

    def _crop_motion(self, p):
        d = self.drag
        ox, oy = self.doc.offset
        W, H = self.doc.size
        lim = (ox, oy, ox + W, oy + H)
        if d["mode"] == "new":
            sx, sy = d["start"]
            self.crop_rect = (min(sx, p[0]), min(sy, p[1]),
                              max(sx, p[0]), max(sy, p[1]))
        elif d["mode"] == "move":
            x0, y0, x1, y1 = d["rect"]
            dx = min(max(p[0] - d["start"][0], lim[0] - x0), lim[2] - x1)
            dy = min(max(p[1] - d["start"][1], lim[1] - y0), lim[3] - y1)
            self.crop_rect = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
        else:
            x0, y0, x1, y1 = d["rect"]
            if "l" in d["mode"]:
                x0 = p[0]
            if "r" in d["mode"]:
                x1 = p[0]
            if "t" in d["mode"]:
                y0 = p[1]
            if "b" in d["mode"]:
                y1 = p[1]
            self.crop_rect = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        self._draw_crop()

    def _crop_release(self):
        self.drag = None
        r = self.crop_rect
        if r and ((r[2] - r[0]) * self.scale < 4 or (r[3] - r[1]) * self.scale < 4):
            self.crop_rect = None
            self._draw_crop()
        self._build_options()

    def _draw_crop(self):
        if self.win is None:
            return
        c = self.canvas
        c.delete("crop")
        if self.crop_rect is None or self.doc is None:
            return
        Ws, Hs = self._doc_px()
        (x0, y0), (x1, y1) = (self._to_canvas(self.crop_rect[:2]),
                              self._to_canvas(self.crop_rect[2:]))
        dim = dict(fill="#000000", stipple="gray50", width=0, tags="crop")
        for box in ((0, 0, Ws, y0), (0, y1, Ws, Hs), (0, y0, x0, y1),
                    (x1, y0, Ws, y1)):
            if box[2] > box[0] and box[3] > box[1]:
                c.create_rectangle(*box, **dim)
        c.create_rectangle(x0, y0, x1, y1, outline="#ffffff",
                           width=max(1, ui.S(2)), tags="crop")
        c.create_rectangle(x0, y0, x1, y1, outline=ui.ACCENT, dash=(4, 4),
                           width=max(1, ui.S(1)), tags="crop")
        h = ui.S(5)
        for hx in (x0, (x0 + x1) / 2, x1):
            for hy in (y0, (y0 + y1) / 2, y1):
                if hx == (x0 + x1) / 2 and hy == (y0 + y1) / 2:
                    continue
                c.create_rectangle(hx - h, hy - h, hx + h, hy + h,
                                   fill="#ffffff", outline=ui.ACCENT,
                                   width=max(1, ui.S(1)), tags="crop")

    def apply_crop(self):
        if self.doc is None or self.crop_rect is None:
            return
        r = self.crop_rect
        self.crop_rect = None
        self.canvas.delete("crop")
        self._change(lambda: self.doc.set_crop(r))
        self._build_options()

    def _cancel_crop(self):
        if self.crop_rect is None:
            return
        self.crop_rect = None
        if self.drag and "mode" in self.drag:
            self.drag = None
        self._draw_crop()
        if self.win is not None and self.ed["tool"] == "crop":
            self._build_options()

    def reset_crop(self):
        if self.doc is not None:
            self._cancel_crop()
            self._change(self.doc.reset_crop)
            self._build_options()

    # -------------------------------------------------------------- keys
    def _ctrl_key(self, e):
        k = e.keysym.lower()
        if self.entry is not None and k not in ("s",):
            return None                       # typing: the entry handles it
        if k == "c":
            self.copy()
        elif k == "s":
            self.save()
        elif k == "z":
            self.redo() if e.state & 0x1 else self.undo()
        elif k == "y":
            self.redo()
        elif k in ("0", "parenright"):
            self.fit_width()
        elif k in ("1", "exclam"):
            self.actual_size()
        elif k in ("plus", "equal", "kp_add"):
            self.zoom_in()
        elif k in ("minus", "underscore", "kp_subtract"):
            self.zoom_out()
        else:
            return None
        return "break"

    def _nav_key(self, fn):
        if self.entry is not None or self.doc is None:
            return None
        fn()
        return "break"

    def _escape(self, e):
        if self.entry is not None:
            return
        if self.crop_rect is not None:
            self._cancel_crop()

    def _return(self, e):
        if self.entry is None and self.ed["tool"] == "crop" and self.crop_rect:
            self.apply_crop()

    # ------------------------------------------------------------ status
    def _message(self, text, error=False, keep=False):
        """Show a short message in the status bar (None: the default line)."""
        if self.win is None:
            return
        if self._msg_job:
            self.root.after_cancel(self._msg_job)
            self._msg_job = None
        if text is None:
            if self.doc is None:
                text = ""
            else:
                W, H = self.doc.base.size
                text = f"{W} × {H} px"
                if self.doc.crop:
                    w, h = self.doc.size
                    text = f"{w} × {h} px (cropped from {W} × {H})"
                text += f"  ·  saved in {short_folder(os.path.dirname(self.path))}"
            self.status_l.configure(text=text, fg=ui.TEXT2)
            return
        self.status_l.configure(text=text, fg=ui.ERROR if error else ui.TEXT)
        if not keep:
            self._msg_job = self.root.after(4000 if not error else 8000,
                                            lambda: self._message(None))


def main():
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    if len(sys.argv) < 2:
        print("usage: python viewer.py some.png")
        raise SystemExit(2)
    path = os.path.abspath(sys.argv[1])
    root = tk.Tk()
    root.withdraw()
    ui.init(root)
    settings = {"folder": os.path.dirname(path)}
    v = Viewer(root, settings, standalone=True)
    v.show_image(path)
    root.mainloop()


if __name__ == "__main__":
    main()
