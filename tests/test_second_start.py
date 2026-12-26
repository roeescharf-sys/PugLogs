"""A second start of PugLogs, such as a click on the Dock icon while PugLogs already runs from
Terminal: the running PugLogs shows its window, and the second start ends without a message.
Another program on the port, or a PugLogs without a window, still gets the message. And the
window's closing event writes the lookups (on a Mac, Quit skips atexit).
Run with the app's Python: companion/.venv/bin/python tests/test_second_start.py"""
import os
import socket
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))
sys.argv = [sys.argv[0], "--no-window"]

import app  # noqa: E402
import window  # noqa: E402


def serve(handler):
    """A server on a free port, standing in for whatever holds PugLogs' port."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app.PORT = server.server_address[1]
    return server


def second_start():
    """app.main() with its port taken: None if it ended without a message, else the message."""
    try:
        app.main()
    except SystemExit as e:
        return str(e.code)
    return None


# A PugLogs with a window: the window comes forward, and the second start ends quietly.
real_bring_to_front = window.bring_to_front
shown = []
window.bring_to_front = lambda: shown.append(True) or True
serve(app.Handler)
assert second_start() is None, "the second start showed a message"
assert shown == [True], "the running PugLogs didn't show its window"

# A PugLogs without a window (--no-window) has nothing to show: the message.
window.bring_to_front = real_bring_to_front
serve(app.Handler)
message = second_start()
assert message and "already running" in message, message


# An older PugLogs (no /api/show) or another web server on the port: the message, as before.
class Other(BaseHTTPRequestHandler):
    def do_POST(self):
        self.send_error(404)

    def log_message(self, *args):
        pass


serve(Other)
message = second_start()
assert message and "already running" in message, message

# A program that hangs up without answering: the message.
listener = socket.socket()
listener.bind(("127.0.0.1", 0))
listener.listen()


def hang_up():
    while True:
        connection, _ = listener.accept()
        connection.close()


threading.Thread(target=hang_up, daemon=True).start()
app.PORT = listener.getsockname()[1]
message = second_start()
assert message and "already running" in message, message


# The window's closing event, which also comes before Quit on a Mac, runs on_close.
class Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def set(self):
        for handler in self.handlers:
            handler()


class FakeWebview:
    def create_window(self, *args, **kwargs):
        self.window = types.SimpleNamespace(events=types.SimpleNamespace(shown=Event(), closing=Event()))
        return self.window

    def start(self, **kwargs):
        self.window.events.shown.set()
        self.window.events.closing.set()  # the user quits


closed = []
window.webview = FakeWebview()
assert window.show("http://127.0.0.1:1", on_close=lambda: closed.append(True)) is True
assert closed == [True], "on_close didn't run when PugLogs quit"
print("ok")
