"""companion/inbox.py and the Screenshots folder: screenshots without a PugLogs code are read once,
not again at every start (576 of them took two minutes each time); a leftover screenshot the addon
took itself is deleted, anyone else's is left alone; and a code with 30 players in it is read.
Run with the app's Python: companion/.venv/bin/python tests/test_leftovers.py"""
import os
import sys
import tempfile
import time

import cv2
import numpy as np
from PIL import Image

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import addonerrors  # noqa: E402
import inbox  # noqa: E402

folder = tempfile.mkdtemp()
shots = os.path.join(folder, "Screenshots")
os.mkdir(shots)
inbox.CHECKED_FILE = os.path.join(folder, "checked-screenshots.json")
OLD = time.time() - 3600


def name_at(when):
    return time.strftime("WoWScrnShot_%m%d%y_%H%M%S", time.localtime(when)) + ".jpg"


def frame(seed):
    return np.random.default_rng(seed).integers(40, 220, size=(1080, 1920, 3), dtype=np.uint8)


def save(when, pixels=None, broken=False):
    """A screenshot WoW took at this time. Returns its path."""
    path = os.path.join(shots, name_at(when))
    Image.fromarray(frame(int(when)) if pixels is None else pixels).save(path, quality=100, subsampling=0)
    if broken:  # half a file, as on 26 Nov
        with open(path, "rb") as f:
            half = f.read()[:20000]
        with open(path, "wb") as f:
            f.write(half)
    os.utime(path, (when, when))
    return path


def with_code(text):
    """A game frame with the code drawn like Transport.lua does: black on white, 2 pixels a square,
    a 4-square border, 100 pixels below the top."""
    params = cv2.QRCodeEncoder.Params()
    params.correction_level = cv2.QRCodeEncoder_CORRECT_LEVEL_M
    image = cv2.QRCodeEncoder.create(params).encode(text) < 128
    rows, cols = np.nonzero(image)
    squares = image[rows.min():rows.max() + 1, cols.min():cols.max() + 1]
    n = squares.shape[0]
    code = np.full(((n + 8) * 2, (n + 8) * 2), 255, np.uint8)
    code[8:8 + 2 * n, 8:8 + 2 * n][np.kron(squares, np.ones((2, 2), np.uint8)).astype(bool)] = 0
    pixels = frame(7)
    pixels[100:100 + code.shape[0], 0:code.shape[1]] = code[:, :, None]
    return pixels, n


decoded = []
real_decode = inbox.decode_file


def counting_decode(path):
    decoded.append(os.path.basename(path))
    return real_decode(path)


inbox.decode_file = counting_decode
messages = []


def start(own=()):
    """A start of the app: what Inbox does with the screenshots already in the folder."""
    del decoded[:]
    del messages[:]
    box = inbox.Inbox(shots, lambda page: None, messages.append)
    box.set_own(own)
    box._clear([os.path.join(shots, n) for n in sorted(os.listdir(shots))])
    return box


# 1. Three old screenshots without a code: two of yours (one only half written) and one the
#    addon took, whose code can't be read. Nothing is known about the addon's yet.
yours, broken, addons = save(OLD), save(OLD + 10, broken=True), save(OLD + 20)
box = start()
assert len(decoded) == 3, f"each is read at the first start: {decoded}"
assert all(os.path.exists(p) for p in (yours, broken, addons)), "and none is deleted"
assert messages == ["1 old screenshot(s) could not be read - left alone"], messages

# 2. The next start reads none of them again.
box = start()
assert decoded == [], f"read again at the next start: {decoded}"
assert messages == [], messages

# 3. WoW saves the addon's screenshot times (/reload or logout): its leftover one is deleted,
#    yours stay. Times of screenshots that are gone change nothing.
box.set_own([int(OLD + 20), int(OLD + 500)])
assert not os.path.exists(addons), "the addon's own leftover screenshot is deleted"
assert os.path.exists(yours) and os.path.exists(broken), "your screenshots are left alone"
assert messages == ["Deleted 1 leftover PugLogs screenshot(s) with no readable code"], messages

#    The same when the times are known before the files are first read (a later start).
addons = save(OLD + 30)
half = save(OLD + 40, broken=True)
box = start(own=[int(OLD + 30), int(OLD + 40)])
assert not os.path.exists(addons) and not os.path.exists(half), "deleted at the start too"
assert os.path.exists(yours) and os.path.exists(broken)
assert sorted(decoded) == sorted(os.path.basename(p) for p in (addons, half)), f"only the new files are read: {decoded}"

#    A screenshot of yours that changed (same name, new content) is read again.
save(OLD, pixels=frame(99))
box = start()
assert decoded == [os.path.basename(yours)], decoded

# 4. The addon's saved file: PugLogsDB.shots reaches the app (addonerrors.check).
wow = os.path.join(folder, "wow")
saved_dir = os.path.join(wow, "WTF", "Account", "ACCOUNT", "SavedVariables")
os.makedirs(saved_dir)
with open(os.path.join(saved_dir, "PugLogs.lua"), "w", encoding="utf-8") as f:
    f.write('PugLogsDB = {\n["live"] = true,\n["shots"] = {\n1796517761, -- [1]\n1796517762, -- [2]\n},\n["errors"] = {\n},\n}\n')
got = []
addonerrors.check(wow, set(), {}, on_shots=got.append)
assert got == [[1796517761, 1796517762]], got
assert inbox.own_names([1796517761]) == {time.strftime("WoWScrnShot_%m%d%y_%H%M%S", time.localtime(1796517761))}

# 5. A code with 30 players in it (the addon now puts about that many in one code) is read.
text = "\t".join(["PL2", "2000000000-7", "1", "1", "eu", "12859", "21", "The Blinding Vale", "R", "0"]) + "\n" + "\n".join(
    "\t".join(map(str, (i, f"Applicant{i}", "twisting-nether", 8, "D", 700, 3000, 2, ""))) for i in range(1, 31))
pixels, squares = with_code(text)
path = save(time.time() - 600, pixels=pixels)
page = real_decode(path)
assert page and [m.name for m in page.members] == [f"Applicant{i}" for i in range(1, 31)], \
    f"a {len(text.encode())}-byte code ({squares} squares) wasn't read"
print("ok")
