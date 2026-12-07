# ScrollShot

Screenshot a whole scrolling page, not just what's visible.

## Install

Download **`ScrollShot-Setup.exe`** from the
[latest release](https://github.com/gotolisto/scrollshot/releases/latest) and run it.
You don't need Python, admin rights or anything else.
In the installer you can choose:
- **Start ScrollShot when Windows starts** (runs quietly in the system tray)
- **Desktop shortcut**

Windows may show *"Windows protected your PC"* because the installer isn't
code-signed. Click **More info → Run anyway**.

To uninstall: **Settings → Apps → ScrollShot → Uninstall**, or use
"Uninstall ScrollShot" in the Start menu.

## Using it

ScrollShot lives in the **system tray** (near the clock; it may be under the **^**).
Click the tray icon for a new screenshot, or right-click it for Open viewer, Show window,
Settings, Open folder and Quit. Closing the window keeps it running in the tray.

1. Press **Ctrl+Alt+C, C** (hold Ctrl+Alt and tap C twice) from any app, or click
   **New screenshot** or the tray icon. Every screen turns blue with a cross cursor.
2. Click on the part you want to capture: the page, or a panel like a sidebar.
   Scrolling happens at that spot.
3. The screen flashes when the first shot is taken and the cursor turns into a
   **down arrow**.
4. **Click** anywhere to scroll down and capture more, as many times as you like.
   **Double-click** to save. Nothing is saved until you double-click.
   **Esc** or **right-click** cancels.

The saved image is always as wide as your whole screen, wherever you click; only its
height depends on how far you scrolled. ScrollShot works out which rows of the screen
actually scrolled and joins them into one continuous image: no browser toolbar, no
taskbar, no repeated sticky headers, account rows or floating buttons. Anything that
doesn't scroll, such as a fixed sidebar next to the page, appears once at the top
instead of being repeated down the image.

Every screenshot is saved as a PNG **and copied to the clipboard**, ready to paste.

### Marking it up

After each capture the screenshot opens in ScrollShot's editor, ready to draw on, with
the tool you used last already selected:

- **Pen**: freehand. Hold **Shift** for a straight line.
- **Highlighter**: see-through marker; text underneath stays readable.
- **Eraser**: click or drag over a mark to remove it (or **Clear all marks**). The
  screenshot itself is never changed.
- **Shapes**: arrow, line, rectangle or oval. **Shift** makes squares, circles and
  45° angles.
- **Text**: click, type a short note, **Enter** to place it (**Esc** to drop it).
- **Crop**: drag the part to keep, adjust the edges, then **Enter** or **Apply**.

Pick the colour and thickness in the strip under the toolbar; each tool remembers its own.
**Ctrl+Z** / **Ctrl+Y** undo and redo everything, including crops.

Then press **Copy** (**Ctrl+C**) and paste the marked image wherever you need it, for
example into a coding agent's chat. **Save** (**Ctrl+S**) writes a marked copy next to the
original, named `…_marked.png`; the original is never modified. If you close the editor
or move to another image with marks you haven't saved or copied, it asks first; if a new
capture arrives meanwhile, the marked copy is saved for you.

The editor is also the viewer: **◀ ▶** (or the **Left** / **Right** keys) step through the
screenshots in the save folder, newest first. Mouse wheel scrolls, **Shift**+wheel scrolls
sideways, **Ctrl**+wheel zooms; **Ctrl+0** fits the width and **Ctrl+1** is 100%.

## Settings (⚙)

- **Save screenshots to**: your default folder (default `Pictures\ScrollShot`).
- **Copy to clipboard after saving**: on by default.
- **Open the editor after each capture**: on by default. When off, a capture is just
  saved (and copied).
- **Scroll per click**: mouse-wheel notches per click (default 5). If an image has
  a gap or a repeated block, lower it.
- **Start with Windows**: turn auto-start on or off.
- **Keyboard shortcut**: works from any app, even when ScrollShot is in the tray.
  Click the shortcut button and press the new keys (it must include Ctrl, Alt or Win,
  or be an F-key). Tick **Press the last key twice** for a double-tap like the default
  Ctrl+Alt+C, C. While ScrollShot runs, the shortcut belongs to it, so other apps won't
  also react to it. If Windows or another app already uses the combination, ScrollShot
  says so and you can pick another.
  (The **Fn** key can't be used: laptops handle it inside the keyboard and never send it
  to Windows.)

## Pages with a scrolling list inside

Some pages scroll twice: the page, and a long table or list inside it that has its own
scrollbar. Click on the list. ScrollShot scrolls it to its end, then, when the list stops
moving, tries the wheel at other heights in the same column (outside the list) so the page
itself scrolls on. The saved image is the whole page with the list opened out to its full
length. This works when the whole list is on screen with some page above and below it, and
each click scrolls the list by less than its height (lower **Scroll per click** if not).

## Known limits

- Videos and carousels that keep moving can confuse the alignment.
- Each click takes about a second to scroll and capture (the cursor shows a
  spinner). A double-click during that time saves right after the capture.
- On Windows 10 versions before 2004 the info bar is briefly hidden while each
  shot is taken.

## For developers

| File | What it is |
|---|---|
| `scrollshot.py` | The app: main window, tray, settings, capture flow |
| `viewer.py` | The viewer and markup editor window (`python viewer.py some.png` runs it alone) |
| `markup.py` | Marks, crop, undo/redo and rendering, with no Tk (tested headless) |
| `ui.py` | Shared colours, fonts, display scale, icons and custom buttons |
| `stitcher.py` | Finds what scrolled between shots and joins it into one image |
| `hotkey.py` | System-wide keyboard shortcut (Windows `RegisterHotKey`) |
| `clipboard.py` | Copies the saved image to the clipboard |
| `test_stitch.py` | Simulated-screen tests for the stitching |
| `test_markup.py` | Tests for marks, crop, undo/redo and export |
| `installer.nsi` | NSIS installer script |
| `build.sh` | Rebuilds the installer on Linux with Wine (optional) |

**Run from source (Windows):** `pip install -r requirements.txt`, then `python scrollshot.py`.

**Tests:** `pip install numpy pillow`, then `python test_stitch.py` and
`python test_markup.py`.

**Builds and releases:** GitHub Actions (`.github/workflows/build.yml`) runs the tests and
builds `ScrollShot-Setup.exe` on Windows for every push; the installer is attached to the
run as an artifact. To publish a release, bump `VERSION` in `installer.nsi` and push to
`main`: when that version has no release yet, the workflow creates release `vVERSION` with
the installer attached.
