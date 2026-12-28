"""Both Warcraft Logs allowances in the window: the counts a sync gets reach the header at once.
(During a sync the header said 2 of 9,000 points were used while the sync had used 6,235.)
Run with the app's Python: companion/.venv/bin/python tests/test_meters.py"""
import os
import sys
import tempfile

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import lookup  # noqa: E402
import sync  # noqa: E402

sync.STATE_FILE = os.path.join(tempfile.mkdtemp(), "sync-state.json")

lk = lookup.Lookup(log=lambda text: None)
lk._set_rate({"limitPerHour": 9000, "pointsSpentThisHour": 2, "pointsResetIn": 3000,
              "databaseLimitPerHour": 3200, "databasePointsSpentThisHour": 0})
syncer = sync.Syncer(lambda: None, lambda: None)
syncer._set(rate={"limitPerHour": 9000})  # not connected yet: nothing happens
syncer.on_rate = lk.share_rate
syncer._set(rate={"limitPerHour": 9000, "pointsSpentThisHour": 6235, "pointsResetIn": 1000,
                  "databaseLimitPerHour": 3200, "databasePointsSpentThisHour": 8})
rate = lk.estimated_rate()
assert rate["pointsSpentThisHour"] == 6235 and rate["databasePointsSpentThisHour"] == 8, rate
assert 990 < rate["pointsResetIn"] <= 1000, rate
syncer._set(rate={})  # an answer without counts keeps the last ones
syncer._set(rate={"limitPerHour": 9000})
assert lk.estimated_rate()["pointsSpentThisHour"] == 6235

# The window always has both, each with its label.
with open(os.path.join(ROOT, "companion", "web", "index.html"), encoding="utf-8") as f:
    page = f.read()
assert "Ranking points <span" in page and "Ordinary points <span" in page and '<span id="rate">' in page
print("ok")
