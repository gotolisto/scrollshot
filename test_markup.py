"""Headless checks for the markup model and renderer (markup.py).

Plain script like test_stitch.py: one line per check, exits 1 on failure.
"""
import numpy as np
from PIL import Image

from markup import Document, Mark, render, smooth_stroke, constrain, scaled_size

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{name:62s} -> {'OK' if ok else 'FAIL'}  {detail}")


def page(w=900, h=1400, seed=1):
    """A light page with dark 'text' lines."""
    r = np.random.default_rng(seed)
    a = np.full((h, w, 3), 246, np.uint8)
    for y in range(10, h - 20, 24):
        n = int(r.integers(80, w - 40))
        a[y:y + 10, 20:20 + n] = r.integers(0, 60, (10, n, 3))
    return Image.fromarray(a)


def arr(im):
    return np.asarray(im).astype(int)


def changed_bbox(a, b):
    diff = np.any(arr(a) != arr(b), axis=2)
    ys, xs = np.nonzero(diff)
    if len(xs) == 0:
        return None
    return xs.min(), ys.min(), xs.max(), ys.max()


base = page()
W, H = base.size
full = (0, 0, W, H)
orig = render(base, [], None, full, 1)
check("no marks: render equals the screenshot", np.array_equal(arr(orig), arr(base)))

# ---- each mark changes pixels only near where it was drawn
samples = [
    Mark("pen", [(100, 200), (180, 230), (260, 210), (300, 260)], "#e5352b", 5),
    Mark("highlighter", [(120, 400), (500, 400)], "#ffe600", 28),
    Mark("arrow", [(600, 600), (750, 520)], "#1e6fd9", 5),
    Mark("line", [(100, 800), (400, 860)], "#2fa84f", 3),
    Mark("rect", [(500, 900), (700, 1000)], "#8e44c9", 9),
    Mark("oval", [(150, 1050), (350, 1180)], "#f58220", 5),
    Mark("text", [(450, 1250)], "#e5352b", 28, text="Wrong colour here"),
]
for m in samples:
    out = render(base, [m], None, full, 1)
    bb = changed_bbox(base, out)
    x0, y0, x1, y1 = m.bbox()
    ok = bb is not None and bb[0] >= x0 - 1 and bb[1] >= y0 - 1 \
        and bb[2] <= x1 + 1 and bb[3] <= y1 + 1
    check(f"{m.kind}: changes pixels only near the mark", ok, f"changed={bb}")

# anti-aliasing: a diagonal pen line has in-between values on its edge
m = Mark("pen", [(100, 100), (400, 220)], "#1f1f1f", 5)
blank = Image.new("RGB", (500, 300), "white")
out = arr(render(blank, [m], None, (0, 0, 500, 300), 1))[:, :, 0]
mid = np.count_nonzero((out > 40) & (out < 215))
check("pen edges are anti-aliased (partial pixels present)", mid > 100, f"{mid} partial px")

# ---- highlighter keeps dark pixels dark and does not darken overlaps
dark = Image.new("RGB", (400, 200), (246, 246, 246))
da = np.asarray(dark).copy()
da[90:110, 50:350] = (20, 20, 20)                  # a dark text bar
dark = Image.fromarray(da)
hl_cross = Mark("highlighter", [(40, 100), (360, 100), (360, 60), (40, 100)],
                "#ffe600", 28)
out = arr(render(dark, [hl_cross], None, (0, 0, 400, 200), 1))
text_px = out[92:108, 60:340]
check("highlighter: dark text stays dark", text_px.max() <= 25,
      f"max under stroke {text_px.max()}")
single = arr(render(dark, [Mark("highlighter", [(40, 100), (360, 100)],
                                "#ffe600", 28)], None, (0, 0, 400, 200), 1))
# near x=50..100 the stroke's last leg runs back over its first: the colour
# there must be exactly that of a single pass
cross = out[87:90, 50:100]
once = single[87:90, 50:100]
check("highlighter: self-overlap is not darker", np.array_equal(cross, once),
      f"max diff {np.abs(cross - once).max()}")
check("highlighter: tints light background", out[88, 200, 2] < 200 and out[88, 200, 0] > 230,
      f"px={out[88, 200].tolist()}")

# ---- erasing and undo/redo restore exact output
doc = Document(base)
r0 = doc.render(full, 1)
doc.add(samples[0])
r1 = doc.render(full, 1)
doc.add(samples[4])
r2 = doc.render(full, 1)
doc.erase([samples[4]])
check("erase restores the previous output exactly", np.array_equal(arr(doc.render(full, 1)), arr(r1)))
doc.undo()
check("undo of erase restores the mark", np.array_equal(arr(doc.render(full, 1)), arr(r2)))
doc.undo(); doc.undo()
check("undo back to start equals the screenshot", np.array_equal(arr(doc.render(full, 1)), arr(r0)))
doc.redo(); doc.redo()
check("redo re-applies exactly", np.array_equal(arr(doc.render(full, 1)), arr(r2)))
sid = doc.state_id
doc.clear()
check("clear all removes every mark", np.array_equal(arr(doc.render(full, 1)), arr(r0)) and not doc.marks)
doc.undo()
check("undo of clear all restores marks and the same state id",
      np.array_equal(arr(doc.render(full, 1)), arr(r2)) and doc.state_id == sid)
doc.add(samples[1])
check("a new change drops the redo history", not doc.can_redo())
hit = doc.hit(300, 400)
check("hit test finds the highlighter under the pointer", hit is samples[1])
check("hit test misses empty space", doc.hit(850, 50) is None)

# ---- crop: size and mark placement
doc = Document(base)
mk = Mark("rect", [(300, 500), (400, 560)], "#e5352b", 3)
doc.add(mk)
doc.set_crop((200, 450, 700, 900))
check("crop: document size", doc.size == (500, 450), str(doc.size))
out = doc.export()
check("crop: export size", out.size == (500, 450), str(out.size))
uncropped = render(base, [mk], None, full, 1)
check("crop: marks land in the right place",
      np.array_equal(arr(out), arr(uncropped.crop((200, 450, 700, 900)))))
doc.undo()
check("undo of crop restores the full size", doc.size == (W, H) and doc.marks == (mk,))
doc.redo(); doc.reset_crop()
check("reset crop is a separate undoable step", doc.crop is None and doc.can_undo())
doc.undo()
check("undo of reset crop brings the crop back", doc.crop == (200, 450, 700, 900))

# ---- export equals the on-screen render at scale 1, region by region
doc = Document(base)
for m in samples:
    doc.add(m)
exported = doc.export()
ok = True
for box in [(0, 0, 640, 480), (130, 170, 520, 433), (480, 900, 900, 1400),
            (101, 401, 333, 777), (440, 1230, 700, 1270), (0, 380, 900, 420)]:
    tile = doc.render(box, 1)
    if not np.array_equal(arr(tile), arr(exported.crop(box))):
        ok = False
        print("   mismatch in", box, np.abs(arr(tile) - arr(exported.crop(box))).max())
check("export at scale 1 equals any on-screen region at scale 1", ok)
doc.set_crop((50, 120, 850, 1300))
exported = doc.export()
ok = all(np.array_equal(arr(doc.render(b, 1)), arr(exported.crop(b)))
         for b in [(0, 0, 400, 300), (213, 77, 800, 1180)])
check("same with a crop applied", ok)

# ---- scaled renders have the right size and stay close to the full render
for s in (0.1, 0.37, 0.5, 1.5, 4):
    sw, sh = scaled_size(doc.base, doc.crop, s)
    out = doc.render((0, 0, sw, sh), s)
    check(f"render at scale {s}: size {sw}x{sh}", out.size == (sw, sh))
s = 0.5
sw, sh = scaled_size(doc.base, doc.crop, s)
whole = doc.render((0, 0, sw, sh), s)
part = doc.render((100, 120, 300, 400), s)
d = np.abs(arr(part) - arr(whole.crop((100, 120, 300, 400)))).max()
check("a scaled region matches the same part of a scaled whole", d <= 2, f"max diff {d}")

# ---- helpers
sm = smooth_stroke([(0, 0), (0.5, 0), (10, 0), (20, 5), (30, 0)])
check("smoothing keeps endpoints", sm[0] == (0, 0) and sm[-1] == (30, 0))
c = constrain("rect", (0, 0), (40, 25))
check("shift makes a square", abs(abs(c[0]) - abs(c[1])) < 1e-6, str(c))
c = constrain("line", (0, 0), (100, 8))
check("shift snaps a line to 0 degrees", abs(c[1]) < 1e-6, str(c))
c = constrain("arrow", (0, 0), (100, 90))
check("shift snaps an arrow to 45 degrees", abs(c[0] - c[1]) < 1e-6, str(c))

print("ALL OK" if all(results) else "SOME FAILED")
raise SystemExit(0 if all(results) else 1)
