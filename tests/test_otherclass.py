"""companion/lookup.py: runs that Warcraft Logs keeps under a player's name but that another
character made (the name changed hands) are not shown as theirs. A Subtlety Rogue was shown the
+16 of a Guardian Druid who had the name before.
Run with the app's Python: companion/.venv/bin/python tests/test_otherclass.py"""
import os
import sys

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))
sys.argv = [sys.argv[0], "--no-window"]

import export  # noqa: E402
import lookup  # noqa: E402
import payload  # noqa: E402

lookup.set_metrics({"TANK": ["dps"], "HEALER": ["hps"], "DAMAGER": ["dps", "bossdps"]})  # not your Settings


def run(wcl_class, spec, key, amount, logged=True):
    """A run as Warcraft Logs' encounterRankings gives it (class 2 = Druid, 8 = Rogue)."""
    return {"class": wcl_class, "spec": spec, "bracketData": key, "medal": "bronze", "amount": amount,
            "rankPercent": 36.5, "todayPercent": 34.2, "duration": 1812000, "startTime": 1791500000000,
            "score": 427.1, "report": {"code": "abc", "fightID": 3 if logged else None}}


def look_up(member, runs):
    lk = lookup.Lookup.__new__(lookup.Lookup)  # no Warcraft Logs login
    lk.player_runs = lambda *a: runs
    lk.is_hidden = lambda *a: False
    return lk.look_up(member, "eu", 61877)


rogue = payload.Member(1, "Samename", "blackrock", "ROGUE", "Subtlety", "DAMAGER", 333, 3753, 3)
druid_runs = {"dps": [run(2, "Guardian", 16, 126590)], "bossdps": [run(2, "Guardian", 16, 9140)],
              "playerscore": [run(2, "Guardian", 16, 427), run(2, "Guardian", 10, 335, logged=False)]}

# The name's page on Warcraft Logs only holds a Druid's runs: no logs for the Rogue.
found = look_up(rogue, druid_runs)
assert found == {"otherClass": "Druid"}, found

# The Druid who made the runs still gets them.
druid = payload.Member(2, "Samename", "blackrock", "DRUID", "Guardian", "TANK", 333, 3000, 3)
found = look_up(druid, druid_runs)
assert found and found["featured"]["key"] == 16 and found["featured"]["spec"] == "Guardian", found

# Both characters' runs on the page: the Rogue gets only their own.
mixed = {"dps": [run(2, "Guardian", 16, 126590), run(8, "Subtlety", 12, 300000)], "bossdps": [],
         "playerscore": [run(2, "Guardian", 16, 427), run(8, "Subtlety", 12, 380)]}
found = look_up(rogue, mixed)
assert found and found["featured"]["key"] == 12 and found["featured"]["spec"] == "Subtlety", found
assert "top" not in found and "over" not in found, f"nothing of the Druid's is left: {found}"

# A class we don't know (the addon's "look up again" sends none) and runs without a class: kept.
unknown = payload.Member(3, "Samename", "blackrock", "", "", "DAMAGER", 0, 0, 0)
assert look_up(unknown, druid_runs)["featured"]["key"] == 16
no_class = {"dps": [dict(run(8, "Subtlety", 14, 1), **{"class": None})], "bossdps": [], "playerscore": []}
assert look_up(rogue, no_class)["featured"]["key"] == 14

# A raid summary carries no class: a spec the class doesn't have means another character.
assert lookup.class_has_spec("ROGUE", "Subtlety") and not lookup.class_has_spec("ROGUE", "Guardian")
assert lookup.class_has_spec("HUNTER", "BeastMastery") and lookup.class_has_spec("", "Guardian")

# The paste text says so in the "no logs" record (older addons read it as plain "no logs").
listing = {"encounterId": 61877, "key": 0, "dungeon": "Temple of Sethraliss"}
results = {"k": {"status": "nodata", "otherClass": "Druid"}}
text = export.build(listing, [rogue], results, lambda m, enc, key: "k")
assert ";Samename-blackrock,0,other,Druid;" in text, text
results = {"k": {"status": "nodata"}}
assert ";Samename-blackrock,0;" in export.build(listing, [rogue], results, lambda m, enc, key: "k")
print("ok")
