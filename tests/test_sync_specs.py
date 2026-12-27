"""A sync of some specs, or one that pauses halfway, keeps the saved runs of the other specs.
(27 Dec 2026: a sync of 3 specs replaced the 17,000 runs of Altar of Fangs with 499.)"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import sync

AOF = 12993
OLD = [
    "alice-kazzak|H|22|1|1800|250000|90|Holy|1797627161|hps|dps:9000:10",
    "bob-kazzak|D|21|1|1800|400000|80|Fury|1797627161|dps",
    "carl-kazzak|D|23|1|1800|450000|70|Arcane|1797627161|dps",
    "dora-kazzak|D|20|1|1800|350000|60|Frost|1797627161|dps",
]


def run_sync(specs, rankings, stop_after=None):
    """Runs a real sync of Altar of Fangs over OLD, with made-up Warcraft Logs answers.
    rankings: {(class, spec, key): [(name, amount)]}. Returns {(who, role): fields}."""
    tmp = tempfile.mkdtemp()
    for name in ("CONFIG_FILE", "STATE_FILE", "CHECKPOINT_FILE", "COSTS_FILE", "BACKUP_FILE"):
        setattr(sync, name, os.path.join(tmp, name))
    path = sync.addon_data_path(tmp)
    os.makedirs(os.path.dirname(path))
    sync.write_synced_lua(tmp, {AOF: OLD}, {"syncedAt": 1, "region": "EU", "minKey": 20})
    asked = []

    def build(reqs, region):
        asked[:] = reqs
        return "query"

    class Client:
        count = 0

        def query(self, _):
            self.count += 1
            if stop_after and self.count >= stop_after:
                syncer._stop.set()
            world = {}
            for i, r in enumerate(asked):
                key = r["bracket"] + 1
                found = rankings.get((r["wclClass"], r["wclSpec"], key), [])
                world[f"q{i}"] = {"characterRankings": {"hasMorePages": False, "rankings": [
                    {"name": n, "server": {"name": "Kazzak"}, "hardModeLevel": key, "medal": "gold",
                     "duration": 1700000, "amount": a, "startTime": 1798000000000} for n, a in found]}}
            return {"rateLimitData": {}, "worldData": world}

    real, sync._build_batch_query = sync._build_batch_query, build
    try:
        syncer = sync.Syncer(Client, lambda: tmp)
        syncer.set_config({"region": "EU", "minKey": 20, "maxKey": 28, "dungeons": [AOF], "specs": specs,
                           "metrics": {"TANK": ["dps"], "HEALER": ["hps"], "DAMAGER": ["dps"]}})
        syncer._run(resume=False)
    finally:
        sync._build_batch_query = real
    assert syncer._status["state"] == ("stopped" if stop_after else "done"), syncer._status
    lines = [ln.split("|") for ln in sync.read_existing_dungeons(tmp)[AOF]]
    out = {(f[0], f[1]): f for f in lines}
    assert len(out) == len(lines)  # one line per player and role
    return out


def test_other_specs_kept():
    got = run_sync(["WARRIOR:Fury"], {("Warrior", "Fury", 20): [("Eve", 500000), ("Carl", 300000)]})
    assert "|".join(got["alice-kazzak", "H"]) == OLD[0]
    assert got["eve-kazzak", "D"][7] == "Fury"
    assert got["carl-kazzak", "D"][7] == "Arcane"  # the higher run of the other spec stays
    assert ("bob-kazzak", "D") not in got  # Fury was read to the end, and Bob isn't on it any more


def test_shared_spec_name():
    got = run_sync(["MAGE:Frost"], {("Mage", "Frost", 20): [("Eve", 500000)]})
    assert ("dora-kazzak", "D") in got  # may be a Death Knight
    got = run_sync(["MAGE:Frost", "DEATHKNIGHT:Frost"], {("Mage", "Frost", 20): [("Eve", 500000)]})
    assert ("dora-kazzak", "D") not in got


def test_new_run_replaces():
    got = run_sync(["WARRIOR:Fury"], {("Warrior", "Fury", 20): [("Dora", 1)], ("Warrior", "Fury", 21): [("Eve", 1)],
                                      ("Warrior", "Fury", 22): [("Bob", 480000)]})
    assert got["bob-kazzak", "D"][2] == "22"
    assert got["dora-kazzak", "D"][7] == "Fury"


def test_paused_halfway():
    # Stopped after key +20: Bob's +21 isn't read yet, so the saved one stays.
    got = run_sync(["WARRIOR:Fury"], {("Warrior", "Fury", 20): [("Eve", 5), ("Bob", 6)],
                                      ("Warrior", "Fury", 21): [("Bob", 7)]}, stop_after=1)
    assert got["bob-kazzak", "D"][2] == "21" and len(got) == 5


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
