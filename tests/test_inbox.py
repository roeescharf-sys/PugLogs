"""companion/inbox.py reads the addon's codes where the addon draws them: 100 pixels below the top
edge (older addons: at the edge), black on white or the faint "subtle" style, also under a plain
bar of another addon along the top of the screen.
Run with the app's Python: companion/.venv/bin/python tests/test_inbox.py"""
import os
import sys
import tempfile

import cv2
import numpy as np
from PIL import Image

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import inbox  # noqa: E402

TEXT = "\t".join(["PL2", "2000000000-7", "1", "1", "eu", "12345", "16", "Test Dungeon", "R", "0"]) + "\n" + "\n".join(
    "\t".join(map(str, (i, name, "silvermoon", 8, "D", 700, 3000, 2, "")))
    for i, name in enumerate(["Alpha", "Bravo", "Charlie", "Delta", "Echo"], 1))

# The code's squares (1 = dark), from OpenCV's encoder (the addon uses its own; any valid code will do).
params = cv2.QRCodeEncoder.Params()
params.correction_level = cv2.QRCodeEncoder_CORRECT_LEVEL_M
image = cv2.QRCodeEncoder.create(params).encode(TEXT) < 128
rows, cols = np.nonzero(image)
SQUARES = image[rows.min():rows.max() + 1, cols.min():cols.max() + 1].astype(np.uint8)

STYLES = {"classic": (255, 0), "subtle": (round(0.05 * 255), round(0.11 * 255))}  # Transport.lua's shades


def screenshot(path, style, top, bar=None):
    """A 1920x1080 game frame with the code drawn like Transport.lua does (2 pixels per square, a
    4-square border) at row top, saved as a JPG like WoW's."""
    rng = np.random.default_rng(1)
    frame = rng.integers(40, 220, size=(1080, 1920, 3), dtype=np.uint8)
    if bar is not None:
        frame[0:top or 30] = bar
    background, dark = STYLES[style]
    n = SQUARES.shape[0]
    code = np.full(((n + 8) * 2, (n + 8) * 2), background, np.uint8)
    big = np.kron(SQUARES, np.ones((2, 2), np.uint8)).astype(bool)
    code[8:8 + 2 * n, 8:8 + 2 * n][big] = dark
    frame[top:top + code.shape[0], 0:code.shape[1]] = code[:, :, None]
    Image.fromarray(frame).save(path, quality=95)


failures = []
with tempfile.TemporaryDirectory() as folder:
    for style in STYLES:
        for top, bar in ((0, None), (100, None), (100, 20), (100, 40), (100, 0), (100, 200)):
            path = os.path.join(folder, "WoWScrnShot.jpg")
            screenshot(path, style, top, bar)
            page = inbox.decode_file(path)
            names = [m.name for m in page.members] if page else None
            if names != ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]:
                failures.append(f"{style} code at row {top}" + (f" under a plain bar ({bar})" if bar is not None else "")
                                + f": read {names}")

if failures:
    sys.exit("not read: " + "; ".join(failures))
print("ok")
