"""Tests for companion/sync.py (leaderboard sync config, formatting and Lua export)."""
import os
import sys
import tempfile

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import sync

_tmp = tempfile.mkdtemp()  # not the real files
sync.BACKUP_FILE = os.path.join(_tmp, "synced-logs.lua")
sync.STATE_FILE = os.path.join(_tmp, "sync-state.json")  # (priority.db is beside it)


def test_helpers():
    assert sync.realm_slug("Tarren Mill") == "tarren-mill"
    assert sync.realm_slug("Azjol-Nerub") == "azjolnerub"
    assert sync.realm_slug("Arak-arahm") == "arakarahm"
    assert sync.realm_slug("Mal'Ganis") == "malganis"
    assert sync.realm_slug("Свежеватель Душ") == "soulflayer"
    assert sync.realm_slug("Ревущий фьорд") == "howling-fjord"
    assert sync.realm_slug("Гордунни") == "gordunni"
    assert sync.lua_lower("Tvknochén") == "tvknochén"
    assert sync.compute_percent(0, 100) == 100
    assert sync.compute_percent(99, 100) == 1
    assert sync.compute_percent(0, 1) == 100


def test_config_and_estimate():
    cfg = sync.normalize_config({
        "region": "eu",
        "minKey": 22,
        "maxKey": 24,
        "autoEveryHours": 1,
        "dungeons": [12993, 999999],
        "specs": ["MAGE:Frost", "INVALID:Spec"],
        "metrics": {"DAMAGER": ["dps", "bossdps", "bogus"], "TANK": [], "HEALER": ["hps"]},
    })
    assert cfg["region"] == "EU"
    assert cfg["minKey"] == 22 and cfg["maxKey"] == 24
    assert sync.normalize_config({"minKey": 23, "maxKey": 20})["maxKey"] == 23
    assert sync.key_range_label(22, 24) == "+22-+24"
    assert sync.key_range_label(22, 22) == "+22"
    assert sync.key_range_label(21, 28) == "+21+"
    assert cfg["autoEveryHours"] == 1
    assert sync.normalize_config({"autoEveryHours": 99})["autoEveryHours"] == 0
    assert cfg["dungeons"] == [12993]
    assert cfg["specs"] == ["MAGE:Frost"]
    assert cfg["metrics"]["DAMAGER"] == ["dps", "bossdps"]
    assert cfg["metrics"]["TANK"] == []

    est = sync.estimate_cost(cfg, db_limit_per_hour=250, costs={"pointsPerPage": 1.35, "pages": {}})
    assert est["triples"] == 2
    assert est["estimatedPoints"] > 0
    assert est["measured"] is False
    assert est["fitsInOneHour"] is True

    # When real measured page counts exist, estimate_cost uses them directly.
    measured_costs = {
        "pointsPerPage": 1.5,
        "pages": {
            "EU:12993:MAGE:Frost:22": 2,
            "EU:12993:MAGE:Frost:23": 1,
            "EU:12993:MAGE:Frost:24": 1,
        },
    }
    est2 = sync.estimate_cost(cfg, db_limit_per_hour=250, costs=measured_costs)
    assert est2["measured"] is True
    assert est2["estimatedPoints"] == 12  # (2+1+1) pages * 2 metrics * 1.5 pts/page


def test_build_and_render_lua():
    records = {
        ("ownxx-tarren-mill", "DAMAGER"): {
            "primaryMetric": "dps",
            "metricOrder": ["dps", "bossdps"],
            "metrics": {
                "dps": {"key": 23, "timed": True, "seconds": 1737, "amount": 444360.4, "percent": 98, "spec": "Frost", "runTime": 1797627161},
                "bossdps": {"key": 23, "timed": True, "seconds": 1737, "amount": 86121.2, "percent": 92, "spec": "Frost", "runTime": 1797627161},
            },
            "byKey": {
                ("bossdps", 23): {"key": 23, "timed": True, "seconds": 1737, "amount": 86121.2, "percent": 92, "spec": "Frost", "runTime": 1797627161},
            },
        }
    }
    lines = sync.build_dungeon_lines(records)
    assert lines == ["ownxx-tarren-mill|D|23|1|1737|444360|98|Frost|1797627161|dps|bossdps:86121:92"]
    lua_src = sync.render_lua({12993: lines}, {"syncedAt": 1798300000, "region": "EU", "minKey": 21, "playerCount": 1, "entryCount": 1})
    assert "ns.SyncedLogs = {" in lua_src
    assert "[12993] = [=[ownxx-tarren-mill|D|23|1|1737|444360|98|Frost|1797627161|dps|bossdps:86121:92]=]," in lua_src

    # Incremental dungeon merge preserves previously synced dungeons.
    tmp = tempfile.mkdtemp()
    sync.write_synced_lua(tmp, {12993: lines}, {"syncedAt": 1, "region": "EU", "minKey": 21})
    other = ["alice-kazzak|H|22|1|1800|250000|90|Holy|1797627161|hps"]
    _, p_cnt, e_cnt = sync.write_synced_lua(tmp, {12825: other}, {"syncedAt": 2, "region": "EU", "minKey": 21})
    assert p_cnt == 2 and e_cnt == 2
    cov = sync.dungeon_coverage(tmp)
    assert cov["12993"]["runs"] == 1 and cov["12825"]["runs"] == 1 and cov["12923"]["runs"] == 0


if __name__ == "__main__":
    test_helpers()
    test_config_and_estimate()
    test_build_and_render_lua()
    print("ok")
