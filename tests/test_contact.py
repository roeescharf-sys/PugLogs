"""The player's Discord name: typed once, remembered, and sent with every error report (one click,
automatic, and the longer form), so the developer can answer. Empty: reports stay anonymous.
"Message on Discord" opens the developer's Discord, and is only there once an address is set.
Run with the app's Python: companion/.venv/bin/python tests/test_contact.py"""
import json
import os
import sys
import tempfile
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))
sys.argv = [sys.argv[0], "--no-window"]

import app  # noqa: E402
import report  # noqa: E402
import window  # noqa: E402

folder = tempfile.mkdtemp()
window.SETTINGS_FILE = os.path.join(folder, "settings.json")
report.CONFIG_DIR, report.REPORT_FILE = folder, os.path.join(folder, "error-report.txt")
report.clipboard.copy = lambda text: None
opened = []
app.webbrowser.open = lambda url: opened.append(url) or True
received = []


class Relay(BaseHTTPRequestHandler):
    def do_POST(self):
        received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok": true, "message": "sent"}')

    def log_message(self, *args):
        pass


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


report.RELAY_URL = serve(Relay) + "/report"
site = serve(app.Handler)


def call(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(site + path, data=data), timeout=10) as r:
        return json.load(r)


def fail_with(text):
    try:
        raise ValueError(text)
    except ValueError as e:
        report.record("testing", e)


# 1. Nothing typed: the report has no contact.
fail_with("one")
assert call("/api/report/last", {"contact": ""})["ok"]
assert received[-1]["contact"] == "", received[-1]

# 2. Typed in the error bar: sent with this report and remembered.
fail_with("two")
call("/api/report/last", {"contact": "  @roee \n"})
assert received[-1]["contact"] == "roee", received[-1]["contact"]
assert call("/api/state")["contact"] == "roee"
fail_with("three")
app.send_error_report(report.last_error(), automatic=True)
assert received[-1]["contact"] == "roee" and received[-1]["note"] == "Sent automatically"

# 3. Underscores survive Discord's formatting.
assert call("/api/contact", {"contact": "_ro_ee_"}) == {"contact": "_ro_ee_"}
fail_with("four")
call("/api/report/last", {})
assert received[-1]["contact"] == r"\_ro\_ee\_", received[-1]["contact"]

# 4. The longer form uses the same name, and emptying it forgets the name.
call("/api/report/send", {"note": "hello", "contact": "someone"})
assert received[-1]["contact"] == "someone" and call("/api/state")["contact"] == "someone"
call("/api/report/send", {"note": "hello", "contact": ""})
assert received[-1]["contact"] == "" and call("/api/state")["contact"] == ""

# 5. The message button: only with an address, and it opens that address.
report.DISCORD_URL = ""
assert call("/api/state")["canMessage"] is False
assert call("/api/message", {}) == {"ok": False} and opened == []
report.DISCORD_URL = "https://discord.gg/example"
assert call("/api/state")["canMessage"] is True
assert call("/api/message", {}) == {"ok": True} and opened == ["https://discord.gg/example"]
print("ok")
