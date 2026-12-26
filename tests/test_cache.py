"""companion/lookup.py's saved lookups: written only when they changed, without lookups older than
"Keep lookups for", and never between lookups (with thousands of players saved, writing takes a
second or two, and the app used to do it after every lookup).
Run with the app's Python: companion/.venv/bin/python tests/test_cache.py"""
import json
import os
import sys
import tempfile
import threading
import time

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))
sys.argv = [sys.argv[0], "--no-window"]

import lookup  # noqa: E402
import payload  # noqa: E402

folder = tempfile.mkdtemp()
lookup.CACHE_FILE = os.path.join(folder, "cache.json")
lookup.set_keep_days(7)
now = time.time()
with open(lookup.CACHE_FILE, "w", encoding="utf-8") as f:
    json.dump({"version": lookup.CACHE_VERSION, "players": {
        "fresh-silvermoon-eu-1": {"at": now - 3600, "ranks": []},
        "old-silvermoon-eu-1": {"at": now - 8 * 86400, "ranks": []},  # older than the 7 days kept
    }}, f)


def saved():
    with open(lookup.CACHE_FILE, encoding="utf-8") as f:
        return set(json.load(f)["players"])


cache = lookup.Cache()
assert len(cache.players) == 2, "loaded"
assert not cache.save(), "nothing changed: not written"
cache.put("new-silvermoon-eu-1", {"at": now, "ranks": []})
assert not cache.save(idle=False), "lookups still waiting: written later"
assert cache.save(idle=True), "no lookups waiting: written"
assert saved() == {"fresh-silvermoon-eu-1", "new-silvermoon-eu-1"}, f"old lookups left out: {saved()}"
assert "old-silvermoon-eu-1" not in cache.players, "and dropped"
assert not cache.save(), "nothing new since"
cache.drop("nobody-silvermoon-eu-1")
assert not cache.changed, "dropping nothing changes nothing"
cache.drop("fresh-silvermoon-eu-1")
cache._saved_at -= lookup.SAVE_EVERY + 1
assert cache.save(idle=False), "while lookups keep coming: at least every SAVE_EVERY seconds"
assert saved() == {"new-silvermoon-eu-1"}, saved()

# The app's lookup queue: twenty saved players (no Warcraft Logs request) go through at once,
# even though writing the file is slow; the file is written beside them.
import app  # noqa: E402

lookup.set_metrics({"TANK": ["dps"], "HEALER": ["hps"], "DAMAGER": ["dps"]})  # not your Settings


class SlowCache(lookup.Cache):
    writes = 0

    def save(self, idle=True):
        if self.changed:
            SlowCache.writes += 1
            self.changed = False
            time.sleep(1)  # like writing thousands of saved players
            return True
        return False


class FakeLookup:
    def __init__(self):
        self.cache = SlowCache()

    def look_up(self, member, region, encounter_id):
        self.cache.put(lookup.cache_key(member, region, encounter_id), {"at": time.time(), "ranks": []})
        return None  # no runs in this dungeon

    def looked_up_at(self, member, region, encounter_id):
        return time.time()

    def refresh_rate(self, force=False):
        return {}


lk = FakeLookup()
members = [payload.Member(i, f"Player{i}", "silvermoon", "MAGE", "Fire", "DAMAGER", 700, 3000) for i in range(20)]
for m in members:
    rkey = app.result_key(m, 12345, 16)
    app.state.results[rkey] = {"status": "pending"}
    app.queue_job(1, ("lookup", rkey, m, "eu", 12345, 16))
started = time.time()
threading.Thread(target=app.worker, args=(lk,), daemon=True).start()
while any(app.state.results[app.result_key(m, 12345, 16)]["status"] == "pending" for m in members):
    assert time.time() - started < 5, "lookups held up"
    time.sleep(0.01)
took = time.time() - started
assert took < 1, f"twenty saved players took {took:.1f}s"
assert SlowCache.writes == 0, "the lookup queue doesn't write the file itself"

# The app's saver writes them beside the lookups, once none are waiting.
app.SAVE_CHECK_EVERY = 0.05
real = FakeLookup()
real.cache = lookup.Cache()
threading.Thread(target=app.keep_saving, args=(real,), daemon=True).start()
real.cache.put("later-silvermoon-eu-1", {"at": time.time(), "ranks": []})
while "later-silvermoon-eu-1" not in saved():
    assert time.time() - started < 10, "the saver never wrote the new lookup"
    time.sleep(0.05)
print("ok")
