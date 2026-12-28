"""What was synced and when (sync-history.json): syncs of different key levels add up, each keeps its
own date, and "only what was never synced" reads nothing twice. Before, one date and one key range
stood for everything, and a +22 sync deleted the saved +23 runs of its specs."""
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import history
import priority
import sync

AOF = 12993
RANKINGS = {("Warrior", "Fury", 22): [("Bob", 480000), ("Eve", 470000)], ("Warrior", "Fury", 23): [("Carl", 500000)],
            ("Mage", "Frost", 22): [("Dora", 400000)]}


class Setup:
    def __init__(self):
        self.tmp = tempfile.mkdtemp()
        for name in ("CONFIG_FILE", "STATE_FILE", "CHECKPOINT_FILE", "COSTS_FILE", "BACKUP_FILE"):
            setattr(sync, name, os.path.join(self.tmp, name))
        os.makedirs(os.path.dirname(sync.addon_data_path(self.tmp)))
        self.asked, self.lists_read = [], 0
        sync._build_batch_query = self.build
        self.syncer = sync.Syncer(lambda: self, lambda: self.tmp)

    def build(self, reqs, region):
        self.asked[:] = reqs
        self.lists_read += len(reqs)
        return "query"

    def query(self, text):
        if "reportData" in text:  # priority damage: everyone did 10,000,000
            both = [{"name": n, "total": 10000000} for n in ("Bob", "Carl")]
            enemies = [{"guid": 259445, "sources": both}, {"guid": 262011, "sources": both}, {"guid": 270306, "sources": both},
                       {"guid": 999, "sources": both}]  # a boss, two priority mobs, anything else
            pulls = [{"encounterID": 0, "startTime": 0, "endTime": 900000}, {"encounterID": 3456, "startTime": 900000, "endTime": 1000000}]
            reports = {f"r{i}": {"fights": [{"dungeonPulls": pulls}], "table": {"data": {"entries": enemies}}}
                       for i in range(text.count("report(code"))}
            return {"rateLimitData": {}, "reportData": reports}
        world = {}
        for i, r in enumerate(self.asked):
            key = r["bracket"] + 1
            world[f"q{i}"] = {"characterRankings": {"hasMorePages": False, "rankings": [
                {"name": n, "server": {"name": "Kazzak"}, "hardModeLevel": key, "medal": "gold", "duration": 2000000,
                 "amount": a, "startTime": 1798000000000, "report": {"code": "log" + n, "fightID": 3}}
                for n, a in RANKINGS.get((r["wclClass"], r["wclSpec"], key), [])]}}
        return {"rateLimitData": {}, "worldData": world}

    def sync(self, specs, low, high, **more):
        self.lists_read = 0
        self.syncer.set_config({"region": "EU", "minKey": low, "maxKey": high, "dungeons": [AOF], "specs": specs,
                                "metrics": {"TANK": ["dps"], "HEALER": ["hps"], "DAMAGER": ["dps"]}, **more})
        self.syncer._run(resume=False)
        snap = self.syncer.snapshot()
        assert snap["status"]["state"] == "done", snap["status"]
        return snap

    def names(self):
        return sorted(line.split("-")[0] for line in sync.read_existing_dungeons(self.tmp)[AOF])

    def lua(self):
        with open(sync.addon_data_path(self.tmp), encoding="utf-8") as f:
            return f.read()


def test_key_ranges_add_up():
    s = Setup()
    s.sync(["WARRIOR:Fury"], 23, 23)
    snap = s.sync(["WARRIOR:Fury"], 22, 22)
    assert s.names() == ["bob", "carl", "eve"], s.names()
    rows = snap["history"][str(AOF)]
    assert [(r["min"], r["max"], r["specs"]) for r in rows] == [(22, 23, ["WARRIOR:Fury"])], rows
    assert f"{AOF}|WARRIOR:Fury|" in s.lua()


def test_only_missing():
    s = Setup()
    s.sync(["WARRIOR:Fury"], 22, 23)
    assert s.lists_read > 0
    snap = s.sync(["WARRIOR:Fury"], 22, 23, refreshHours=0)
    assert s.lists_read == 0 and snap["toSync"]["specs"] == 0 and snap["estimate"]["estimatedPoints"] == 0, snap["toSync"]
    s.sync(["WARRIOR:Fury", "MAGE:Frost"], 22, 23, refreshHours=0)
    assert s.lists_read > 0 and s.names() == ["bob", "carl", "dora", "eve"]
    s.sync(["WARRIOR:Fury"], 22, 23)  # "everything selected" reads it again
    assert s.lists_read > 0


def test_skips_synced_key_levels():
    """Roee: "If I syncd 21-22 ... i also want +20 and +23s. i wouldnt want to sync the 21-22s again"."""
    s = Setup()
    levels = []
    build = s.build

    def spy(reqs, region):
        levels.extend(r["bracket"] + 1 for r in reqs)
        return build(reqs, region)
    sync._build_batch_query = spy
    s.sync(["WARRIOR:Fury"], 22, 22)
    s.syncer._history.mark("EU", AOF, "WARRIOR:Fury", "dps", 22, 22, 1000)
    levels.clear()
    RANKINGS["Warrior", "Fury", 21] = [("Abe", 400000), ("Bob", 390000)]
    try:
        s.syncer.set_config({**s.syncer.config(), "minKey": 21, "maxKey": 23, "refreshHours": 0})
        before = s.syncer.snapshot()
        assert before["toSync"]["levels"] == [21, 23], before["toSync"]
        full = s.syncer.estimate({**s.syncer.config(), "refreshHours": -1})["estimatedPoints"]
        assert 0 < before["estimate"]["estimatedPoints"] < full, (before["estimate"], full)
        s.sync(["WARRIOR:Fury"], 21, 23, refreshHours=0)
    finally:
        del RANKINGS["Warrior", "Fury", 21]
    assert levels == [21, 23], levels
    # The +22 runs are still there (Bob keeps his +22, not his +21), with their own date.
    lines = {ln.split("|")[0]: ln.split("|")[2] for ln in sync.read_existing_dungeons(s.tmp)[AOF]}
    assert lines == {"abe-kazzak": "21", "bob-kazzak": "22", "eve-kazzak": "22", "carl-kazzak": "23"}, lines
    assert f"{AOF}|WARRIOR:Fury|22|22|1000" in s.lua()
    levels.clear()
    s.syncer._run(only_dungeons=[AOF])  # a dungeon's own Sync button follows the choice too
    assert levels == []


def test_new_number_reads_the_level_again():
    s = Setup()
    s.sync(["WARRIOR:Fury"], 22, 23)
    s.syncer.set_config({**s.syncer.config(), "refreshHours": 0,
                         "metrics": {"TANK": ["dps"], "HEALER": ["hps"], "DAMAGER": ["dps", "bossdps"]}})
    assert s.syncer.snapshot()["toSync"]["levels"] == [22, 23]


def test_paused_sync_keeps_its_levels():
    s = Setup()
    s.sync(["WARRIOR:Fury"], 22, 22)
    s.syncer.set_config({**s.syncer.config(), "specs": ["WARRIOR:Fury", "MAGE:Frost"], "maxKey": 23, "refreshHours": 0})
    cfg = s.syncer.config()
    wanted = sync.levels_to_sync(cfg, s.syncer._history, 0)
    assert wanted == {(AOF, "WARRIOR:Fury"): [23], (AOF, "MAGE:Frost"): [22, 23]}, wanted
    done = sync._stream_id(AOF, "MAGE:Frost", "dps")
    sync.save_checkpoint(cfg, {done}, {}, 0, 0, wanted)
    s.lists_read = 0
    s.syncer._run(resume=True)
    assert s.lists_read == 1 and s.names() == ["bob", "carl", "eve"], (s.lists_read, s.names())


def test_old_data_is_read_again():
    s = Setup()
    s.sync(["WARRIOR:Fury"], 22, 23)
    s.syncer._history.mark("EU", AOF, "WARRIOR:Fury", "dps", 22, 23, time.time() - 30 * 3600)
    s.sync(["WARRIOR:Fury"], 22, 23, refreshHours=72)
    assert s.lists_read == 0
    s.sync(["WARRIOR:Fury"], 22, 23, refreshHours=24)
    assert s.lists_read > 0
    # The addon's file was emptied: what the history says doesn't count.
    sync.write_synced_lua(s.tmp, {}, {"syncedAt": 1, "region": "EU"}, merge_other_dungeons=False)
    s.sync(["WARRIOR:Fury"], 22, 23, refreshHours=0)
    assert s.lists_read > 0 and s.names() == ["bob", "carl", "eve"]


def test_dates_stay_apart():
    h = history.History(os.path.join(tempfile.mkdtemp(), "h.json"))
    h.mark("EU", AOF, "MAGE:Frost", "dps", 21, 22, 1000)
    h.mark("EU", AOF, "MAGE:Frost", "dps", 23, 28, 2000)
    h.save()
    h = history.History(h.path)
    assert h.ranges("EU", AOF) == [("MAGE:Frost", 21, 28, 1000)]
    assert h.ranges("EU", AOF, same_time=True) == [("MAGE:Frost", 21, 22, 1000), ("MAGE:Frost", 23, 28, 2000)]
    assert h.synced_at("EU", AOF, "MAGE:Frost", ["dps", "bossdps"], 21, 22) is None
    assert h.synced_at("US", AOF, "MAGE:Frost", ["dps"], 21, 22) is None


def test_priority_damage():
    s = Setup()
    snap = s.sync(["WARRIOR:Fury"], 22, 23)
    assert "prio:" not in s.lua() and snap["priority"]["left"] is None  # off
    snap = s.sync(["WARRIOR:Fury"], 22, 23, refreshHours=0, priorityKey=23)
    lines = {ln.split("-")[0]: ln.split("|") for ln in sync.read_existing_dungeons(s.tmp)[AOF]}
    # Priority: 20,000,000 over the 2000 seconds of the run. Boss: 10,000,000 over a 100 second fight.
    # Too few runs for a percentile.
    assert lines["carl"][12:] == ["prio:10000:", "boss:100000:", "mobs:262011=10000:,270306=10000:"], lines["carl"]
    assert len(lines["bob"]) < 13 and snap["priority"]["left"] == 0  # +22 is under the chosen level
    # A later sync keeps it without asking again.
    s.sync(["WARRIOR:Fury"], 22, 23)
    assert s.lua().count("prio:10000:") == 1


def test_own_priority_mobs():
    """The player's own mobs count right away, for runs already fetched, without a new request."""
    s = Setup()
    s.sync(["WARRIOR:Fury"], 22, 23, priorityKey=23)
    try:
        priority.set_custom({str(AOF): ["Rattling Writhe", "No Such Mob"]})
        assert priority.custom() == {str(AOF): ["Rattling Writhe"]}
        s.query = None  # any request would fail
        s.syncer.mobs_changed()
        end = time.time() + 8
        while "prio:5000:" not in s.lua() and time.time() < end:
            time.sleep(0.1)
        assert "prio:5000:" in s.lua() and "boss:100000:" in s.lua() and "prio:10000:" not in s.lua()
        snap = s.syncer.snapshot()["priority"]
        assert snap["changed"] == [AOF] and [m["name"] for m in snap["mobs"][str(AOF)] if m["on"]] == ["Rattling Writhe"]
        priority.set_custom({str(AOF): []})  # none at all: no priority number
        assert priority.numbers(AOF, {"bossSeconds": 1, "damage": {"bob": {"262011": 5}}}, "Bob", 10) == (0, None)
        priority.set_custom({str(AOF): priority.default_names(AOF)})
        assert not priority.custom()  # the same as PugLogs' list
    finally:
        priority.set_custom({})


def test_damage_per_mob():
    """Roee: "if for this specific run i want to see the damage to Brutal Overseer or Devouring Brutalize"."""
    arena, overseer, brutalizer = 12923, 252053, priority.mob_ids(12923)["Devouring Brutalizer"]
    run = {"bossSeconds": 1, "damage": {"bob": {str(overseer): 18512000}, "eve": {"1": 5}}}
    assert priority.mob_damage(arena, run, "Bob") == {overseer: 18512000}, "nobody fought the Brutalizer"
    assert priority.mob_damage(arena, run, "Eve") == {overseer: 0}
    assert priority.mob_damage(arena, run, "Zoe") is None
    assert list(priority.mob_ids(arena)) == sorted(priority.mob_ids(arena))
    names = [m["name"].lower() for m in priority.choices(arena)]
    assert names == sorted(names) and len(names) > 20

    class Store:  # six runs with the mob, one where the group skipped it
        def shown(self, d):
            return {(f"p{i}-kazzak", "D", 100): ("MAGE:Frost", "log", i, True) for i in range(7)}

        def runs(self, d):
            return {("log", i): {"bossSeconds": 0, "damage": {f"p{i}": {str(overseer): (i + 1) * 1000000} if i < 6 else {"1": 5}}}
                    for i in range(7)}
    lines = priority.add_to_lines(arena, [f"p{i}-kazzak|D|22|1|1000|5|5|Frost|100|dps" for i in range(7)], Store(), sync.compute_percent)
    mobs = [line.split("|")[14] if line.count("|") > 13 else "" for line in lines]
    assert mobs[5] == f"mobs:{overseer}=6000:100" and mobs[0].startswith(f"mobs:{overseer}=1000:") and mobs[6] == "", mobs
    assert brutalizer not in priority.mob_damage(arena, run, "Bob")


def test_addon_has_the_same_mobs():
    with open(os.path.join(ROOT, "PugLogs", "Data", "Mobs.lua"), encoding="utf-8") as f:
        text = f.read()
    for d, mobs in priority.MOBS.items():
        part = text.split(f"[{d}] = {{")[1].split("\n\t},")[0]
        for name in {name for name, _ in mobs.values()}:
            lowest = min(i for i, (n, _) in mobs.items() if n == name)
            assert f'[{lowest}] = "{name}",' in part, (d, name)


def test_reading_a_run():
    def enemy(guid, *sources):
        return {"guid": guid, "sources": [{"name": n, "total": t} for n, t in sources]}
    run = priority.read_report({"fights": [{"dungeonPulls": [
        {"encounterID": 2126, "startTime": 0, "endTime": 50000}, {"encounterID": 2127, "startTime": 60000, "endTime": 99000}]}],
        "table": {"data": {"entries": [enemy(263658, ("Bob", 5000000), ("Twin", 6), ("Twin", 7)), enemy(135007, ("Bob", 900))]}}})
    # The Avatar's fight has no boss to attack; Galvazzt counts, though Warcraft Logs leaves him out.
    assert run == {"bossSeconds": 50.0, "damage": {"bob": {263658: 5000000, 135007: 900}}}, run
    assert priority.numbers(61877, run, "Bob", 9) == (100000, 100)
    assert priority.numbers(61877, run, "Twin", 9) == (None, None)
    assert priority.read_report(None) == {"bossSeconds": 0, "damage": {}}


def test_priority_list():
    # Roee's list for Altar of Fangs. No bosses anywhere: they have their own number.
    assert priority.default_names(AOF) == ["Rattling Writhe", "Ritual Chieftain", "Twinfang Harrower", "Ula'tek's Chosen"]
    for d in sync.DUNGEONS:
        assert priority.default_names(d["id"]) and priority.BOSSES[d["id"]]
        assert not set(priority.BOSSES[d["id"]]) & set(priority.MOBS[d["id"]])


def test_first_history_survives_other_settings():
    """An app from before the history: what it synced counts, also after the settings change and a restart."""
    s = Setup()
    s.sync(["WARRIOR:Fury"], 22, 22)
    os.remove(sync.history_file())
    old = sync.Syncer(lambda: s, lambda: s.tmp)
    assert not os.path.exists(sync.history_file()), "only looking writes nothing"
    old.set_config({**old.config(), "maxKey": 23, "refreshHours": 0})
    again = sync.Syncer(lambda: s, lambda: s.tmp)
    assert again.snapshot()["toSync"]["levels"] == [23], again.snapshot()["toSync"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
