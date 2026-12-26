"""companion/lookup.py: a one-boss raid listing (The Tidebound Grotto, -33795 = boss 3379 Mythic)
asks Warcraft Logs for that boss only, not for the ten bosses of zone 53.
Run with the app's Python: companion/.venv/bin/python tests/test_raid.py"""
import os
import sys

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))
sys.argv = [sys.argv[0], "--no-window"]

import app  # noqa: E402
import lookup  # noqa: E402
import payload  # noqa: E402

lookup.set_metrics({"TANK": ["dps"], "HEALER": ["hps"], "DAMAGER": ["dps"]})  # not your Settings

BOSS, ZONE = -33795, -535

assert lookup.raid_target(BOSS) == (3379, 5)
assert lookup.raid_boss(BOSS) == 3379 and lookup.raid_boss(ZONE) is None and lookup.raid_boss(61877) is None
assert lookup.zone_raid(ZONE) and not lookup.zone_raid(BOSS) and not lookup.zone_raid(61877)

q = lookup.ranks_query(["dps"], BOSS)
assert "encounterRankings(encounterID: 3379, difficulty: 5, metric: dps)" in q, q
assert "$enc" not in q and "zoneRankings" not in q, q
assert "zoneRankings(zoneID: 53, difficulty: 5, metric: dps)" in lookup.ranks_query(["dps"], ZONE)


def kill(percent, spec="Balance"):
    return {"rankPercent": percent, "spec": spec, "class": 2, "amount": 400000,
            "report": {"code": "abc", "fightID": 11}}


# The shape of a real encounterRankings answer for boss 3379 at difficulty 5.
answer = {"medianPerformance": 81.4, "totalKills": 3, "difficulty": 5, "metric": "dps", "zone": 53,
          "ranks": [kill(95.2), kill(64.0), kill(81.4)]}
member = payload.Member(1, "Motosham", "silvermoon", "DRUID", "Balance", "DAMAGER", 328, 0, 3)

lk = lookup.Lookup.__new__(lookup.Lookup)  # no Warcraft Logs login
lk.player_runs = lambda *a: {"dps": answer}
lk.is_hidden = lambda *a: False
found = lk.look_up(member, "eu", BOSS)
f = found["featured"]
assert f["raid"] and (f["kills"], f["bosses"]) == (1, 1), f
assert f["best"] == 95.2 and f["median"] == 81.4 and f["spec"] == "Balance", f
assert f["url"].endswith("?zone=53&boss=3379&difficulty=5"), f["url"]
assert found["reason"] == "3 kills", found["reason"]
assert f["amount"] == 400000, "the DPS of the best kill: %r" % f.get("amount")

# The paste format: fields 30-32 hold the DPS/HPS of the best kill (older addons stop at 29).
import export  # noqa: E402
record = export.build({"encounterId": BOSS}, [member], {member.key: dict(found, status="done")},
                      lambda m, *_: m.key).split(";")
fields = [r for r in record if r.startswith("Motosham")][0].split(",")
assert fields[1:6] == ["1", "1", "1", "81", "95.2"], fields  # 1/1, median, best, as before
assert len(fields) >= 30 and fields[29] == "400000", fields


# No kill at that difficulty: "no kills".
lk.player_runs = lambda *a: {"dps": {"medianPerformance": None, "totalKills": 0, "zone": 53, "ranks": []}}
assert lk.look_up(member, "eu", BOSS) is None

assert app.profile_url({"region": "eu", "encounterId": BOSS}, member).endswith("?boss=3379&difficulty=5")
assert app.profile_url({"region": "eu", "encounterId": ZONE}, member).endswith("?zone=53&difficulty=5")
print("ok")
