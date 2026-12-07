#!/usr/bin/env python3
"""ScrollShot — screenshot a whole scrolling page, not just what's visible.

Flow:
  1. Click "New screenshot" (or press the shortcut, or click the tray icon).
  2. Cursor becomes a cross: click the screen you want (click on the page
     content itself — that's where scrolling will happen).
  3. Flash = first shot taken. If the page scrolls, cursor becomes an arrow.
  4. Click anywhere  -> scroll down and capture the next part.
     Double-click    -> stitch everything so far and save.
     Reaching bottom -> saves automatically.
     Esc / right-click -> cancel.
  5. The image is saved, copied to the clipboard and opened in the editor
     (viewer.py) ready to mark up.
"""
import os
import subprocess
import sys
import time
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, ttk

import mss
import numpy as np
from PIL import Image, ImageTk
from pynput.mouse import Controller as MouseController

from stitcher import change_bounds, similar, stitch

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

if IS_WIN:
    # Use real pixels so Tk, mouse and screen-capture coordinates all agree
    # on scaled (125%, 150%...) displays.
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

import json
import queue
import threading

from clipboard import copy_image
from hotkey import GlobalHotkey, describe
import ui
from viewer import DEFAULT_EDITOR, Viewer, editor_settings, list_pngs

APP_NAME = "ScrollShot"
DOUBLE_CLICK_MS = 300
# A fully transparent window lets clicks fall through on some systems,
# so the click-catching overlay is *almost* transparent.
CATCHER_ALPHA = 0.05 if IS_MAC else 0.01
FONT = "Segoe UI" if IS_WIN else "Helvetica"
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Pictures", "ScrollShot")
DEFAULT_HOTKEY = {"enabled": True, "mods": ["ctrl", "alt"], "vk": 0x43,
                  "key": "C", "double": True}          # Ctrl+Alt+C, C
DEFAULTS = {"folder": DEFAULT_DIR, "copy_to_clipboard": True, "scroll_step": 5,
            "hotkey": DEFAULT_HOTKEY, "open_editor": True,
            "editor": DEFAULT_EDITOR}
DOUBLE_PRESS_S = 0.6     # second press must come within this time


def _base_dir():
    """Folder holding bundled files (icon) — works for script and .exe."""
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def _load_top(path, rows=1200):
    """The top `rows` rows of a PNG without decoding the rest (screenshots
    can be 30,000 px tall). Returns (image, full size)."""
    img = Image.open(path)
    size = img.size
    w, h = size
    if h > rows and img.format == "PNG" and not img.info.get("interlace"):
        try:
            img._size = (w, rows)
            img.tile = [t._replace(extents=(0, 0, w, rows))
                        if hasattr(t, "_replace") else (t[0], (0, 0, w, rows),
                                                        t[2], t[3])
                        for t in img.tile]
            img.load()
            return img, size
        except Exception:
            img = Image.open(path)
    img.load()
    return img, size


def _thumbnail(img, tw, th):
    """A tw x th thumbnail cropped from the top of the image."""
    w, h = img.size
    ch = min(h, max(1, round(w * th / tw)))
    top = img.crop((0, 0, w, ch)).convert("RGB")
    top = top.resize((tw, max(1, round(ch * tw / w))), Image.LANCZOS)
    out = Image.new("RGB", (tw, th), "#f1f2f4")
    out.paste(top, (0, 0))
    return out


def _settings_path():
    if IS_WIN:
        root = os.environ.get("APPDATA", os.path.expanduser("~"))
    elif IS_MAC:
        root = os.path.expanduser("~/Library/Application Support")
    else:
        root = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    return os.path.join(root, APP_NAME, "settings.json")


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(_settings_path(), encoding="utf-8") as fh:
            s.update({k: v for k, v in json.load(fh).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    hk = s.get("hotkey")
    s["hotkey"] = dict(DEFAULT_HOTKEY, **hk) if isinstance(hk, dict) \
        else dict(DEFAULT_HOTKEY)
    s["open_editor"] = bool(s.get("open_editor", True))
    editor_settings(s)
    return s


def save_settings(s):
    p = _settings_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(s, fh, indent=2)


# ---------------------------------------------------- start with Windows
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _launch_command():
    if getattr(sys, "frozen", False):                 # installed .exe
        return f'"{sys.executable}" --tray'
    pyw = sys.executable.replace("python.exe", "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}" --tray'


def autostart_enabled():
    if not IS_WIN:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
        return True
    except OSError:
        return False


def set_autostart(on):
    if not IS_WIN:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, _launch_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


def alternative_spots(mon, point, count=6, avoid=None):
    """Other places to try the mouse wheel when the click spot didn't scroll:
    the same column, at other heights, from the middle of the screen out. A
    side panel's header and footer stay put and swallow the wheel, while its
    body scrolls. avoid: (top, bottom) screen rows to leave out, the part that
    just scrolled as far as it can (a list inside a page): the wheel has to
    go somewhere else for the page itself to move."""
    x, y = point
    spots = []
    for f in (0.5, 0.35, 0.65, 0.25, 0.75, 0.15, 0.85, 0.05, 0.95):
        sy = int(mon["top"] + mon["height"] * f)
        if avoid and avoid[0] <= sy < avoid[1]:
            continue
        if abs(sy - y) >= 60:                  # not just next to the failed one
            spots.append((x, sy))
    return spots[:count]


class ScrollShot:
    def __init__(self):
        # Before Tk: the shortcut thread must exist before the first window.
        self.hotkey = GlobalHotkey(self._hotkey_from_thread)
        self.root = tk.Tk()
        self.root.title("ScrollShot")
        self.root.resizable(False, False)
        ui.init(self.root)

        self.sct = getattr(mss, "MSS", mss.mss)()
        self.mouse = MouseController()
        self.settings = load_settings()
        self.status = tk.StringVar(value="Ready")
        self.last_file = None
        self.last_copied = False
        self.has_tray = False
        self.viewer_was_visible = False
        self.viewer = Viewer(self.root, self.settings,
                             on_settings=lambda: save_settings(self.settings))

        self.overlays = []      # windows currently on screen
        self.monitor = None
        self.point = None       # where the user clicked
        self.scroll_point = None  # where the wheel works (if not the click)
        self.searched = False     # already looked for another spot while stuck
        self.frames = []
        self.pending_click = None
        self.busy = False
        self.finish_requested = False
        self.note = ""
        self.catcher = None
        self.hud = None
        self.capture_exclusion = True
        self._last_hotkey = 0.0
        self.hint = tk.StringVar()

        self._build_main()

    # ------------------------------------------------------------- main UI
    def _build_main(self):
        r = self.root
        S = ui.S
        r.configure(bg=ui.WHITE)
        ui.set_app_icon(r)
        frm = tk.Frame(r, bg=ui.WHITE, padx=S(20), pady=S(18))
        frm.pack(fill="both", expand=True)
        self.card_w = S(340)
        self.new_btn = ui.Button(frm, "New screenshot", self.start,
                                 style="accent", icon="plus_big",
                                 width=self.card_w, height=S(46),
                                 font_name="big")
        self.new_btn.pack(fill="x")
        self.hint_l = tk.Label(frm, textvariable=self.hint, font="ss.small",
                               bg=ui.WHITE, fg=ui.TEXT2)
        tk.Label(frm, text="Last screenshot", font="ss.bold", bg=ui.WHITE,
                 fg=ui.TEXT).pack(anchor="w", pady=(S(18), S(8)))
        self.hint_anchor = self.new_btn
        self.card = tk.Canvas(frm, width=self.card_w, height=S(88),
                              bg=ui.WHITE, highlightthickness=0, bd=0)
        self.card.pack(fill="x")
        self.card.bind("<Enter>", lambda e: self._draw_card(hover=True))
        self.card.bind("<Leave>", lambda e: self._draw_card(hover=False))
        self.card.bind("<ButtonRelease-1>", lambda e: self.open_last())
        self.card_info = None          # (path, size, thumb PhotoImage, note)
        row = tk.Frame(frm, bg=ui.WHITE)
        row.pack(fill="x", pady=(S(14), 0))
        ui.Button(row, "Settings", self.open_settings, icon="gear",
                  padx=S(6)).pack(side="left")
        ui.Button(row, "Open folder",
                  lambda: self.reveal(self.settings["folder"]), icon="folder",
                  padx=S(6)).pack(side="right")
        self.status_l = tk.Label(frm, textvariable=self.status, font="ss.small",
                                 bg=ui.WHITE, fg=ui.TEXT2, anchor="w",
                                 justify="left", wraplength=self.card_w)
        self.status_l.pack(fill="x", pady=(S(6), 0))
        self._draw_card()

    def set_status(self, text, error=False):
        self.status.set(text)
        self.status_l.configure(fg=ui.ERROR if error else ui.TEXT2)

    def _show_hint(self, text):
        self.hint.set(text)
        if text:
            self.hint_l.pack(after=self.hint_anchor, anchor="center",
                             pady=(ui.S(7), 0))
        else:
            self.hint_l.pack_forget()

    # ---- "Last screenshot" card
    def refresh_card(self, path=None, img=None, note=None):
        """Show the newest PNG in the save folder (or `path`, with its image
        already in memory as `img`)."""
        if path is None:
            files = list_pngs(self.settings["folder"])
            path = files[0] if files else None
        if path is None:
            self.card_info = None
            self._draw_card()
            return
        try:
            if img is not None:
                size, top = img.size, img
            else:
                top, size = _load_top(path)
            thumb = ImageTk.PhotoImage(_thumbnail(top, ui.S(96), ui.S(64)),
                                       master=self.root)
        except Exception:
            size, thumb = None, None
        if note is None:
            if path == self.last_file and self.last_copied:
                note = "copied"
            else:
                try:
                    note = datetime.fromtimestamp(os.path.getmtime(path)) \
                        .strftime("%d %b, %H:%M").lstrip("0")
                except OSError:
                    note = ""
        self.card_info = (path, size, thumb, note)
        self._draw_card()

    def _draw_card(self, hover=False):
        c, S = self.card, ui.S
        c.delete("all")
        w, h = max(c.winfo_width(), self.card_w), S(88)
        if self.card_info is None:
            c.configure(cursor="arrow")
            c.create_image(0, 0, anchor="nw", image=ui.rounded(
                w, h, S(8), "#fbfbfc", "#c3c7cd", max(1, S(1)), ui.WHITE,
                dash=True))
            c.create_text(w // 2, h // 2, width=w - S(40), justify="center",
                          font="ss.small", fill=ui.TEXT2,
                          text="Nothing yet. Click New screenshot, then click "
                               "the page you want to capture.")
            return
        c.configure(cursor="hand2")
        path, size, thumb, note = self.card_info
        c.create_image(0, 0, anchor="nw", image=ui.rounded(
            w, h, S(8), "#f5f8fd" if hover else ui.WHITE,
            "#b9cbe8" if hover else ui.BORDER, max(1, S(1)), ui.WHITE))
        x = S(12)
        if thumb is not None:
            ty = (h - thumb.height()) // 2
            c.create_image(x, ty, anchor="nw", image=thumb)
            c.create_rectangle(x, ty, x + thumb.width() - 1,
                               ty + thumb.height() - 1, outline=ui.BORDER)
            x += thumb.width() + S(12)
        name = os.path.basename(path)
        f = ui.font("bold")
        room = w - x - S(12)
        if f.measure(name) > room:
            head, tail = name[:-3], name[-3:]
            while len(head) > 4 and f.measure(head + "…" + tail) > room:
                head = head[:-1]
            name = head + "…" + tail
        c.create_text(x, S(16), anchor="nw", text=name, font=f, fill=ui.TEXT)
        meta = f"{size[0]} × {size[1]}" if size else ""
        if note:
            meta += f"  ·  {note}" if meta else note
        c.create_text(x, S(38), anchor="nw", text=meta, font="ss.small",
                      fill=ui.TEXT2)
        c.create_text(x, S(57), anchor="nw", text="Open to view and mark up",
                      font="ss.small", fill=ui.ACCENT)

    def open_last(self):
        if self.card_info is None:
            return
        path = self.card_info[0]
        if not os.path.exists(path):
            self.refresh_card()
            return
        self.viewer.open_path(path)

    def open_viewer(self):
        """Tray: open the newest screenshot."""
        files = list_pngs(self.settings["folder"])
        if not files:
            self.show_window()
            self.set_status("No screenshots yet.")
            return
        self.viewer.open_path(files[0])

    # ---- settings window
    def open_settings(self):
        S = ui.S
        if getattr(self, "settings_win", None) is not None and \
                self.settings_win.winfo_exists():
            self.settings_win.deiconify()
            self.settings_win.lift()
            self.settings_win.focus_force()
            return
        win = self.settings_win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("ScrollShot settings")
        ui.set_app_icon(win)
        win.configure(bg=ui.WHITE)
        win.resizable(False, False)
        if self.root.state() == "normal":
            win.transient(self.root)
        f = ttk.Frame(win, padding=(S(20), S(18), S(20), S(18)))
        f.pack(fill="both", expand=True)
        f.columnconfigure(0, weight=1)

        folder = tk.StringVar(value=self.settings["folder"])
        copy = tk.BooleanVar(value=self.settings["copy_to_clipboard"])
        editor = tk.BooleanVar(value=self.settings["open_editor"])
        step = tk.IntVar(value=self.settings["scroll_step"])
        auto = tk.BooleanVar(value=autostart_enabled())
        hk = dict(self.settings["hotkey"])
        hk_on = tk.BooleanVar(value=hk["enabled"])
        hk_double = tk.BooleanVar(value=hk["double"])
        hk_text = tk.StringVar()
        recording = {"on": False, "held": set()}
        # Release the shortcut while this window is open so it can be re-recorded.
        self.hotkey.stop()

        def refresh_hk_text():
            hk["double"] = bool(hk_double.get())
            hk_text.set(describe(hk))
        refresh_hk_text()

        ttk.Label(f, text="Settings", font="ss.title").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, S(14)))
        ttk.Label(f, text="Save screenshots to").grid(row=1, column=0,
                                                      columnspan=2, sticky="w")
        ttk.Entry(f, textvariable=folder, width=44).grid(
            row=2, column=0, sticky="we", pady=(S(4), 0), ipady=S(2))

        def browse():
            d = filedialog.askdirectory(parent=win, initialdir=folder.get())
            if d:
                folder.set(d)
        ttk.Button(f, text="Browse…", command=browse).grid(
            row=2, column=1, padx=(S(8), 0), pady=(S(4), 0))

        opts = ttk.Frame(f)
        opts.grid(row=3, column=0, columnspan=2, sticky="w", pady=(S(14), 0))
        ttk.Checkbutton(opts, text="Copy to clipboard after saving",
                        variable=copy).pack(anchor="w")
        ttk.Checkbutton(opts, text="Open the editor after each capture",
                        variable=editor).pack(anchor="w", pady=(S(6), 0))
        if IS_WIN:
            ttk.Checkbutton(opts, text="Start with Windows (runs in the tray)",
                            variable=auto).pack(anchor="w", pady=(S(6), 0))
        row = ttk.Frame(opts)
        row.pack(anchor="w", pady=(S(10), 0))
        ttk.Label(row, text="Scroll per click (mouse-wheel notches)").pack(
            side="left")
        ttk.Spinbox(row, from_=1, to=30, width=4, textvariable=step).pack(
            side="left", padx=S(8))

        ui.hline(f).grid(row=4, column=0, columnspan=2, sticky="we",
                         pady=S(16))
        sc = ttk.Frame(f)
        sc.grid(row=5, column=0, columnspan=2, sticky="we")
        ttk.Label(sc, text="Keyboard shortcut", font="ss.bold").grid(
            row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(sc, text="Works from any app, even when ScrollShot is in "
                  "the tray.", style="Secondary.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(S(2), S(8)))
        ttk.Checkbutton(sc, text="Enabled", variable=hk_on).grid(
            row=2, column=0, sticky="w")
        rec_btn = ttk.Button(sc, textvariable=hk_text, width=24)
        rec_btn.grid(row=2, column=1, sticky="w", padx=(S(12), 0))
        ttk.Checkbutton(sc, text="Press the last key twice", variable=hk_double,
                        command=refresh_hk_text).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(S(6), 0))
        hk_msg = tk.StringVar(value="Click the shortcut button, then press the keys.")
        ttk.Label(sc, textvariable=hk_msg, style="Secondary.TLabel",
                  wraplength=S(360), justify="left").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(S(6), 0))

        MOD_KEYS = {"Control_L": "ctrl", "Control_R": "ctrl", "Alt_L": "alt",
                    "Alt_R": "alt", "Shift_L": "shift", "Shift_R": "shift",
                    "Win_L": "win", "Win_R": "win", "Super_L": "win",
                    "Super_R": "win", "Meta_L": "alt", "Meta_R": "alt"}
        SOLO_OK = {f"F{i}" for i in range(1, 25)} | {"Pause", "Scroll_Lock",
                                                     "Print", "Insert"}

        def start_recording():
            recording["on"] = True
            recording["held"] = set()
            hk_text.set("Press keys…")
            hk_msg.set("Hold Ctrl / Alt / Win and press a key. Esc = cancel.")
            win.focus_force()
        rec_btn.config(command=start_recording)

        def key_down(e):
            if not recording["on"]:
                return
            if e.keysym in MOD_KEYS:
                recording["held"].add(MOD_KEYS[e.keysym])
                return "break"
            if e.keysym == "Escape":
                recording["on"] = False
                refresh_hk_text()
                hk_msg.set("Unchanged.")
                return "break"
            mods = recording["held"]
            if not (mods & {"ctrl", "alt", "win"}) and e.keysym not in SOLO_OK:
                hk_msg.set("Add Ctrl, Alt or Win, so normal typing "
                           "doesn't trigger it.")
                return "break"
            key = e.keysym.upper() if len(e.keysym) == 1 else e.keysym
            key = {"Print": "PrintScreen", "Next": "PageDown",
                   "Prior": "PageUp"}.get(key, key)
            hk.update(mods=sorted(mods), vk=int(e.keycode), key=key)
            recording["on"] = False
            refresh_hk_text()
            hk_msg.set("Got it. Click Save to use it.")
            return "break"

        def key_up(e):
            if e.keysym in MOD_KEYS:
                recording["held"].discard(MOD_KEYS[e.keysym])
        win.bind("<KeyPress>", key_down, add="+")
        win.bind("<KeyRelease>", key_up, add="+")

        def save():
            try:
                s = max(1, min(30, int(step.get())))
            except (tk.TclError, ValueError):
                s = DEFAULTS["scroll_step"]
            hk["enabled"] = bool(hk_on.get())
            hk["double"] = bool(hk_double.get())
            self.settings.update(folder=folder.get().strip() or DEFAULT_DIR,
                                 copy_to_clipboard=bool(copy.get()),
                                 open_editor=bool(editor.get()),
                                 scroll_step=s, hotkey=dict(hk))
            save_settings(self.settings)
            msg, err_shown = "Settings saved", False
            err = self.apply_hotkey()
            if err:
                msg += f". Shortcut not active: {err}"
                err_shown = True
            if IS_WIN and auto.get() != autostart_enabled():
                try:
                    set_autostart(auto.get())
                except OSError as e:
                    msg = f"Settings saved, but couldn't change startup: {e}"
                    err_shown = True
            self.set_status(msg, error=err_shown)
            self.refresh_card()
            closing["saved"] = True
            win.destroy()

        closing = {"saved": False}

        def on_destroy(e):
            # Cancelled or closed: switch the old shortcut back on.
            if e.widget is win and not closing["saved"]:
                self.apply_hotkey()
        win.bind("<Destroy>", on_destroy, add="+")

        ui.hline(f).grid(row=6, column=0, columnspan=2, sticky="we",
                         pady=(S(16), S(14)))
        btns = ttk.Frame(f)
        btns.grid(row=7, column=0, columnspan=2, sticky="e")
        ui.Button(btns, "Cancel", win.destroy, style="outline",
                  padx=S(16)).pack(side="right")
        ui.Button(btns, "Save", save, style="accent", padx=S(20)).pack(
            side="right", padx=(0, S(8)))
        win.bind("<Return>", lambda e: None if recording["on"] else save())
        win.bind("<Escape>",
                 lambda e: None if recording["on"] else win.destroy())
        win.update_idletasks()
        if self.root.state() == "normal":
            x = self.root.winfo_rootx() + S(30)
            y = self.root.winfo_rooty() + S(10)
        else:
            x = (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2
            y = (win.winfo_screenheight() - win.winfo_reqheight()) // 3
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.deiconify()
        win.lift()
        win.focus_force()

    @staticmethod
    def reveal(path):
        if not path:
            return
        if not os.path.isfile(path):
            os.makedirs(path, exist_ok=True)
        if IS_WIN:
            os.startfile(path)
        elif IS_MAC:
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

    # ------------------------------------------------------- helpers
    def _overlay(self, mon, alpha, bg="black", cursor="crosshair"):
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.geometry(f"{mon['width']}x{mon['height']}+{mon['left']}+{mon['top']}")
        w.configure(bg=bg, cursor=cursor)
        w.attributes("-topmost", True)
        w.attributes("-alpha", alpha)
        w.bind("<Escape>", lambda e: self.cancel())
        w.bind("<Button-3>", lambda e: self.cancel())
        if IS_MAC:
            w.bind("<Button-2>", lambda e: self.cancel())
        self.overlays.append(w)
        self._exclude_from_capture(w)
        return w

    def _exclude_from_capture(self, w):
        """Keep our own overlay windows out of the screenshots (Windows 10
        2004+). The overlay still catches clicks and keeps the page from
        showing hover effects (link previews, highlighted rows)."""
        ok = False
        if IS_WIN:
            try:
                w.update_idletasks()
                u32 = ctypes.windll.user32
                hwnd = u32.GetAncestor(w.winfo_id(), 2)    # GA_ROOT
                ok = bool(u32.SetWindowDisplayAffinity(hwnd, 0x11))
            except Exception:
                ok = False
        if not ok:
            self.capture_exclusion = False     # older Windows / other OS
        return ok

    def _clear_overlays(self):
        for w in self.overlays:
            try:
                w.destroy()
            except tk.TclError:
                pass
        self.overlays = []
        self.root.update()

    def _show(self):
        for w in self.overlays:
            w.deiconify()
            w.attributes("-topmost", True)
        if self.overlays:
            self.overlays[0].focus_force()
        self.root.update()

    def grab(self):
        shot = self.sct.grab(self.monitor)
        arr = np.frombuffer(shot.bgra, np.uint8).reshape(
            shot.height, shot.width, 4)
        return arr[:, :, 2::-1].copy()          # BGRA -> RGB

    def grab_settled(self, prev=None, timeout=3.0, quiet_samples=3):
        """Capture once the screen has stopped moving (smooth scrolling eases
        out slowly, so it must stay still for several samples in a row)."""
        hud = getattr(self, "hud", None)
        hide = not self.capture_exclusion and hud is not None
        if hide:
            try:
                hud.withdraw()
                self.root.update()
            except tk.TclError:
                hide = False
        try:
            return self._grab_settled(prev, timeout, quiet_samples)
        finally:
            if hide:
                try:
                    hud.deiconify()
                    hud.attributes("-topmost", True)
                    self.root.update()
                except tk.TclError:
                    pass

    def _grab_settled(self, prev, timeout, quiet_samples):
        start = time.time()
        time.sleep(0.2)
        last = self.grab()
        still = 0
        while time.time() - start < timeout:
            time.sleep(0.08)
            cur = self.grab()
            if similar(last, cur):
                still += 1
                # If nothing has moved yet, give the scroll a moment to start.
                if still >= quiet_samples and (
                        prev is None or not similar(prev, cur)
                        or time.time() - start > 1.0):
                    return cur
            else:
                still = 0
            last = cur
        return last

    def _activate_target(self, point):
        """Bring the window under the scroll point to the front, so the
        mouse wheel reaches it even if Windows' 'scroll inactive windows'
        setting is off."""
        if not IS_WIN:
            return
        try:
            from ctypes import wintypes
            u32 = ctypes.windll.user32
            u32.WindowFromPoint.argtypes = [wintypes.POINT]
            u32.WindowFromPoint.restype = wintypes.HWND
            u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            u32.GetAncestor.restype = wintypes.HWND
            u32.SetForegroundWindow.argtypes = [wintypes.HWND]
            hwnd = u32.WindowFromPoint(wintypes.POINT(*map(int, point)))
            top = u32.GetAncestor(hwnd, 2) if hwnd else None   # GA_ROOT
            if top:
                u32.SetForegroundWindow(top)
                time.sleep(0.05)
        except Exception:
            pass

    def scroll(self, notches, point=None):
        # Nudge the pointer so the system re-checks which window is under
        # it (our overlay was just closed), then park it on the scroll point.
        point = point or self.scroll_point or self.point
        x, y = point
        self.mouse.position = (x + 1, y + 1)
        time.sleep(0.03)
        self.mouse.position = point
        self._activate_target(point)
        time.sleep(0.03)
        # One notch at a time, like a real wheel: some apps ignore a single
        # large multi-notch event.
        direction = -1 if notches > 0 else 1    # negative = down
        for _ in range(abs(notches)):
            self.mouse.scroll(0, direction)
            time.sleep(0.02)

    def flash(self):
        w = self._overlay(self.monitor, 0.75, bg="white", cursor="watch")
        self.root.update()
        for a in (0.6, 0.45, 0.3, 0.15, 0.05):
            time.sleep(0.04)
            w.attributes("-alpha", a)
            self.root.update()
        self.overlays.remove(w)
        w.destroy()
        self.root.update()

    # ------------------------------------------------------------- flow
    def start(self):
        if self.overlays or self.frames or self.busy:
            return                       # a capture is already running
        self.frames = []
        # Keep the editor out of the screenshot (and off the page).
        self.viewer_was_visible = self.viewer.hide_for_capture()
        self.root.withdraw()
        self.root.update()
        time.sleep(0.2)
        for mon in self.sct.monitors[1:]:
            w = self._overlay(mon, 0.25, bg="#1e6fd9", cursor="crosshair")
            tk.Label(w, text="Click the page you want to capture\nEsc to cancel",
                     bg="#1e6fd9", fg="white",
                     font=(FONT, 22, "bold")).place(relx=.5, rely=.5,
                                                           anchor="center")
            w.bind("<Button-1>",
                   lambda e, m=mon: self.on_pick(m, e.x_root, e.y_root))
            for child in w.winfo_children():
                child.bind("<Button-1>",
                           lambda e, m=mon: self.on_pick(m, e.x_root, e.y_root))
        self._show()

    def on_pick(self, mon, x, y):
        self.monitor = dict(mon)
        self.point = (x, y)
        self.scroll_point = None
        self.searched = False
        self.finish_requested = False
        self.note = ""
        self._clear_overlays()
        self.mouse.position = self.point
        # The click-catcher goes up first: with it on top the page shows no
        # hover effects, and it is left out of the screenshot itself.
        self.enter_scroll_mode(busy=True)
        self.frames = [self.grab_settled()]
        self.flash()
        self._set_busy(False)

    def enter_scroll_mode(self, busy=False):
        self.busy = busy
        catcher = self._overlay(self.monitor, CATCHER_ALPHA, bg="black",
                                cursor="watch" if busy else "sb_down_arrow")
        self.catcher = catcher
        catcher.bind("<Button-1>", self.on_click)
        catcher.bind("<Double-Button-1>", self.on_double)

        hud = tk.Toplevel(self.root)
        hud.overrideredirect(True)
        hud.attributes("-topmost", True)
        hud.attributes("-alpha", 0.88)
        hud.configure(bg="#222", cursor="sb_down_arrow")
        self.hud_text = tk.StringVar()
        lbl = tk.Label(hud, textvariable=self.hud_text, bg="#222", fg="white",
                       font=(FONT, 12), padx=14, pady=7)
        lbl.pack()
        for widget in (hud, lbl):
            widget.bind("<Button-1>", self.on_click)
            widget.bind("<Double-Button-1>", self.on_double)
            widget.bind("<Button-3>", lambda e: self.cancel())
        self._update_hud()
        hud.update_idletasks()
        m = self.monitor
        hud.geometry(f"+{m['left'] + (m['width'] - hud.winfo_reqwidth()) // 2}"
                     f"+{m['top'] + 30}")
        self.overlays.append(hud)
        self.hud = hud
        self._exclude_from_capture(hud)
        self._show()

    def _update_hud(self):
        if self.busy:
            text = f"{len(self.frames)} captured  ·  capturing…"
        else:
            text = (f"{len(self.frames)} captured  ·  click = scroll ↓  ·  "
                    f"double-click = save  ·  Esc = cancel")
        if getattr(self, "note", ""):
            text += f"\n{self.note}"
        self.hud_text.set(text)

    def _set_busy(self, busy):
        self.busy = busy
        try:
            self.catcher.configure(cursor="watch" if busy else "sb_down_arrow")
        except (tk.TclError, AttributeError):
            pass
        self._update_hud()
        self.root.update()
        if not busy and self.finish_requested:
            self.finish()

    def on_click(self, event):
        if self.busy:
            return
        if self.pending_click:
            self.root.after_cancel(self.pending_click)
        self.pending_click = self.root.after(DOUBLE_CLICK_MS, self.do_scroll)

    def on_double(self, event):
        if self.pending_click:
            self.root.after_cancel(self.pending_click)
            self.pending_click = None
        if self.busy:
            self.finish_requested = True     # save as soon as this shot is in
            self.note = "Saving after this capture…"
            self._update_hud()
        else:
            self.finish()

    def do_scroll(self):
        self.pending_click = None
        if not self.frames:
            return
        # Close (not just hide) the overlays: a hidden window can still
        # swallow the mouse wheel, so the page wouldn't scroll.
        self._clear_overlays()
        self.busy = True
        time.sleep(0.4)          # let the overlay fully disappear first
        self.root.update()
        prev = self.frames[-1]
        notches = max(1, int(self.settings["scroll_step"]))
        self.scroll(notches)
        time.sleep(0.15)         # let the wheel reach the page...
        self.enter_scroll_mode(busy=True)   # ...then cover it again (no hover)
        cur = self.grab_settled(prev=prev)
        if similar(prev, cur) and not self.searched:
            # Nothing moved: the click landed on a part that doesn't scroll (a
            # side panel's header or footer), or on a list inside the page that
            # has reached its end. Look for another spot to scroll, once per
            # stretch of stuck clicks (the search takes a few seconds).
            found = self._find_scrollable_spot(prev, notches)
            self.searched = found is None
            if found is not None:
                cur = found
        if similar(prev, cur):
            self.note = ("The page didn't move - you may be at the end, or "
                         "this spot can't be scrolled with the mouse wheel. "
                         "Click to try again or double-click to save.")
        else:
            self.note = ""
            self.searched = False
            self.frames.append(cur)
        self._set_busy(False)

    def _find_scrollable_spot(self, prev, notches):
        """The click spot didn't scroll: try the wheel at other heights in the
        same column. Remembers the spot that works and returns the settled
        screenshot taken there, or None if nothing moved anywhere."""
        self.note = "Nothing moved here - trying other spots…"
        self._update_hud()
        for spot in alternative_spots(self.monitor, self.point,
                                      avoid=self._scrolled_rows()):
            self._clear_overlays()
            self.busy = True
            time.sleep(0.2)
            self.scroll(notches, spot)
            time.sleep(0.5)
            if not similar(prev, self.grab()):
                self.scroll_point = spot
                self.note = ""
                self.enter_scroll_mode(busy=True)
                return self.grab_settled(prev=prev)
        self.enter_scroll_mode(busy=True)
        return None

    def _scrolled_rows(self):
        """Screen rows (top, bottom) that moved in the last capture, or None
        before there is a second one. When that part is stuck at its end,
        the wheel has to be tried elsewhere."""
        if len(self.frames) < 2:
            return None
        b = change_bounds(self.frames[-2], self.frames[-1])
        if not b:
            return None
        m = self.monitor
        scale = m["height"] / self.frames[-1].shape[0]
        return (m["top"] + int(b[0] * scale), m["top"] + int(b[1] * scale))

    def finish(self, reason=None):
        self.finish_requested = False
        self.busy = False
        self._clear_overlays()
        try:
            hint = None
            if self.point and self.frames:
                m = self.monitor
                sx = self.frames[0].shape[1] / m["width"]
                sy = self.frames[0].shape[0] / m["height"]
                hint = (int((self.point[0] - m["left"]) * sx),
                        int((self.point[1] - m["top"]) * sy))
            self._parts = len(self.frames)
            img = Image.fromarray(stitch(self.frames, hint))
            folder = self.settings["folder"]
            os.makedirs(folder, exist_ok=True)
            name = datetime.now().strftime("ScrollShot_%Y-%m-%d_%H-%M-%S.png")
            path = os.path.join(folder, name)
            img.save(path)
        except Exception as e:
            # Nothing to open in the editor: show the error in the main window.
            self.frames = []
            self.show_window()
            self.set_status(f"Couldn't save: {e}", error=True)
            self.viewer.restore(self.viewer_was_visible)
            return
        self.frames = []
        self.last_file = path
        self.last_copied = False
        parts = self._parts
        msg = (f"Saved {name}  ({img.width}×{img.height}, "
               f"{parts} part{'s' if parts > 1 else ''})")
        if self.settings["open_editor"]:
            # First paint right away; the clipboard copy follows.
            self.viewer.open_capture(path, img, self.monitor)
            self.root.update()
        else:
            self.viewer.restore(self.viewer_was_visible)
        error = False
        if self.settings["copy_to_clipboard"]:
            try:
                copy_image(path, img)
                self.last_copied = True
                msg += " · copied to clipboard"
            except Exception as e:
                msg += f" · couldn't copy to clipboard ({e})"
                error = True
        self.set_status(f"{reason}. {msg}" if reason else msg, error=error)
        self.refresh_card(path, img, "copied" if self.last_copied else "just now")
        if not self.has_tray:
            self.show_window()        # no tray icon: the window is the way back
            if self.settings["open_editor"]:
                self.viewer._present()

    def cancel(self):
        if self.pending_click:
            self.root.after_cancel(self.pending_click)
            self.pending_click = None
        self._clear_overlays()
        self.frames = []
        self.busy = False
        self.finish_requested = False
        self.set_status("Cancelled")
        if not self.has_tray:
            self.root.deiconify()
        self.viewer.restore(self.viewer_was_visible)

    # ------------------------------------------------------------- tray
    def _start_tray(self):
        """System-tray icon. Menu clicks arrive on pystray's thread, so they
        are queued and handled on the Tk thread."""
        try:
            import pystray
        except Exception:            # missing, or no tray backend (Linux)
            return False
        icon_path = os.path.join(_base_dir(), "icon.png")
        image = (Image.open(icon_path) if os.path.exists(icon_path)
                 else Image.new("RGB", (64, 64), "#1e6fd9"))
        q = self.tray_queue
        item = pystray.MenuItem
        menu = pystray.Menu(
            item("New screenshot", lambda: q.put(self.start), default=True),
            item("Open viewer", lambda: q.put(self.open_viewer)),
            item("Show window", lambda: q.put(self.show_window)),
            item("Settings…", lambda: q.put(self.open_settings)),
            item("Open folder",
                 lambda: q.put(lambda: self.reveal(self.settings["folder"]))),
            pystray.Menu.SEPARATOR,
            item("Quit", lambda: q.put(self.quit)),
        )
        self.tray = pystray.Icon(APP_NAME, image, APP_NAME, menu)
        threading.Thread(target=self.tray.run, daemon=True).start()
        return True

    def _poll_tray(self):
        try:
            while True:
                self.tray_queue.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(150, self._poll_tray)

    # ---------------------------------------------------------- shortcut
    def apply_hotkey(self):
        """(Re)register the global shortcut from settings. Returns an error
        message, or None."""
        hk = self.settings["hotkey"]
        self.hotkey.stop()
        if not hk.get("enabled"):
            self._show_hint("")
            return None
        err = self.hotkey.start(hk["mods"], hk["vk"])
        self._show_hint(f"or press {describe(hk)} from any app" if not err
                        else f"Shortcut {describe(hk)} couldn't be set up: "
                             f"another app may use it")
        return err

    def _hotkey_from_thread(self):
        self.tray_queue.put(self._hotkey_pressed)

    def _hotkey_pressed(self):
        if self.overlays or self.frames or self.busy:
            return                       # a capture is already running
        if self.settings["hotkey"].get("double"):
            now = time.time()
            if now - self._last_hotkey > DOUBLE_PRESS_S:
                self._last_hotkey = now  # first press: wait for the second
                return
            self._last_hotkey = 0.0
        self.start()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        if self.card_info is None or not os.path.exists(self.card_info[0]) \
                or self.card_info[0] != (list_pngs(self.settings["folder"])
                                         or [None])[0]:
            self.refresh_card()

    def on_close(self):
        if self.tray:
            self.root.withdraw()            # keep running in the tray
        else:
            self.quit()

    def quit(self):
        # Never lose marks: an unsaved, uncopied markup is saved as a copy.
        try:
            self.viewer._commit_text() if self.viewer.win else None
            if self.viewer.dirty():
                self.viewer._save_marked(quiet=True)
        except Exception:
            pass
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def _listen_for_second_launch(self, server):
        def loop():
            while True:
                try:
                    conn, _ = server.accept()
                    conn.close()
                    self.tray_queue.put(self.show_window)
                except OSError:
                    return
        threading.Thread(target=loop, daemon=True).start()

    def run(self, start_hidden=False, server=None):
        self.tray_queue = queue.Queue()
        if server:
            self._listen_for_second_launch(server)
        self.tray = None
        has_tray = self.has_tray = self._start_tray()
        err = self.apply_hotkey()
        if err:
            self.set_status(f"Shortcut not active: {err}", error=True)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        if start_hidden and has_tray:
            self.root.withdraw()
        self.refresh_card()
        # Build the editor ahead of time so the first capture opens at once.
        self.root.after(400, self.viewer.build)
        self._poll_tray()
        self.root.mainloop()


if __name__ == "__main__":
    import socket
    SINGLE_INSTANCE_PORT = 47823
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        server.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
        server.listen(1)
    except OSError:
        # Already running: ask that copy to show its window, then exit.
        try:
            socket.create_connection(("127.0.0.1", SINGLE_INSTANCE_PORT),
                                     timeout=1).close()
        except OSError:
            pass
        sys.exit(0)
    ScrollShot().run(start_hidden="--tray" in sys.argv, server=server)
