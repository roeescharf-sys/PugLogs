"""companion/inbox.py keeps reading codes when the Screenshots folder fails for a moment. On an
external drive, os.listdir raised "InterruptedError: [Errno 4] Interrupted system call" (0.9.18):
the thread ended, and no code was read until PugLogs was restarted.
Run with the app's Python: companion/.venv/bin/python tests/test_folder_errors.py"""
import errno
import os
import sys
import tempfile
import threading
import time

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import inbox  # noqa: E402

folder = tempfile.mkdtemp()
shots = os.path.join(folder, "Screenshots")
os.mkdir(shots)
inbox.CHECKED_FILE = os.path.join(folder, "checked-screenshots.json")
inbox.CHECK_EVERY = 0.01
inbox._keep_awake = lambda: None
inbox.decode_file = os.path.basename  # every screenshot holds a code: its own file name

crashes = []
threading.excepthook = lambda args: crashes.append(repr(args.exc_value))

failing = {"listdir": 0, "getmtime": 0, "getsize": 0}  # how many of the next calls fail


def flaky(name, real):
    def call(path):
        if str(path).startswith(shots) and failing[name] > 0:
            failing[name] -= 1
            raise InterruptedError(errno.EINTR, "Interrupted system call", path)
        return real(path)
    return call


os.listdir = flaky("listdir", os.listdir)
os.path.getmtime = flaky("getmtime", os.path.getmtime)
os.path.getsize = flaky("getsize", os.path.getsize)


def save(name, age=0):
    path = os.path.join(shots, name)
    with open(path, "wb") as f:
        f.write(b"x")
    os.utime(path, (time.time() - age,) * 2)


def wait_for(what, condition):
    end = time.time() + 5
    while not condition():
        assert not crashes, f"{what}: the thread ended with {crashes}"
        assert time.time() < end, f"{what}: did not happen. Codes read: {pages}, log: {messages}"
        time.sleep(0.01)


pages, messages = [], []

# 1. The very first look fails. The old code is still known to be old: cleared away, not used.
save("old.jpg", age=3600)
failing["listdir"] = 3
box = inbox.Inbox(shots, pages.append, messages.append)
box.start()
wait_for("old code cleared", lambda: not os.path.exists(os.path.join(shots, "old.jpg")))
assert pages == [], f"an old code was used: {pages}"

# 2. Each call the loop makes fails once: the next code is read all the same.
for name in failing:
    failing[name] = 1
    save(f"{name}.jpg")
    wait_for(f"code read after {name} failed", lambda: f"{name}.jpg" in pages)
    assert failing[name] == 0, f"{name} was never called"
assert messages == [], f"a short failure is not worth a message: {messages}"

# 3. A longer failure (drive unplugged, no permission) is mentioned once, and so is its end.
failing["listdir"] = inbox.REPORT_AFTER * 3
save("later.jpg")
wait_for("code read after a long failure", lambda: "later.jpg" in pages)
assert messages == [f"Can't read {shots} - still trying", "The Screenshots folder can be read again"], messages

# 4. A failed look does not make PugLogs forget which screenshots it has already read.
box = inbox.Inbox(shots, pages.append, messages.append)
box._checked = {"yours.jpg": [1, 1]}
failing["listdir"] = 1
box._clear([])
assert box._checked == {"yours.jpg": [1, 1]}, box._checked

assert crashes == [], crashes
print("ok")
