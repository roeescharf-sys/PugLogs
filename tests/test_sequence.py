"""Roee: "lets say i want to look up a bunch that costs 5000 points, but i only have 250 or so. So, I'd want
puglogs to look up a group every hour until it gets them all." A sync that needs more than one hour's
points reads a part each hour. Before, closing the app or losing the connection once ended it."""
import json
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import sync
import wcl

AOF, DEN = 12993, 12825
LIMIT = 13  # ranking points per hour; every page costs one


class Quit(BaseException):
    """The app is closed: the sync's thread ends without any clean-up."""


class Setup:
    """A stand-in Warcraft Logs with an hourly limit, and a clock that jumps to the next hour."""

    def __init__(self, tmp=None, **config):
        self.tmp = tmp or tempfile.mkdtemp()
        for name in ("CONFIG_FILE", "STATE_FILE", "CHECKPOINT_FILE", "COSTS_FILE", "BACKUP_FILE"):
            setattr(sync, name, os.path.join(self.tmp, name))
        os.makedirs(os.path.dirname(sync.addon_data_path(self.tmp)), exist_ok=True)
        self.spent, self.hours, self.read, self.errors, self.seen = 0, 1, [], [], []
        self.quit_in_hour = None
        self.most = 0
        sync._build_batch_query = lambda reqs, region: reqs
        self.syncer = sync.Syncer(lambda: self, lambda: self.tmp)
        self.syncer._sleep_until = self.sleep
        if config:
            self.syncer.set_config({"region": "EU", "minKey": 21, "maxKey": 23, "dungeons": [AOF, DEN],
                                    "specs": ["WARRIOR:Fury", "MAGE:Frost", "ROGUE:Subtlety", "HUNTER:Survival"],
                                    "metrics": {"TANK": ["dps"], "HEALER": ["hps"], "DAMAGER": ["dps"]}, **config})

    def sleep(self, until):
        self.seen.append(self.syncer.snapshot())
        if self.quit_in_hour == self.hours:
            raise Quit
        if self.seen[-1]["status"]["message"].startswith("This hour"):
            self.hours += 1
            self.spent = 0

    def rate(self):
        return {"databaseLimitPerHour": LIMIT, "databasePointsSpentThisHour": self.spent, "limitPerHour": 9000,
                "pointsSpentThisHour": 0, "pointsResetIn": 1800}

    rate_limit = rate

    def query(self, reqs):
        if self.errors:
            raise self.errors.pop(0)
        if self.spent + len(reqs) > LIMIT:
            raise wcl.DatabaseLimit("used up")
        self.spent += len(reqs)
        self.most = max(self.most, self.spent)
        world = {}
        for i, r in enumerate(reqs):
            key = r["bracket"] + 1
            self.read.append((r["dungeonId"], r["wclSpec"], key))
            world[f"q{i}"] = {"characterRankings": {"hasMorePages": False, "rankings": [
                {"name": f"{r['wclSpec']}{key}", "server": {"name": "Kazzak"}, "hardModeLevel": key, "medal": "gold",
                 "duration": 2000000, "amount": 1000, "startTime": 1798000000000, "report": {"code": "a", "fightID": 1}}]}}
        return {"rateLimitData": self.rate(), "worldData": world}

    def run(self, **how):
        assert self.syncer.start(**how)
        self.syncer._thread.join(20)
        return self.syncer.snapshot()["status"]

    def everything(self):
        lines = {d: len(rows) for d, rows in sync.read_existing_dungeons(self.tmp).items()}
        assert lines == {AOF: 12, DEN: 12}, lines


def test_a_part_every_hour():
    s = Setup(hourShare=100)
    assert s.syncer.snapshot()["sequence"] is None
    status = s.run()
    assert status["state"] == "done", status
    s.everything()
    assert len(s.read) == len(set(s.read)) == 24, "nothing is read twice"
    assert s.hours == 3, s.hours
    first = s.seen[0]["sequence"]
    assert first["part"] == 1 and first["parts"] >= 2 and first["pointsLeft"] > 0 and first["doneAt"] > time.time(), first
    assert s.seen[1]["sequence"]["part"] == 2
    assert not os.path.exists(sync.sequence_file())


def test_goes_on_after_a_restart():
    import threading
    s = Setup(hourShare=100)
    s.quit_in_hour = 2
    hook, threading.excepthook = threading.excepthook, lambda args: None
    # Quitting ends the thread where it is; here, its clean-up would run.
    keep, sync.save_sequence = sync.save_sequence, lambda seq: keep(seq) if seq else None
    try:
        s.run()
    finally:
        sync.save_sequence, threading.excepthook = keep, hook
    assert sync.load_sequence()["part"] == 2
    again = Setup(s.tmp)
    # Other settings in the window meanwhile: the sequence keeps its own.
    again.syncer.set_config({**again.syncer.config(), "dungeons": [AOF], "maxKey": 21})
    status = again.run(go_on=True)
    assert status["state"] == "done", status
    again.everything()
    assert len(s.read + again.read) == 24, (len(s.read), len(again.read))
    assert not again.syncer.start(go_on=True), "nothing left"


def test_app_start():
    """The app goes on by itself, also when only the priority damage was left to fetch."""
    s = Setup(hourShare=100)
    asked = []
    s.syncer._fill_priority = lambda cfg, client, wow_dir: (asked.append(cfg["priorityKey"]), (True, 0))[1]
    cfg = {**s.syncer.config(), "priorityKey": 22}
    sync.save_sequence({"config": cfg, "refreshHours": -1, "priorityOnly": True, "part": 4, "points": 9})
    creds, wcl.load_credentials = wcl.load_credentials, lambda: None
    real, naps = time.sleep, []

    def sleep(seconds):
        naps.append(seconds)
        if len(naps) == 2:
            s.syncer._thread.join(10)
            raise Quit
    time.sleep = sleep
    try:
        s.syncer._scheduler_loop()
    except Quit:
        pass
    finally:
        time.sleep, wcl.load_credentials = real, creds
    assert asked == [22] and not s.read, (asked, s.read)
    assert sync.load_sequence() is None and s.syncer.snapshot()["status"]["state"] == "done"


def test_stop_is_final():
    s = Setup(hourShare=100)
    s.syncer._sleep_until = lambda until: s.syncer.stop()
    assert s.run()["state"] == "stopped"
    assert sync.load_sequence() is None
    assert s.syncer.snapshot()["status"]["hasCheckpoint"]


def test_lost_connection():
    s = Setup(hourShare=100)
    s.errors = [wcl.ServiceUnavailable("Can't reach Warcraft Logs")] * 8
    assert s.run()["state"] == "done"
    s.everything()
    s = Setup(hourShare=100)
    s.errors = [wcl.WCLError("Bad request")] * 9
    status = s.run()
    assert status["state"] == "error" and len(s.errors) == 5, (status, len(s.errors))


def test_share_of_the_hour():
    s = Setup(hourShare=50)
    parts = s.syncer.estimate(s.syncer.config(), LIMIT)["parts"]
    assert parts > s.syncer.estimate({**s.syncer.config(), "hourShare": 100}, LIMIT)["parts"]
    assert s.run()["state"] == "done"
    s.everything()
    assert s.most == 10 and s.hours == 3, (s.most, s.hours)  # stops at half; one request reads five lists
    assert sync.normalize_config({"hourShare": 7})["hourShare"] == 100


def test_done_time_of_priority_damage():
    """Roee, 7,300 of 9,423 runs done: the window said "Done around" the time it was right then."""
    s = Setup(hourShare=100)
    rate = {"limitPerHour": 9000, "pointsSpentThisHour": 5000, "pointsResetIn": 1500}
    st = {"state": "running", "phase": "priority", "total": 1000, "completed": 0, "rate": rate, "retryAt": None}
    seq = s.syncer._sequence_status(st)
    minutes = (seq["doneAt"] - time.time()) / 60
    assert 17 < minutes < 20 and seq["parts"] == 1, (minutes, seq)  # 1,000 runs, 1.1 s each
    seq = s.syncer._sequence_status({**st, "total": 2000})  # 5,600 points, 3,900 left this hour
    minutes = (seq["doneAt"] - time.time()) / 60
    assert 30 < minutes < 45 and seq["parts"] == 2, (minutes, seq)
    seq = s.syncer._sequence_status({**st, "total": 7000, "state": "waiting", "retryAt": time.time() + 600})
    minutes = (seq["doneAt"] - time.time()) / 60
    assert 130 < minutes < 160 and seq["parts"] == 4, (minutes, seq)  # 19,600 points: three more hours


def test_priority_level_changed_meanwhile():
    s = Setup(hourShare=100)
    s.syncer._config["priorityKey"] = 21
    s.syncer._priority_runs = lambda cfg: ([(AOF, "a", i) for i in range(30 if cfg["priorityKey"] == 21 else 10)], 0)
    fetched, priority_fetch, write = [], sync.priority.fetch, sync.write_synced_lua
    sync.priority.fetch = lambda client, store, batch: fetched.extend(batch) or {}
    sync.write_synced_lua = lambda *a, **k: None
    try:
        s.syncer._fill_priority({**s.syncer.config(), "priorityKey": 22}, None, None)
    finally:
        sync.priority.fetch, sync.write_synced_lua = priority_fetch, write
    assert len(fetched) == 30, len(fetched)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
