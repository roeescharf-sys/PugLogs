"""Pulls Warcraft Logs Mythic+ leaderboards directly into the PugLogs WoW addon.

Users choose their own region, minimum key level, dungeons, classes/specs and metrics (DPS,
HPS, Boss DPS per role), using their own Warcraft Logs API client. The synced data is written
to Interface/AddOns/PugLogs/Data/SyncedLogs.lua so WoW shows runs immediately with no
companion window, no QR screenshots and no pasting.
"""
import argparse
import json
import math
import os
import re
import shutil
import sys
import threading
import time

import history
import payload
import priority
import wcl
import wowdir

CONFIG_FILE = os.path.expanduser("~/.config/puglogs/sync.json")
STATE_FILE = os.path.expanduser("~/.config/puglogs/sync-state.json")
CHECKPOINT_FILE = os.path.expanduser("~/.config/puglogs/sync-checkpoint.json")
COSTS_FILE = os.path.expanduser("~/.config/puglogs/sync-costs.json")
# A copy of the user's own synced data. The addon download ships an empty SyncedLogs.lua, so an update
# through CurseForge or Wago replaces the synced one; the app puts it back from here.
BACKUP_FILE = os.path.expanduser("~/.config/puglogs/synced-logs.lua")
AUTO_INTERVALS = (0, 1, 6, 12, 24)
# What "Sync Now" reads again: -1 = everything selected, 0 = only what was never synced, else also
# what was synced more than this many hours ago.
REFRESH_CHOICES = (-1, 0, 24, 72, 168)
HOUR_SHARES = (100, 50, 25)  # percent of the hourly points a sync uses; the rest is for looking players up
PRIORITY_RESERVE = 100  # ordinary API points per hour that priority damage leaves for lookups


def history_file():
    return os.path.join(os.path.dirname(STATE_FILE), "sync-history.json")


def sequence_file():
    """The sync that's being worked through, hour by hour. It's there from the start of a sync until it's
    done or stopped, so the app goes on with it after a restart."""
    return os.path.join(os.path.dirname(STATE_FILE), "sync-sequence.json")


def load_sequence():
    try:
        with open(sequence_file(), encoding="utf-8") as f:
            seq = json.load(f)
        return {**seq, "config": normalize_config(seq["config"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_sequence(seq):
    """None = nothing left to do."""
    path = sequence_file()
    if seq is None:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(seq, f)
    os.replace(path + ".tmp", path)


def usable_per_hour(limit, share, reserve):
    """How many of the hourly points a sync uses."""
    return max(1, min(limit * share / 100, limit - reserve))


def priority_file():
    return os.path.join(os.path.dirname(STATE_FILE), "priority.db")

# Current season dungeons: loaded from PugLogs/Data/Season.lua when present (fallback below).
_FALLBACK_DUNGEONS = [
    {"id": 12993, "name": "Altar of Fangs"},
    {"id": 12825, "name": "Den of Nalorakk"},
    {"id": 61762, "name": "Kings' Rest"},
    {"id": 12813, "name": "Murder Row"},
    {"id": 112521, "name": "Ruby Life Pools"},
    {"id": 61877, "name": "Temple of Sethraliss"},
    {"id": 12859, "name": "The Blinding Vale"},
    {"id": 12923, "name": "Voidscar Arena"},
]


def _load_season_dungeons():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(getattr(sys, "_MEIPASS", ""), "PugLogs", "Data", "Season.lua"),
        os.path.join(os.path.dirname(here), "PugLogs", "Data", "Season.lua"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            try:
                src = open(path, encoding="utf-8").read()
                items = [
                    {"id": int(eid), "name": name}
                    for name, eid in re.findall(r'name\s*=\s*"([^"]+)"\s*,\s*wclEncounterID\s*=\s*(\d+)', src)
                ]
                if items:
                    return items
            except OSError:
                pass
    return list(_FALLBACK_DUNGEONS)


DUNGEONS = _load_season_dungeons()

WCL_CLASS_NAMES = {
    "WARRIOR": "Warrior",
    "PALADIN": "Paladin",
    "HUNTER": "Hunter",
    "ROGUE": "Rogue",
    "PRIEST": "Priest",
    "DEATHKNIGHT": "DeathKnight",
    "SHAMAN": "Shaman",
    "MAGE": "Mage",
    "WARLOCK": "Warlock",
    "MONK": "Monk",
    "DRUID": "Druid",
    "DEMONHUNTER": "DemonHunter",
    "EVOKER": "Evoker",
}

TANK_SPECS = {
    ("WARRIOR", "Protection"),
    ("PALADIN", "Protection"),
    ("DEATHKNIGHT", "Blood"),
    ("MONK", "Brewmaster"),
    ("DRUID", "Guardian"),
    ("DEMONHUNTER", "Vengeance"),
}

HEALER_SPECS = {
    ("PALADIN", "Holy"),
    ("PRIEST", "Discipline"),
    ("PRIEST", "Holy"),
    ("SHAMAN", "Restoration"),
    ("MONK", "Mistweaver"),
    ("DRUID", "Restoration"),
    ("EVOKER", "Preservation"),
}

ROLE_CODES = {"TANK": "T", "HEALER": "H", "DAMAGER": "D"}
ALL_METRICS = ("dps", "hps", "bossdps")
TIMED_MEDALS = {"gold", "silver", "bronze"}
MAX_SCAN_KEY = 28
BATCH_SIZE = 5
DB_RESERVE = 3
SECONDS_PER_POINT = 0.15  # measured: 4,027 points of leaderboard pages took 9 minutes
POINTS_RESERVE = 20


def spec_role(class_file, spec_name):
    if (class_file, spec_name) in TANK_SPECS:
        return "TANK"
    if (class_file, spec_name) in HEALER_SPECS:
        return "HEALER"
    return "DAMAGER"


def all_specs():
    """Every playable spec with its class file, WCL names, display name and role."""
    items = []
    for class_file, specs in payload.SPECS.items():
        for spec in specs:
            items.append({
                "key": f"{class_file}:{spec}",
                "classFile": class_file,
                "className": payload.CLASS_NAMES[class_file],
                "wclClass": WCL_CLASS_NAMES[class_file],
                "spec": spec,
                "wclSpec": spec.replace(" ", ""),
                "role": spec_role(class_file, spec),
            })
    return items


ALL_SPECS = all_specs()
SPEC_BY_KEY = {s["key"]: s for s in ALL_SPECS}


def lua_lower(text):
    """Lua 5.1's string.lower only lowercases ASCII A-Z; match it so non-ASCII names align."""
    return "".join(c.lower() if "A" <= c <= "Z" else c for c in str(text or ""))


def _load_realm_slugs():
    """Loads PugLogs/Data/RealmsEU.lua so localized/Russian EU realms map to the exact same
    English Warcraft Logs slugs WoW's ns.GetRealmSlug() uses (e.g. 'Свежеватель Душ' -> 'soulflayer')."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(getattr(sys, "_MEIPASS", ""), "PugLogs", "Data", "RealmsEU.lua"),
        os.path.join(os.path.dirname(here), "PugLogs", "Data", "RealmsEU.lua"),
    ]
    slugs = {}
    for path in candidates:
        if path and os.path.exists(path):
            try:
                src = open(path, encoding="utf-8").read()
                for k, v in re.findall(r'\["([^"]+)"\]\s*=\s*"([^"]+)"', src):
                    slugs[k] = v
                    slugs[k.lower()] = v
                if slugs:
                    break
            except OSError:
                pass
    return slugs


_REALM_SLUGS = _load_realm_slugs()


def realm_slug(name):
    """Matches tools/gen_realms.py and PugLogs/Data/RealmsEU.lua (including Russian EU realms)."""
    raw = str(name or "")
    key = re.sub(r"[\s\-'’]", "", raw).lower()
    if key in _REALM_SLUGS:
        return _REALM_SLUGS[key]
    s = raw.lower().replace("'", "").replace("\u2019", "").replace("-", "")
    s = "".join(c if c.isalnum() else "-" for c in s)
    return "-".join(p for p in s.split("-") if p)


def default_config():
    return {
        "region": "EU",
        "minKey": 21,
        "maxKey": 28,
        "dungeons": [d["id"] for d in DUNGEONS],
        "specs": [s["key"] for s in ALL_SPECS],
        "metrics": {
            "TANK": ["dps"],
            "HEALER": ["hps"],
            "DAMAGER": ["dps"],
        },
        "maxPages": 20,
        "autoEveryHours": 0,
        "refreshHours": -1,
        "hourShare": 100,
        "priorityKey": 0,  # priority damage for runs at this key level and up; 0 = off
    }


def normalize_config(raw):
    base = default_config()
    if not isinstance(raw, dict):
        return base
    region = str(raw.get("region") or base["region"]).upper()
    if region not in ("EU", "US", "KR", "TW"):
        region = "EU"
    try:
        min_key = max(2, min(28, int(raw.get("minKey", base["minKey"]))))
    except (TypeError, ValueError):
        min_key = base["minKey"]
    try:
        max_key = max(min_key, min(28, int(raw.get("maxKey", base["maxKey"]))))
    except (TypeError, ValueError):
        max_key = max(min_key, base["maxKey"])
    valid_dungeons = {d["id"] for d in DUNGEONS}
    raw_dungeons = raw.get("dungeons")
    if isinstance(raw_dungeons, list):
        dungeons = [int(x) for x in raw_dungeons if isinstance(x, (int, str)) and str(x).isdigit() and int(x) in valid_dungeons]
    else:
        dungeons = list(base["dungeons"])
    raw_specs = raw.get("specs")
    if isinstance(raw_specs, list):
        specs = [s for s in raw_specs if s in SPEC_BY_KEY]
    else:
        specs = list(base["specs"])
    raw_metrics = raw.get("metrics") if isinstance(raw.get("metrics"), dict) else {}
    metrics = {}
    for role in ("TANK", "HEALER", "DAMAGER"):
        chosen = raw_metrics.get(role, base["metrics"][role])
        if not isinstance(chosen, list):
            chosen = base["metrics"][role]
        metrics[role] = [m for m in ALL_METRICS if m in chosen]
    try:
        max_pages = max(1, min(20, int(raw.get("maxPages", base["maxPages"]))))
    except (TypeError, ValueError):
        max_pages = base["maxPages"]
    try:
        auto_hours = int(raw.get("autoEveryHours", base["autoEveryHours"]))
    except (TypeError, ValueError):
        auto_hours = 0
    if auto_hours not in AUTO_INTERVALS:
        auto_hours = 0
    try:
        refresh = int(raw.get("refreshHours", base["refreshHours"]))
    except (TypeError, ValueError):
        refresh = -1
    if refresh not in REFRESH_CHOICES:
        refresh = -1
    share = raw.get("hourShare")
    if share not in HOUR_SHARES:
        share = 100
    try:
        priority_key = int(raw.get("priorityKey", base["priorityKey"]))
    except (TypeError, ValueError):
        priority_key = 0
    if not 2 <= priority_key <= MAX_SCAN_KEY:
        priority_key = 0
    return {
        "region": region,
        "minKey": min_key,
        "maxKey": max_key,
        "dungeons": dungeons,
        "specs": specs,
        "metrics": metrics,
        "maxPages": max_pages,
        "autoEveryHours": auto_hours,
        "refreshHours": refresh,
        "hourShare": share,
        "priorityKey": priority_key,
    }


def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return normalize_config(json.load(f))
    except (OSError, json.JSONDecodeError):
        return default_config()


def save_config(cfg):
    cfg = normalize_config(cfg)
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    return cfg


def load_last_meta():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_last_meta(meta):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)


def config_fingerprint(cfg):
    """Stable key for the parts of a sync config that change what gets fetched."""
    return json.dumps({
        "region": cfg["region"],
        "minKey": cfg["minKey"],
        "maxKey": cfg["maxKey"],
        "dungeons": sorted(cfg["dungeons"]),
        "specs": sorted(cfg["specs"]),
        "metrics": cfg["metrics"],
        "maxPages": cfg["maxPages"],
    }, sort_keys=True)


def _stream_id(dungeon_id, spec_key, metric):
    return f"{dungeon_id}:{spec_key}:{metric}"


def load_checkpoint(cfg):
    """Loads unfinished sync progress if it matches the current config, else None."""
    try:
        with open(CHECKPOINT_FILE, encoding="utf-8") as f:
            cp = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if cp.get("fingerprint") != config_fingerprint(cfg):
        return None
    return cp


def save_checkpoint(cfg, done_streams, collected, points_used=0, refresh_hours=-1, wanted=None, positions=None):
    """positions: {list being read: its bracket}. Saves partial progress so multi-hour scans survive restarts without re-spending points."""
    os.makedirs(os.path.dirname(CHECKPOINT_FILE), exist_ok=True)
    serial = {}
    for d_id, d_map in collected.items():
        rows = []
        for (player_key, role), slot in d_map.items():
            by_key = [[m, k, run] for (m, k), run in slot.get("byKey", {}).items()]
            rows.append([player_key, role, slot["primaryMetric"], slot["metricOrder"], slot["metrics"], by_key])
        if rows:
            serial[str(d_id)] = rows
    tmp = CHECKPOINT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({
            "fingerprint": config_fingerprint(cfg),
            "savedAt": int(time.time()),
            "pointsUsed": points_used,
            "refreshHours": refresh_hours,
            "levels": [[d, spec, keys] for (d, spec), keys in (wanted or {}).items()],
            "doneStreams": sorted(done_streams),
            "positions": positions or {},
            "collected": serial,
        }, f)
    os.replace(tmp, CHECKPOINT_FILE)


def clear_checkpoint():
    try:
        os.remove(CHECKPOINT_FILE)
    except OSError:
        pass


def restore_collected(cfg, cp):
    collected = {d_id: {} for d_id in cfg["dungeons"]}
    unique_players = set()
    for d_str, rows in (cp.get("collected") or {}).items():
        d_id = int(d_str)
        if d_id not in collected:
            continue
        d_map = collected[d_id]
        for player_key, role, primary, order, metrics, by_key in rows:
            unique_players.add(player_key)
            d_map[(player_key, role)] = {
                "primaryMetric": primary,
                "metricOrder": order,
                "metrics": metrics,
                "byKey": {(m, int(k)): run for m, k, run in by_key},
            }
    return collected, unique_players


def role_metrics(cfg, role):
    """Metrics to fetch for a role, primary metric first."""
    wanted = cfg["metrics"].get(role, [])
    order = ["hps", "dps", "bossdps"] if role == "HEALER" else ["dps", "bossdps", "hps"]
    return sorted([m for m in wanted if m in ALL_METRICS], key=order.index)


def load_costs():
    """Real measured pages per (region:dungeon:spec:key) and points-per-page from past syncs."""
    try:
        with open(COSTS_FILE, encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"pointsPerPage": 1.35, "pages": {}}


def save_costs(costs):
    os.makedirs(os.path.dirname(COSTS_FILE), exist_ok=True)
    tmp = COSTS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(costs, f)
    os.replace(tmp, COSTS_FILE)


def estimate_cost(cfg, db_limit_per_hour=None, costs=None, wanted=None):
    """Estimated Warcraft Logs ranking points, using measured costs from past syncs when available.
    wanted: {(dungeon ID, spec key): [key levels]} that this sync would read; None = everything selected."""
    cfg = normalize_config(cfg)
    costs = costs if costs is not None else load_costs()
    pts_per_page = float(costs.get("pointsPerPage") or 1.35)
    measured_pages = costs.get("pages") or {}
    region = cfg["region"]

    # Fallback EU averages per (dungeon, spec, metric) at each key level when not yet measured.
    fallback_pages = {
        10: 16.0, 11: 14.5, 12: 13.0, 13: 11.0, 14: 9.5, 15: 8.0,
        16: 7.0, 17: 6.0, 18: 4.8, 19: 3.8, 20: 3.1,
        21: 2.5, 22: 1.3, 23: 0.7, 24: 0.3, 25: 0.15,
    }

    triples = 0
    total_pages = 0.0
    measured_slots = 0
    total_slots = 0
    upper = min(cfg["maxKey"], 25)
    for d_id in cfg["dungeons"]:
        for spec_key in cfg["specs"]:
            spec = SPEC_BY_KEY.get(spec_key)
            if not spec or (wanted is not None and (d_id, spec_key) not in wanted):
                continue
            m_count = len(role_metrics(cfg, spec["role"]))
            if not m_count:
                continue
            triples += m_count
            for k in range(cfg["minKey"], upper + 1) if wanted is None else wanted[d_id, spec_key]:
                if k > upper:
                    continue
                total_slots += m_count
                ck = f"{region}:{d_id}:{spec_key}:{k}"
                if ck in measured_pages:
                    total_pages += measured_pages[ck] * m_count
                    measured_slots += m_count
                else:
                    total_pages += fallback_pages.get(k, 16.0 if k < 10 else 0.15) * m_count

    est_points = int(round(total_pages * pts_per_page))
    hours = round(est_points / db_limit_per_hour, 1) if db_limit_per_hour and est_points else None
    return {
        "triples": triples,
        "estimatedPoints": est_points,
        "estimatedHours": hours,
        "measured": total_slots > 0 and measured_slots >= total_slots * 0.7,
        "fitsInOneHour": bool(db_limit_per_hour and est_points <= usable_per_hour(db_limit_per_hour, cfg["hourShare"], DB_RESERVE)),
        # How many hours the hourly limit spreads it over.
        "parts": math.ceil(est_points / usable_per_hour(db_limit_per_hour, cfg["hourShare"], DB_RESERVE))
        if db_limit_per_hour else None,
    }


def levels_to_sync(cfg, hist, refresh_hours, empty_dungeons=()):
    """{(dungeon ID, spec key): [key levels]} that a sync has to read; specs with nothing to read are
    left out. A key level counts as synced once every number asked for was read there. When one is
    missing, all of them are read again at that level: a player's line needs them together.
    empty_dungeons: no runs in the addon's file (removed by hand, or another WoW folder), so their
    history doesn't count."""
    oldest = time.time() - refresh_hours * 3600 if refresh_hours > 0 else 0
    wanted = {}
    for d_id in cfg["dungeons"]:
        for spec_key in cfg["specs"]:
            metrics = role_metrics(cfg, SPEC_BY_KEY[spec_key]["role"])
            levels = []
            for key in range(cfg["minKey"], cfg["maxKey"] + 1) if metrics else ():
                at = hist.synced_at(cfg["region"], d_id, spec_key, metrics, key, key)
                if refresh_hours < 0 or not at or at < oldest or d_id in empty_dungeons:
                    levels.append(key)
            if levels:
                wanted[d_id, spec_key] = levels
    return wanted


def load_history():
    """The sync history. The first time, it's filled from the last sync if that one was complete:
    before the history existed, only its date and key range were kept."""
    hist = history.History(history_file())
    if hist.exists:
        return hist
    last, cfg = load_last_meta(), load_config()
    lists = [(d, s, m) for d in cfg["dungeons"] for s in cfg["specs"]
             for m in role_metrics(cfg, SPEC_BY_KEY[s]["role"])]
    if (last.get("complete") and last.get("completedAt") and lists and last.get("totalLists") == len(lists)
            and all(last.get(k) == cfg[k] for k in ("region", "minKey", "maxKey"))):
        for d, s, m in lists:
            hist.mark(cfg["region"], d, s, m, cfg["minKey"], cfg["maxKey"], last["completedAt"])
    return hist  # not saved yet: the next sync does that


def compute_percent(rank_index, total):
    """Bracket percentile (1-100) from 0-based position in a descending DPS/HPS ranking list."""
    if total <= 1:
        return 100
    pct = round(100.0 * (total - 1 - rank_index) / (total - 1))
    return max(1, min(100, int(pct)))


def _better_run(a, b):
    """Whether run a should beat run b as a player's featured run (timed > untimed, higher key, higher %)."""
    if b is None:
        return True
    key_a = (1 if a["timed"] else 0, a["key"], a["percent"], a["amount"])
    key_b = (1 if b["timed"] else 0, b["key"], b["percent"], b["amount"])
    return key_a > key_b


def main_run(bucket):
    """(metric, run) that a player's line shows: the role's main number, or else any number found."""
    metric = bucket["primaryMetric"]
    if bucket["metrics"].get(metric):
        return metric, bucket["metrics"][metric]
    return next(((m, run) for m, run in bucket["metrics"].items() if run), (metric, None))


def _empty(coverage):
    """The dungeons without any runs in the addon's file."""
    return {int(d) for d, c in coverage.items() if not c["runs"]}


def build_dungeon_lines(records_by_player_role):
    """Turns merged per-(player, role) runs into compact pipe-delimited lines for Lua."""
    lines = []
    for (player_key, role), bucket in sorted(records_by_player_role.items()):
        main_metric, main = main_run(bucket)
        if not main:
            continue
        extras = []
        for m in bucket["metricOrder"]:
            if m == main_metric:
                continue
            extra = bucket["metrics"].get(m)
            if extra:
                # Prefer same key level as main if we kept it, else best for that metric.
                same_key = bucket.get("byKey", {}).get((m, main["key"]))
                pick = same_key or extra
                extras.append(f"{m}:{int(round(pick['amount']))}:{pick['percent']}")
        spec_clean = str(main["spec"]).replace("|", "").replace("\n", "")
        parts = [
            player_key,
            ROLE_CODES.get(role, "D"),
            str(main["key"]),
            "1" if main["timed"] else "0",
            str(main["seconds"]),
            str(int(round(main["amount"]))),
            str(main["percent"]),
            spec_clean,
            str(main["runTime"]),
            main_metric,
        ] + extras
        lines.append("|".join(parts))
    return lines


def key_range_label(min_key, max_key):
    if max_key and max_key < MAX_SCAN_KEY:
        return f"+{min_key}" if min_key == max_key else f"+{min_key}-+{max_key}"
    return f"+{min_key}+"


def render_lua(dungeons_data, meta):
    """Produces PugLogs/Data/SyncedLogs.lua using one long string per dungeon (zero constant-limit risk)."""
    synced_at = int(meta.get("syncedAt", time.time()))
    region = str(meta.get("region", "EU")).lower()
    min_key = int(meta.get("minKey", 21))
    max_key = int(meta.get("maxKey", MAX_SCAN_KEY))
    player_count = int(meta.get("playerCount", 0))
    entry_count = int(meta.get("entryCount", 0))
    dungeon_ids = sorted(dungeons_data.keys())

    out = [
        "-- Auto-generated by PugLogs Sync. Do not edit by hand.",
        "local _, ns = ...",
        "",
        "ns.SyncedLogs = {",
        "\tversion = 1,",
        f"\tsyncedAt = {synced_at},",
        f'\tregion = "{region}",',
        f"\tminKey = {min_key},",
        f"\tmaxKey = {max_key},",
        f"\tplayerCount = {player_count},",
        f"\tentryCount = {entry_count},",
        "\tdungeons = {",
    ]
    for enc_id in dungeon_ids:
        lines = dungeons_data[enc_id]
        body = "\n".join(lines)
        # Escape ]=] just in case (never appears in WoW names/numbers).
        body = body.replace("]=]", "] =]")
        out.append(f"\t\t[{enc_id}] = [=[{body}]=],")
    out.append("\t},")
    # What was synced and when: dungeon|spec|lowest key|highest key|Unix time.
    out.append("\thistory = [=[" + "\n".join("|".join(map(str, row)) for row in meta.get("history") or []) + "]=],")
    # The mobs whose damage is in the lines, per dungeon: "12923:252053,252060;12825:...".
    out.append('\tmobs = "' + ";".join(f"{d}:" + ",".join(map(str, priority.mob_ids(d).values())) for d in dungeon_ids) + '",')
    out.append("}")
    return "\n".join(out) + "\n"


def addon_data_path(wow_dir):
    if not wow_dir:
        return None
    return os.path.join(wow_dir, "Interface", "AddOns", "PugLogs", "Data", "SyncedLogs.lua")


_data_lock = threading.RLock()  # a sync writing the data, and the backup copying it


def has_synced_data(path):
    """True for a complete file written by a sync; False for the empty one in the addon download,
    a cut-off one, or none."""
    try:
        with open(path, "rb") as f:
            head = f.read(500)
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 20))
            tail = f.read()
    except OSError:
        return False
    return b"ns.SyncedLogs = {" in head and tail.rstrip().endswith(b"}")


def _copy_whole(source, target):
    """Copies a file so that the target is never half written."""
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = target + ".tmp"
    shutil.copyfile(source, tmp)
    shutil.copystat(source, tmp)  # same time as the original: see keep_synced_data
    os.replace(tmp, target)


def keep_synced_data(wow_dir, log=None):
    """Keeps a copy of the synced data, and puts it back after an addon update emptied it.
    Returns "saved", "restored" or None (nothing to do)."""
    path = addon_data_path(wow_dir)
    # No file at all: the addon isn't installed, or is older than syncing.
    if not path or not os.path.isfile(path):
        return None
    with _data_lock:
        try:
            if has_synced_data(path):
                now = os.stat(path)
                try:
                    kept = os.stat(BACKUP_FILE)
                    if kept.st_size == now.st_size and abs(kept.st_mtime - now.st_mtime) < 3:
                        return None  # already kept (some drives round times to 2 seconds)
                except OSError:
                    pass
                _copy_whole(path, BACKUP_FILE)
                return "saved"
            if not has_synced_data(BACKUP_FILE):
                return None  # never synced
            _copy_whole(BACKUP_FILE, path)
        except OSError:
            return None  # e.g. the addon is being updated right now: tried again in 30 seconds
    if log:
        log("An addon update removed your synced data - PugLogs put it back. In WoW, type /reload.")
    return "restored"


def read_existing_dungeons(wow_dir):
    """Reads existing dungeon blocks from SyncedLogs.lua so partial/incremental syncs merge instead of wiping."""
    path = addon_data_path(wow_dir)
    if not path or not os.path.exists(path):
        return {}
    try:
        src = open(path, encoding="utf-8").read()
    except OSError:
        return {}
    found = {}
    for m in re.finditer(r"\[(\d+)\]\s*=\s*\[=\[(.*?)\]=\],", src, re.S):
        eid = int(m.group(1))
        lines = [ln for ln in m.group(2).splitlines() if ln]
        if lines:
            found[eid] = lines
    return found


_coverage_cache = {"key": None, "value": None}


def dungeon_coverage(wow_dir):
    """Per-dungeon run and spec counts currently stored in SyncedLogs.lua. The window asks every
    1.5 seconds and the file can be 7 MB, so it's only read again after it changed."""
    path = addon_data_path(wow_dir)
    try:
        st = os.stat(path) if path else None
        key = (path, st.st_mtime_ns, st.st_size) if st else None
    except OSError:
        key = None
    if key and _coverage_cache["key"] == key:
        return _coverage_cache["value"]
    out = _count_coverage(read_existing_dungeons(wow_dir))
    _coverage_cache.update(key=key, value=out)
    return out


def _count_coverage(existing):
    out = {}
    for d in DUNGEONS:
        lines = existing.get(d["id"], [])
        specs = set()
        for ln in lines:
            parts = ln.split("|")
            if len(parts) > 7 and parts[7]:
                specs.add(parts[7])
        out[str(d["id"])] = {"runs": len(lines), "specs": len(specs)}
    return out


def merge_dungeon_lines(old, new, done_specs):
    """Adds a sync of some specs to a dungeon's saved lines, one line per player and role.

    done_specs: {"MAGE:Frost": [key levels]} this sync read to the end. Only their saved runs at
    those levels are replaced, so syncing +23 after +21-+22 adds to it. The lines don't hold the
    class, so a name two classes share ("Frost") is only replaced where both were read."""
    done_names = {SPEC_BY_KEY[k]["spec"] for k in done_specs if k in SPEC_BY_KEY}
    replaced = {}
    for spec in ALL_SPECS:
        if spec["spec"] in done_names:
            levels = set(done_specs.get(spec["key"], ()))
            replaced[spec["spec"]] = replaced.get(spec["spec"], levels) & levels

    def parse(line):
        f = line.split("|")
        return (f[0], f[1]), (f[3] == "1", int(f[2])), f[7]

    merged = {}
    for line in new:
        who, run, spec = parse(line)
        merged[who] = (run, spec, line)
    for line in old:
        try:
            who, run, spec = parse(line)
        except (IndexError, ValueError):
            continue  # damaged line
        if run[1] in replaced.get(spec, ()):
            continue
        now = merged.get(who)
        # The same key: the new run, unless its spec is still being read (numbers can be missing).
        if now is None or run > now[0] or (run == now[0] and now[1] not in done_names):
            merged[who] = (run, spec, line)
    return [merged[who][2] for who in sorted(merged)]


def _write_synced_lua(wow_dir, dungeons_data, meta, merge_other_dungeons=True, done_specs=None):
    path = addon_data_path(wow_dir)
    if not path:
        raise RuntimeError("World of Warcraft folder not found")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    merged = {}
    if merge_other_dungeons:
        merged.update(read_existing_dungeons(wow_dir))
    for enc_id, lines in dungeons_data.items():
        if lines:
            if done_specs is not None and merged.get(enc_id):
                lines = merge_dungeon_lines(merged[enc_id], lines, done_specs.get(enc_id, {}))
            merged[enc_id] = lines
    if os.path.exists(priority_file()):
        store = priority.Store(priority_file())
        for enc_id in merged:
            merged[enc_id] = priority.add_to_lines(enc_id, merged[enc_id], store, compute_percent)
    # Recompute totals across all kept + newly synced dungeons.
    players = set()
    total_entries = 0
    for lines in merged.values():
        total_entries += len(lines)
        for ln in lines:
            who = ln.split("|", 1)[0]
            if who:
                players.add(who)
    meta = dict(meta)
    meta["playerCount"] = len(players)
    meta["entryCount"] = total_entries
    if "history" not in meta:
        hist = load_history()
        meta["history"] = [(d, *row) for d in sorted(merged)
                           for row in hist.ranges(str(meta.get("region", "EU")).upper(), d, same_time=True)]
    content = render_lua(merged, meta)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, path)
    return path, len(players), total_entries


def write_synced_lua(wow_dir, dungeons_data, meta, merge_other_dungeons=True, done_specs=None):
    """done_specs: {dungeon ID: {spec read to the end: its key levels}}; the runs of other specs are kept.
    None replaces the whole dungeon."""
    with _data_lock:
        keep_synced_data(wow_dir)  # emptied by an addon update: put it back, so this sync adds to it
        result = _write_synced_lua(wow_dir, dungeons_data, meta, merge_other_dungeons, done_specs)
        keep_synced_data(wow_dir)
        return result


def _build_batch_query(requests_list, region):
    """Combines several characterRankings calls into one GraphQL query."""
    parts = [f"rateLimitData {{ {wcl.RATE_FIELDS} }}", "worldData {"]
    for idx, req in enumerate(requests_list):
        parts.append(
            f'  q{idx}: encounter(id: {req["dungeonId"]}) {{ '
            f'characterRankings(serverRegion: "{region}", metric: {req["metric"]}, '
            f'className: "{req["wclClass"]}", specName: "{req["wclSpec"]}", '
            f'bracket: {req["bracket"]}, page: {req["page"]}) }}'
        )
    parts.append("}")
    return "{\n" + "\n".join(parts) + "\n}"


class Syncer:
    """Runs customizable leaderboard syncs in the background and writes SyncedLogs.lua."""

    def __init__(self, get_client, get_wow_dir, log=None):
        self._get_client = get_client
        self._get_wow_dir = get_wow_dir
        self._log = log or (lambda msg: None)
        self.on_rate = None  # called with Warcraft Logs' point counts each time a sync gets them
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._scheduler = None
        self._manual_stop = False
        self._config = load_config()
        self._history = load_history()
        self._priority_cache = (None, None)
        self._mobs_changed = 0
        self._sequence = None
        self._fails = 0
        last = load_last_meta()
        self._status = {
            "state": "idle",          # idle | running | waiting | done | stopped | error
            "message": "",
            "completed": 0,
            "total": 0,
            "pagesFetched": 0,
            "players": last.get("playerCount", 0),
            "entries": last.get("entryCount", 0),
            "lastSyncedAt": last.get("syncedAt"),
            "lastCompletedAt": last.get("completedAt", last.get("syncedAt")),
            "lastMinKey": last.get("minKey"),
            "lastMaxKey": last.get("maxKey"),
            "lastComplete": last.get("complete", True),
            "lastPointsUsed": last.get("pointsUsed"),
            "retryAt": None,
            "nextAutoAt": None,
            "hasCheckpoint": load_checkpoint(self._config) is not None,
            "rate": {},
            "phase": "",              # rankings | priority
            "points": 0,              # ranking points this sync used so far
            "outputPath": last.get("outputPath", ""),
        }

    def config(self):
        with self._lock:
            return json.loads(json.dumps(self._config))

    def set_config(self, cfg):
        if not self._history.exists and self._history.data:
            self._history.save()  # it was filled from the settings of the last sync, which change now
        saved = save_config(cfg)
        with self._lock:
            if saved.get("autoEveryHours") != self._config.get("autoEveryHours"):
                self._manual_stop = False
            self._config = saved
            self._status["hasCheckpoint"] = load_checkpoint(saved) is not None
        return saved

    def _compute_next_auto(self, cfg, st):
        hours = cfg.get("autoEveryHours") or 0
        if hours <= 0:
            return None
        if st.get("state") in ("running", "waiting"):
            return None
        if st.get("hasCheckpoint") and not self._manual_stop:
            return int(time.time()) + 30
        base = st.get("lastCompletedAt") or st.get("lastSyncedAt") or 0
        return int(base + hours * 3600) if base else int(time.time()) + 30

    def snapshot(self):
        with self._lock:
            cfg = json.loads(json.dumps(self._config))
            st = dict(self._status)
            st["nextAutoAt"] = self._compute_next_auto(cfg, st)
        db_limit = (st.get("rate") or {}).get("databaseLimitPerHour")
        coverage = dungeon_coverage(self._get_wow_dir())
        wanted = levels_to_sync(cfg, self._history, cfg["refreshHours"], _empty(coverage))
        selected = len(cfg["dungeons"]) * len(cfg["specs"])
        return {
            "config": cfg,
            "status": st,
            "sequence": self._sequence_status(st),
            "estimate": self.estimate(cfg, db_limit, coverage),
            "coverage": coverage,
            "history": self._history.overview(cfg["region"], [
                d["id"] for d in DUNGEONS if coverage[str(d["id"])]["runs"]]),
            "toSync": {"specs": len(wanted), "of": selected,
                       "levels": sorted({key for levels in wanted.values() for key in levels})},
            "priority": self._priority_status(cfg, st.get("rate") or {}),
            "dungeons": DUNGEONS,
            "specs": ALL_SPECS,
        }

    def estimate(self, cfg, db_limit=None, coverage=None):
        """What Sync Now would cost with these settings."""
        coverage = coverage or dungeon_coverage(self._get_wow_dir())
        return estimate_cost(cfg, db_limit, wanted=levels_to_sync(
            cfg, self._history, cfg["refreshHours"], _empty(coverage)))

    def _priority_per_hour(self, rate):
        """Runs per hour: the points allow so many, and Warcraft Logs' speed too."""
        return min(3600 / priority.SECONDS_PER_RUN, usable_per_hour(
            rate.get("limitPerHour") or 1000, self._config["hourShare"], PRIORITY_RESERVE) / priority.RUN_COST)

    def _sequence_status(self, st):
        """For the window, while a sync runs: which hour it's in, how many are left, when it's done."""
        if st["state"] not in ("running", "waiting"):
            return None
        rate, total, done = st.get("rate") or {}, st["total"], st["completed"]
        part = (self._sequence or {}).get("part", 1)
        share, points = self._config["hourShare"], None
        if st["phase"] == "priority":
            runs = total - done
            need, seconds = runs * priority.RUN_COST, runs * priority.SECONDS_PER_RUN
            usable = usable_per_hour(rate.get("limitPerHour") or 1000, share, PRIORITY_RESERVE)
            spent = rate.get("pointsSpentThisHour") or 0
        elif st["phase"] == "rankings" and total and rate.get("databaseLimitPerHour"):
            points = (self._sequence or {}).get("points") or 0
            if done >= total / 10:  # what the lists cost so far says more than the estimate
                points = st["points"] * total / done
            points = need = max(0, points - st["points"])
            seconds = need * SECONDS_PER_POINT
            usable = usable_per_hour(rate["databaseLimitPerHour"], share, DB_RESERVE)
            spent = rate.get("databasePointsSpentThisHour") or 0
        else:
            return None
        now = time.time()
        waiting = st["state"] == "waiting" and st["retryAt"]
        room = 0 if waiting else max(0, usable - spent)
        # How many more hourly resets it needs, and the work left after the last one.
        resets = math.ceil(max(0, need - room) / usable)
        if waiting:
            resets = max(1, resets)
        last = (need - room - (resets - 1) * usable) / need if resets and need else 1
        first_reset = st["retryAt"] if waiting else now + (rate.get("pointsResetIn") or 3600)
        done_at = first_reset + (resets - 1) * 3600 + seconds * last if resets else now + seconds
        done_at = max(done_at, now + seconds)  # Warcraft Logs' own speed can be the slower limit
        return {"phase": st["phase"], "part": part, "parts": part + resets,
                "pointsLeft": None if points is None else round(points), "doneAt": int(done_at)}

    def _update_sequence(self, **kwargs):
        if self._sequence and not self._stop.is_set():
            self._sequence.update(kwargs)
            save_sequence(self._sequence)

    def _priority_status(self, cfg, rate):
        """For the window: how many runs still need their priority damage, and about how long that takes."""
        mobs = {str(d["id"]): priority.choices(d["id"]) for d in DUNGEONS}
        mine = {"mobs": mobs, "changed": [int(d) for d in priority.custom()]}
        if not cfg["priorityKey"]:
            return {**mine, "left": None}
        path = addon_data_path(self._get_wow_dir())
        try:
            stamp = os.stat(path).st_mtime_ns if path else None
        except OSError:
            stamp = None
        key = (stamp, cfg["priorityKey"], tuple(cfg["dungeons"]))
        if self._priority_cache[0] != key:
            runs, unknown = self._priority_runs(cfg)
            self._priority_cache = (key, (len(runs), unknown))
        left, unknown = self._priority_cache[1]
        per_hour = self._priority_per_hour(rate)
        return {**mine, "left": left, "unlinked": unknown, "hours": round(left / per_hour, 1)}

    def _priority_runs(self, cfg):
        """[(dungeon ID, code, fight)] still to fetch, the highest keys first, and how many synced
        runs have no link to their log yet."""
        store = priority.Store(priority_file())
        found, unknown = [], 0
        for d_id, lines in read_existing_dungeons(self._get_wow_dir()).items():
            if d_id not in cfg["dungeons"]:
                continue
            runs, no_link = priority.missing_runs(d_id, lines, store, cfg["priorityKey"])
            unknown += no_link
            found += [(-key, d_id, code, fight) for (code, fight), key in runs.items()]
        return [run[1:] for run in sorted(found)], unknown

    def _fill_priority(self, cfg, client, wow_dir):
        """Fetches priority damage for the synced runs, the highest keys first. What was fetched is
        kept at once, so stopping loses nothing. Returns (all fetched, runs fetched now)."""
        store = priority.Store(priority_file())
        runs, _ = self._priority_runs(cfg)
        total, done, written = len(runs), 0, time.time()
        self._set(total=total, completed=0, phase="priority")

        def write():
            meta = dict(load_last_meta())
            write_synced_lua(wow_dir, {}, meta)

        try:
            while runs and not self._stop.is_set():
                level = self._config["priorityKey"]
                if level and level != cfg["priorityKey"]:  # changed in the window meanwhile
                    cfg = {**cfg, "priorityKey": level}
                    runs, _ = self._priority_runs(cfg)
                    total = done + len(runs)
                    self._update_sequence(config=cfg)
                    continue
                self._set(state="running", completed=done, total=total,
                          message=f"Boss and priority damage for +{cfg['priorityKey']} and up: {done:,} of {total:,} runs")
                batch = runs[:priority.RUNS_PER_REQUEST]
                try:
                    rate = priority.fetch(client, store, batch)
                except (wcl.RateLimited, wcl.DatabaseLimit):
                    write()
                    try:
                        rate = client.rate_limit()
                    except wcl.WCLError:
                        rate = {}
                    self._wait_reset(rate.get("pointsResetIn") or 300)
                    continue
                except wcl.WCLError as e:
                    if not self._wait_retry(e):
                        raise
                    continue
                self._fails = 0
                del runs[:len(batch)]
                done += len(batch)
                if rate:
                    self._set(rate=rate)
                limit = rate.get("limitPerHour") or 0
                if runs and limit and (rate.get("pointsSpentThisHour") or 0) >= usable_per_hour(
                        limit, self._config["hourShare"], PRIORITY_RESERVE):
                    write()
                    self._wait_reset(rate.get("pointsResetIn") or 300)
                elif time.time() - written > 600:
                    write()
                    written = time.time()
        finally:
            if done:
                write()
        return not runs, done

    def mobs_changed(self):
        """Other priority mobs were chosen: works the synced numbers out again, without new requests.
        Waits a moment, so that ticking five boxes writes the file once."""
        self._mobs_changed = time.time()

        def later():
            mark = self._mobs_changed
            time.sleep(2)
            wow_dir = self._get_wow_dir()
            if mark != self._mobs_changed or not wow_dir or not os.path.exists(priority_file()):
                return
            while self._status["state"] in ("running", "waiting"):
                time.sleep(2)  # the sync writes the same file
            try:
                write_synced_lua(wow_dir, {}, dict(load_last_meta()))
                self._log("Priority damage worked out again for the mobs you chose. Reload WoW (/reload) to load.")
            except Exception as e:
                self._log(f"Could not update priority damage: {e}")
        threading.Thread(target=later, daemon=True).start()

    def start_scheduler(self):
        """Runs in the background to trigger automatic hourly/daily syncs and resume unfinished passes."""
        with self._lock:
            if self._scheduler and self._scheduler.is_alive():
                return
            self._scheduler = threading.Thread(target=self._scheduler_loop, daemon=True)
            self._scheduler.start()

    def _scheduler_loop(self):
        # Give the app a few seconds to finish starting up before any automatic sync.
        time.sleep(5)
        while True:
            try:
                keep_synced_data(self._get_wow_dir(), self._log)
                cfg = self.config()
                hours = cfg.get("autoEveryHours") or 0
                with self._lock:
                    busy = self._thread is not None and self._thread.is_alive()
                    manual_stop = self._manual_stop
                    last_done = self._status.get("lastCompletedAt") or self._status.get("lastSyncedAt") or 0
                    if not busy and not manual_stop and load_sequence() and self._get_wow_dir():
                        hours, unfinished = 0, True
                    else:
                        unfinished = False
                if unfinished:
                    try:
                        wcl.load_credentials()
                        self._log("Going on with the unfinished sync...")
                        self.start(go_on=True)
                    except wcl.MissingCredentials:
                        pass
                if hours > 0 and not busy and not manual_stop:
                    has_cp = load_checkpoint(cfg) is not None
                    due = has_cp or (time.time() - last_done >= hours * 3600)
                    if due and self._get_wow_dir():
                        try:
                            wcl.load_credentials()
                        except wcl.MissingCredentials:
                            due = False
                    if due:
                        self._log("Starting automatic sync...")
                        # Its interval already says how old the data can get: read everything selected.
                        self.start(resume=True, refresh_hours=-1)
            except Exception:
                pass
            time.sleep(30)

    def start(self, cfg=None, resume=True, only_dungeons=None, refresh_hours=None, priority_only=False, go_on=False):
        """refresh_hours: see REFRESH_CHOICES; None = the window's setting.
        priority_only: no leaderboards, just the priority damage of runs already synced.
        go_on: the unfinished sync of the last time the app ran, with the settings it was started with."""
        if cfg is not None:
            self.set_config(cfg)
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            seq = load_sequence() if go_on else None
            if go_on and not seq:
                return False
            self._stop.clear()
            self._manual_stop = False
            self._fails = 0
            self._status.update({
                "state": "running",
                "message": "Starting sync...",
                "completed": 0,
                "total": 0,
                "pagesFetched": 0,
                "retryAt": None,
                "phase": "",
                "points": 0,
            })
            self._thread = threading.Thread(
                target=self._run_sequence, args=(seq, resume, only_dungeons, refresh_hours, priority_only), daemon=True)
            self._thread.start()
            return True

    def _run_sequence(self, seq, resume, only_dungeons, refresh_hours, priority_only):
        """One sync, however many hours it takes. When the app quits halfway, this thread just ends
        and the file stays: the scheduler goes on with it the next time."""
        try:
            if seq:
                self._sequence = seq
                self._run(refresh_hours=seq.get("refreshHours", -1), priority_only=seq.get("priorityOnly", False), cfg=seq["config"])
                return
            cfg = self.config()
            chosen = cfg["refreshHours"] if refresh_hours is None else refresh_hours
            if only_dungeons:
                valid = {d["id"] for d in DUNGEONS}
                cfg["dungeons"] = [int(d) for d in only_dungeons if int(d) in valid]
            self._sequence = {"config": cfg, "refreshHours": chosen, "priorityOnly": priority_only, "part": 1, "points": 0}
            self._update_sequence()
            self._run(resume, only_dungeons, refresh_hours, priority_only)
        except Exception as e:
            self._set(state="error", message=str(e))
            self._log(f"Sync failed: {e}")
        finally:
            save_sequence(None)
            self._sequence = None

    def stop(self):
        self._stop.set()
        save_sequence(None)  # stopped by hand: not started again by itself
        with self._lock:
            self._manual_stop = True
            if self._status["state"] in ("running", "waiting"):
                self._status["message"] = "Stopping (saving progress)..."

    def _set(self, **kwargs):
        with self._lock:
            self._status.update(kwargs)
        if kwargs.get("rate") and self.on_rate:
            self.on_rate(kwargs["rate"])

    def _wait_reset(self, seconds):
        until = time.time() + max(5, int(seconds)) + 5
        self._set(state="waiting", retryAt=until,
                  message=f"This hour's points are used. The next part starts at {time.strftime('%H:%M', time.localtime(until))}.")
        self._sleep_until(until)
        self._set(retryAt=None)
        self._update_sequence(part=(self._sequence or {}).get("part", 1) + 1)

    def _wait_retry(self, error):
        """Warcraft Logs can't be reached, or gave an error: waits, and says whether to try again.
        A lost connection is tried until it's back; anything else three times."""
        self._fails += 1
        if isinstance(error, wcl.MissingCredentials) or (
                self._fails > 3 and not isinstance(error, wcl.ServiceUnavailable)):
            return False
        until = time.time() + min(900, 30 * 2 ** min(self._fails, 5))
        self._log(f"Sync: {error}. Trying again at {time.strftime('%H:%M', time.localtime(until))}.")
        self._set(state="waiting", retryAt=until,
                  message=f"{error}. Trying again at {time.strftime('%H:%M', time.localtime(until))}.")
        self._sleep_until(until)
        self._set(retryAt=None)
        return True

    def _sleep_until(self, until):
        while time.time() < until and not self._stop.is_set():
            time.sleep(1)

    def _finish_with_priority(self, cfg, client, wow_dir, message):
        """The end of a sync: the priority damage of the synced runs, when that's on."""
        if cfg["priorityKey"]:
            self._update_sequence(priorityOnly=True)  # the leaderboards are done
            try:
                finished, fetched = self._fill_priority(cfg, client, wow_dir)
            except Exception as e:
                self._log(f"Boss and priority damage stopped: {e}")
                self._set(state="error", message=f"{message} Boss and priority damage stopped: {e}".strip())
                return
            left, unlinked = self._priority_runs({**cfg, "priorityKey": self._config["priorityKey"] or cfg["priorityKey"]})
            if not finished:
                self._set(state="stopped", message=f"{message} Boss and priority damage paused - {len(left):,} runs left.".strip())
                return
            if fetched:
                message = f"{message} Boss and priority damage added for {fetched:,} runs. Reload WoW (/reload) to load.".strip()
            message = message or "Boss and priority damage is up to date."
            if unlinked:
                message += f" {unlinked:,} runs were synced before PugLogs kept the link to their log: sync them once more."
        self._set(state="done", message=message)

    def _run(self, resume=True, only_dungeons=None, refresh_hours=None, priority_only=False, cfg=None):
        cfg = cfg or self.config()
        chosen = refresh_hours is None  # started from the window, with its setting
        if chosen:
            refresh_hours = cfg["refreshHours"]
        if only_dungeons:
            valid = {d["id"] for d in DUNGEONS}
            cfg["dungeons"] = [int(d) for d in only_dungeons if int(d) in valid]
            resume = False
        wow_dir = self._get_wow_dir()
        if not wow_dir:
            self._set(state="error", message="World of Warcraft folder not found.")
            return
        try:
            client = self._get_client()
        except Exception as e:
            self._set(state="error", message=f"Warcraft Logs API key needed: {e}")
            return

        if priority_only:
            self._finish_with_priority(cfg, client, wow_dir, "")
            return

        cp = load_checkpoint(cfg) if resume else None
        if cp and chosen and cp.get("refreshHours", -1) != refresh_hours:
            cp = None  # another choice than the paused sync; what that one finished is in the history
        if cp:
            refresh_hours = cp.get("refreshHours", -1)  # finish the sync that was paused, as it was started
        if cp and cp.get("levels"):
            wanted = {(d, spec): keys for d, spec, keys in cp["levels"]}
        else:
            wanted = levels_to_sync(cfg, self._history, refresh_hours, _empty(dungeon_coverage(wow_dir)))

        # Build the list of (dungeon, spec, metric) streams to scan from minKey upward.
        all_streams = []
        dungeon_names = {d["id"]: d["name"] for d in DUNGEONS}
        for dungeon_id in cfg["dungeons"]:
            for spec_key in cfg["specs"]:
                spec = SPEC_BY_KEY.get(spec_key)
                if not spec or (dungeon_id, spec_key) not in wanted:
                    continue
                m_order = role_metrics(cfg, spec["role"])
                for metric in m_order:
                    all_streams.append({
                        "streamId": _stream_id(dungeon_id, spec_key, metric),
                        "dungeonId": dungeon_id,
                        "dungeonName": dungeon_names.get(dungeon_id, str(dungeon_id)),
                        "spec": spec,
                        "metric": metric,
                        "metricOrder": m_order,
                        "keys": wanted[dungeon_id, spec_key],
                    })

        if not all_streams and refresh_hours >= 0 and any(
                role_metrics(cfg, SPEC_BY_KEY[k]["role"]) for k in cfg["specs"]) and cfg["dungeons"]:
            clear_checkpoint()
            self._set(completed=0, total=0, hasCheckpoint=False)
            self._finish_with_priority(cfg, client, wow_dir,
                                       "Everything selected is already synced. Nothing was read again.")
            return
        if not all_streams:
            self._set(state="error", message="Nothing selected to sync — pick at least one dungeon, spec and metric.")
            return

        if cp:
            done_streams = set(cp.get("doneStreams") or [])
            collected, unique_players = restore_collected(cfg, cp)
            streams = [s for s in all_streams if s["streamId"] not in done_streams]
            completed = len(all_streams) - len(streams)
            self._log(f"Resuming sync from checkpoint: {completed}/{len(all_streams)} lists done, {len(unique_players)} players")
        else:
            clear_checkpoint()
            done_streams = set()
            collected = {d_id: {} for d_id in cfg["dungeons"]}
            unique_players = set()
            streams = all_streams
            completed = 0
            self._log(f"Sync started: {len(all_streams)} lists in {len({s['dungeonId'] for s in all_streams})} dungeons, "
                      f"keys {key_range_label(cfg['minKey'], cfg['maxKey'])}")

        range_text = key_range_label(cfg["minKey"], cfg["maxKey"])
        # What's left to read, plus what a paused sync used before.
        used = float(cp.get("pointsUsed") or 0) if cp else 0
        self._update_sequence(points=used + (1 - completed / len(all_streams)) * estimate_cost(cfg, wanted=wanted)["estimatedPoints"])
        self._set(total=len(all_streams), completed=completed, pagesFetched=0, phase="rankings", points=used,
                  players=len(unique_players), hasCheckpoint=bool(cp),
                  message=f"Syncing {len(all_streams)} dungeon/spec lists (keys {range_text})...")

        pages_fetched = 0
        points_used = used
        last_db_spent = None
        costs = load_costs()
        cost_pages = costs.setdefault("pages", {})

        def flush_to_disk(finished=False):
            if pages_fetched >= 5 and points_used > 0:
                costs["pointsPerPage"] = round(points_used / pages_fetched, 3)
            save_costs(costs)
            dungeons_lines = {}
            total_entries = 0
            for d_id, bucket_map in collected.items():
                lines = build_dungeon_lines(bucket_map)
                if lines:
                    dungeons_lines[d_id] = lines
                    total_entries += len(lines)
            now = int(time.time())
            prev = load_last_meta()
            meta = {
                "syncedAt": now,
                "completedAt": now if finished else prev.get("completedAt"),
                "complete": finished,
                "completedLists": completed,
                "totalLists": len(all_streams),
                "pointsUsed": points_used,
                "region": cfg["region"],
                "minKey": cfg["minKey"],
                "maxKey": cfg["maxKey"],
                "playerCount": len(unique_players),
                "entryCount": total_entries,
            }
            done_specs = {}
            for d_id in collected:
                unread = {s["spec"]["key"] for s in all_streams
                          if s["dungeonId"] == d_id and s["streamId"] not in done_streams}
                done_specs[d_id] = {s["spec"]["key"]: s["keys"] for s in all_streams
                                    if s["dungeonId"] == d_id and s["spec"]["key"] not in unread}
            # The history and the links to the logs first: both go into the file too.
            for s in just_done:
                for key in s["keys"]:
                    self._history.mark(cfg["region"], s["dungeonId"], s["spec"]["key"], s["metric"], key, key, s["at"])
            just_done.clear()
            self._history.save()
            shown = [(d_id, player_key, ROLE_CODES[role], run["runTime"], run["specKey"], run["code"], run["fight"])
                     for d_id, bucket_map in collected.items() for (player_key, role), slot in bucket_map.items()
                     for run in [main_run(slot)[1]] if run and run.get("code") and run.get("fight") is not None]
            if shown:
                priority.Store(priority_file()).add_shown(shown)
            path, merged_players, merged_entries = write_synced_lua(
                wow_dir, dungeons_lines, meta, done_specs=done_specs)
            meta["playerCount"] = merged_players
            meta["entryCount"] = merged_entries
            meta["outputPath"] = path
            save_last_meta(meta)
            if finished:
                clear_checkpoint()
            else:
                save_checkpoint(cfg, done_streams, collected, points_used, refresh_hours, wanted,
                                {item["streamId"]: item["bracket"] for item in active})
            self._set(players=merged_players, entries=merged_entries,
                      lastSyncedAt=meta["syncedAt"],
                      lastCompletedAt=meta["completedAt"],
                      lastComplete=finished,
                      lastPointsUsed=points_used,
                      lastMinKey=meta["minKey"], lastMaxKey=meta["maxKey"], outputPath=path,
                      hasCheckpoint=not finished)
            return path, merged_entries

        # Active streams being scanned in small batches so requests stay fast.
        # A key level is bracket + 1. Each stream goes through its own key levels, lowest first,
        # until a bracket returns 0 rankings.
        active = []
        just_done = []  # lists read to the end since the last write, with the time
        pending_iter = iter(streams)
        positions = (cp or {}).get("positions") or {}  # where a paused sync was in the lists it was reading
        written = time.time()

        def refill_active():
            while len(active) < BATCH_SIZE:
                try:
                    s = next(pending_iter)
                except StopIteration:
                    break
                active.append({
                    **s,
                    "bracket": positions[s["streamId"]] if positions.get(s["streamId"], -1) + 1 in s["keys"] else s["keys"][0] - 1,
                    "page": 1,
                    "bracketRuns": [],
                })

        def finish_bracket(item):
            runs = item["bracketRuns"]
            total = len(runs)
            if total == 0:
                return
            d_map = collected[item["dungeonId"]]
            role = item["spec"]["role"]
            metric = item["metric"]
            m_order = item["metricOrder"]
            for idx, r in enumerate(runs):
                name = r.get("name")
                srv = (r.get("server") or {}).get("name")
                if not name or not srv:
                    continue
                key_level = int(r.get("hardModeLevel") or (item["bracket"] + 1))
                if key_level < cfg["minKey"] or key_level > cfg["maxKey"]:
                    continue
                player_key = f"{lua_lower(name)}-{realm_slug(srv)}"
                unique_players.add(player_key)
                pct = compute_percent(idx, total)
                run_obj = {
                    "key": key_level,
                    "timed": str(r.get("medal") or "").lower() in TIMED_MEDALS,
                    "seconds": int(round((r.get("duration") or 0) / 1000)),
                    "amount": float(r.get("amount") or 0),
                    "percent": pct,
                    "spec": item["spec"]["spec"],
                    "specKey": item["spec"]["key"],
                    "code": (r.get("report") or {}).get("code"),
                    "fight": (r.get("report") or {}).get("fightID"),
                    "runTime": int(round((r.get("startTime") or 0) / 1000)),
                }
                slot = d_map.setdefault((player_key, role), {
                    "primaryMetric": m_order[0],
                    "metricOrder": m_order,
                    "metrics": {},
                    "byKey": {},
                })
                if _better_run(run_obj, slot["metrics"].get(metric)):
                    slot["metrics"][metric] = run_obj
                if _better_run(run_obj, slot["byKey"].get((metric, key_level))):
                    slot["byKey"][(metric, key_level)] = run_obj

        try:
            refill_active()
            while active and not self._stop.is_set():
                reqs = [{
                    "dungeonId": item["dungeonId"],
                    "metric": item["metric"],
                    "wclClass": item["spec"]["wclClass"],
                    "wclSpec": item["spec"]["wclSpec"],
                    "bracket": item["bracket"],
                    "page": item["page"],
                } for item in active]
                query = _build_batch_query(reqs, cfg["region"])
                try:
                    data = client.query(query)
                except (wcl.DatabaseLimit, wcl.RateLimited):
                    if unique_players:
                        flush_to_disk()
                    try:
                        rate = client.rate_limit()
                        self._set(rate=rate)
                        reset_in = rate.get("pointsResetIn") or 300
                    except Exception:
                        reset_in = 300
                    self._wait_reset(reset_in)
                    continue
                except wcl.WCLError as e:
                    if unique_players:
                        flush_to_disk()
                    if self._wait_retry(e):
                        continue
                    self._set(state="error", message=str(e))
                    self._log(f"Sync error: {e}")
                    return

                self._fails = 0
                rate = data.get("rateLimitData") or {}
                world = data.get("worldData") or {}
                pages_fetched += len(active)
                cur_db = rate.get("databasePointsSpentThisHour")
                if cur_db is not None:
                    if last_db_spent is not None and cur_db >= last_db_spent:
                        points_used += (cur_db - last_db_spent)
                    elif last_db_spent is not None and cur_db < last_db_spent:
                        points_used += cur_db  # hourly meter reset mid-sync
                    last_db_spent = cur_db

                next_active = []
                for idx, item in enumerate(active):
                    cr = (world.get(f"q{idx}") or {}).get("characterRankings") or {}
                    rankings = cr.get("rankings") or []
                    has_more = bool(cr.get("hasMorePages"))
                    item["bracketRuns"].extend(rankings)

                    if rankings and has_more and item["page"] < cfg["maxPages"]:
                        item["page"] += 1
                        next_active.append(item)
                    else:
                        # Record exact pages fetched for this (region, dungeon, spec, key) for future estimates.
                        key_lvl = item["bracket"] + 1
                        ck = f"{cfg['region']}:{item['dungeonId']}:{item['spec']['key']}:{key_lvl}"
                        cost_pages[ck] = item["page"]
                        finish_bracket(item)
                        later = [key for key in item["keys"] if key > key_lvl]
                        if not rankings or not later:
                            # This stream reached its last key level or the top key level with logged runs.
                            done_streams.add(item["streamId"])
                            just_done.append({**{k: item[k] for k in ("dungeonId", "spec", "metric", "keys")}, "at": time.time()})
                            completed += 1
                        else:
                            item["bracket"] = later[0] - 1
                            item["page"] = 1
                            item["bracketRuns"] = []
                            next_active.append(item)

                active = next_active
                refill_active()

                sample = active[0] if active else None
                detail = f"{sample['dungeonName']} · {sample['spec']['spec']} +{sample['bracket'] + 1}" if sample else "Saving..."
                self._set(
                    state="running",
                    completed=completed,
                    pagesFetched=pages_fetched,
                    players=len(unique_players),
                    points=points_used,
                    rate=rate,
                    message=f"{detail} ({completed}/{len(all_streams)} lists, {len(unique_players):,} players)",
                )

                # Pause proactively before hitting the hourly cap so we save partial results cleanly.
                db_limit = rate.get("databaseLimitPerHour") or 0
                db_spent = rate.get("databasePointsSpentThisHour") or 0
                pt_limit = rate.get("limitPerHour") or 0
                pt_spent = rate.get("pointsSpentThisHour") or 0
                share = self._config["hourShare"]
                if active and ((db_limit and db_spent >= usable_per_hour(db_limit, share, DB_RESERVE))
                               or (pt_limit and pt_spent >= usable_per_hour(pt_limit, share, POINTS_RESERVE))):
                    if unique_players or done_streams:
                        flush_to_disk(finished=False)
                        written = time.time()
                    self._wait_reset(rate.get("pointsResetIn") or 300)
                elif active and time.time() - written > 180:  # quitting the app loses three minutes at most
                    flush_to_disk(finished=False)
                    written = time.time()

            finished = not self._stop.is_set()
            path, total_entries = flush_to_disk(finished=finished)
            if not finished:
                self._set(state="stopped",
                          message=f"Paused — saved {len(unique_players):,} players ({completed}/{len(all_streams)} lists). Click Resume Sync to go on.")
                self._log(f"Sync paused: saved {len(unique_players)} players ({completed}/{len(all_streams)} lists) to {path}")
            else:
                pts = f", {int(round(points_used)):,} points" if points_used else ""
                self._log(f"Sync done: {len(unique_players)} players ({total_entries} runs) -> {path}")
                self._set(completed=len(all_streams))
                self._finish_with_priority(cfg, client, wow_dir,
                    f"Synced {len(unique_players):,} players ({total_entries:,} runs, keys {range_text}{pts}). Reload WoW (/reload) to load.")
        except Exception as e:
            self._set(state="error", message=str(e))
            self._log(f"Sync failed: {e}")


def main():
    parser = argparse.ArgumentParser(description="Sync Warcraft Logs Mythic+ leaderboards into PugLogs.")
    parser.add_argument("--min-key", type=int, help="Minimum key level (e.g. 21)")
    parser.add_argument("--region", choices=["EU", "US", "KR", "TW"], help="Region")
    parser.add_argument("--wow-dir", help="Path to World of Warcraft _retail_ folder")
    args = parser.parse_args()

    cfg = load_config()
    if args.min_key is not None:
        cfg["minKey"] = args.min_key
    if args.region is not None:
        cfg["region"] = args.region
    cfg = save_config(cfg)

    wdir = args.wow_dir or wowdir.find(wcl.read_config().get("WOW_DIR"))
    syncer = Syncer(lambda: wcl.Client(), lambda: wdir, log=print)
    syncer.start(cfg)
    while syncer.snapshot()["status"]["state"] in ("running", "waiting"):
        st = syncer.snapshot()["status"]
        print(f"\r{st['message']:<80}", end="", flush=True)
        time.sleep(1)
    print()
    st = syncer.snapshot()["status"]
    print(st["message"])
    if st["state"] == "error":
        sys.exit(1)


if __name__ == "__main__":
    main()
