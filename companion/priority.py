"""Boss-fight DPS and priority damage: a player's damage to each enemy of a run.

Warcraft Logs' own "Boss DPS" divides boss damage by the time of the whole run, trash included, and
leaves out bosses it doesn't mark as such (Galvazzt). Its "damage to priority targets" ranking (wDPS)
doesn't exist for Mythic+. So this asks for the run's damage table per enemy, with the boss fight times.

One request holds everything: every enemy lists its damage by player, and a group is five players.
It costs about 3 ordinary API points per run and no ranking (database) points. All enemies are kept,
so choosing other priority mobs needs no new request. A finished run never changes: it is asked for once.

Priority mobs: the trash worth BIG_FORCES or more enemy forces (mobs.py), unless the player chose
their own for a dungeon. No bosses: those have their own number.
"""
import json
import os
import sqlite3
import threading
import zlib

import wcl
from mobs import MOBS

BIG_FORCES = 20
NOT_PRIORITY = {"Ascendant Serpent"}  # big, but left out on purpose

BOSSES = {  # NPC IDs, without the adds of the fight
    12993: (259445, 259446, 262398, 270417, 259447),    # Altar of Fangs (two are Uncoiled Writhe)
    12825: (241812, 244100, 246404),                    # Den of Nalorakk
    61762: (135322, 134993, 269810, 269808, 269811, 136160, 136976, 136984),  # Kings' Rest
    12813: (234649, 234647, 234648, 234660, 234763),    # Murder Row
    112521: (188252, 189232, 190485, 190484),           # Ruby Life Pools
    61877: (262822, 262530, 133384, 263658),            # Temple of Sethraliss
    12859: (243028, 243030, 243029, 244887, 245912, 247676),  # The Blinding Vale
    12923: (238887, 239008, 239167),                    # Voidscar Arena
}
NO_BOSS_DAMAGE = {2127}  # boss fights without a boss to attack (Avatar of Sethraliss is healed): not counted

RUN_COST = 2.8       # measured over 132 runs: ordinary API points per run
RUNS_PER_REQUEST = 10
SECONDS_PER_RUN = 1.1  # measured, in requests of 10

_custom = {}  # {dungeon ID: [names]}: the player's own lists


def default_names(dungeon_id):
    return sorted({name for name, forces in MOBS.get(dungeon_id, {}).values()
                   if forces >= BIG_FORCES and name not in NOT_PRIORITY})


def set_custom(lists):
    """The player's own priority mobs: {dungeon ID: [names]}. Dungeons left out use PugLogs' list."""
    _custom.clear()
    for dungeon_id, names in (lists or {}).items():
        dungeon_id = int(dungeon_id)  # JSON keys are text
        known = {name for name, _ in MOBS.get(dungeon_id, {}).values()}
        chosen = sorted(known & set(names))
        if known and chosen != default_names(dungeon_id):
            _custom[dungeon_id] = chosen
    return custom()


def custom():
    return {str(d): list(names) for d, names in _custom.items()}


def target_ids(dungeon_id):
    names = set(_custom.get(dungeon_id, default_names(dungeon_id)))
    return {i for i, (name, _) in MOBS.get(dungeon_id, {}).items() if name in names}


def mob_ids(dungeon_id):
    """{name: NPC ID} of the chosen mobs. A mob with several IDs goes by its lowest one, the same as in
    the addon's Data/Mobs.lua (see tools/update_mobs.py)."""
    names, out = set(_custom.get(dungeon_id, default_names(dungeon_id))), {}
    for i, (name, _) in sorted(MOBS.get(dungeon_id, {}).items()):
        if name in names:
            out.setdefault(name, i)
    return dict(sorted(out.items()))


def mob_damage(dungeon_id, run, name):
    """{NPC ID: this player's total damage} for the chosen mobs that were fought in this run, or None."""
    everyone = (run or {}).get("damage") or {}
    if lower(name) not in everyone:
        return None
    ids, known = mob_ids(dungeon_id), MOBS.get(dungeon_id, {})
    out = {}
    for player, enemies in everyone.items():
        for npc, total in enemies.items():
            i = ids.get(known.get(int(npc), ("",))[0])
            if i:
                out[i] = out.get(i, 0) + (total if player == lower(name) else 0)
    return out


def choices(dungeon_id):
    """For the window: every enemy of a dungeon that can be chosen, by name."""
    on, forces = set(_custom.get(dungeon_id, default_names(dungeon_id))), {}
    for name, count in MOBS.get(dungeon_id, {}).values():
        forces[name] = max(count, forces.get(name, 0))
    return [{"name": n, "forces": c, "on": n in on} for n, c in sorted(forces.items(), key=lambda m: m[0].lower())]


def lower(text):
    """Lowercases A-Z only, like the names in the synced data (see sync.lua_lower)."""
    return "".join(c.lower() if "A" <= c <= "Z" else c for c in str(text or ""))


def query(runs):
    """One request for several runs: [(dungeon ID, report code, fight ID)]."""
    parts = [f'r{i}: report(code: "{code}") {{ fights(fightIDs: [{int(fight)}]) {{ dungeonPulls {{ encounterID startTime endTime }} }} '
             f'table(fightIDs: [{int(fight)}], dataType: DamageDone, viewBy: Target) }}'
             for i, (_, code, fight) in enumerate(runs)]
    return "{ rateLimitData { %s } reportData { %s } }" % (wcl.RATE_FIELDS, "\n".join(parts))


def read_report(report):
    """One run's answer: {"bossSeconds": 714.2, "damage": {player name: {NPC ID: total}}}. Two players
    with the same name (from different realms) can't be told apart, so neither gets a number."""
    damage, twice = {}, set()
    for enemy in (((report or {}).get("table") or {}).get("data") or {}).get("entries") or []:
        seen = set()
        for source in enemy.get("sources") or []:
            name, npc = lower(source.get("name")), int(enemy.get("guid") or 0)
            if name in seen:
                twice.add(name)
            seen.add(name)
            mine = damage.setdefault(name, {})
            mine[npc] = mine.get(npc, 0) + int(source.get("total") or 0)
    pulls = [p for f in (report or {}).get("fights") or [] for p in (f or {}).get("dungeonPulls") or []]
    return {"bossSeconds": round(sum(p["endTime"] - p["startTime"] for p in pulls
                                     if p.get("encounterID") and p["encounterID"] not in NO_BOSS_DAMAGE) / 1000, 1),
            "damage": {name: d for name, d in damage.items() if name not in twice}}


def numbers(dungeon_id, run, name, seconds):
    """(boss-fight DPS, priority DPS) of a player in one run; None for a number we don't have.
    Boss DPS is per second of boss fight, priority DPS per second of the whole run."""
    mine = ((run or {}).get("damage") or {}).get(lower(name))
    if mine is None:
        return None, None
    mine = {int(npc): total for npc, total in mine.items()}
    boss_seconds, targets = run.get("bossSeconds") or 0, target_ids(dungeon_id)
    return (sum(mine.get(n, 0) for n in BOSSES.get(dungeon_id, ())) / boss_seconds if boss_seconds > 0 else None,
            sum(t for n, t in mine.items() if n in targets) / seconds if targets and seconds > 0 else None)


class Store:
    """The runs already fetched, and which run each synced player's line shows."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with self._open() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS fetched (code TEXT, fight INTEGER, data BLOB, PRIMARY KEY (code, fight)) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS shown (dungeon INTEGER, who TEXT, role TEXT, at INTEGER, spec TEXT,
                    code TEXT, fight INTEGER, PRIMARY KEY (dungeon, who, role, at)) WITHOUT ROWID;
            """)

    def _open(self):
        return _Connection(self.path, self._lock)

    def add_shown(self, rows):
        """rows: (dungeon ID, "name-realm", role letter, run time, spec key, report code, fight ID)."""
        with self._open() as db:
            db.executemany("INSERT OR REPLACE INTO shown VALUES (?, ?, ?, ?, ?, ?, ?)", rows)

    def shown(self, dungeon_id):
        """{(who, role letter, run time): (spec key, code, fight, fetched)}"""
        with self._open() as db:
            rows = db.execute("""SELECT s.who, s.role, s.at, s.spec, s.code, s.fight, f.code IS NOT NULL
                FROM shown s LEFT JOIN fetched f ON f.code = s.code AND f.fight = s.fight
                WHERE s.dungeon = ?""", (dungeon_id,)).fetchall()
        return {(who, role, at): (spec, code, fight, bool(done)) for who, role, at, spec, code, fight, done in rows}

    def add_run(self, code, fight, run):
        data = zlib.compress(json.dumps(run, separators=(",", ":")).encode())
        with self._open() as db:
            db.execute("INSERT OR REPLACE INTO fetched VALUES (?, ?, ?)", (code, fight, data))

    def run(self, code, fight):
        """What read_report gave for this run, or None if it wasn't fetched yet."""
        with self._open() as db:
            row = db.execute("SELECT data FROM fetched WHERE code = ? AND fight = ?", (code, fight)).fetchone()
        return json.loads(zlib.decompress(row[0])) if row else None

    def runs(self, dungeon_id):
        """{(code, fight): run} for every fetched run that a synced line of this dungeon shows."""
        with self._open() as db:
            rows = db.execute("""SELECT code, fight, data FROM fetched WHERE (code, fight) IN
                (SELECT code, fight FROM shown WHERE dungeon = ?)""", (dungeon_id,)).fetchall()
        return {(code, fight): json.loads(zlib.decompress(data)) for code, fight, data in rows}


class _Connection:
    """One short use of the database: opened, committed and closed, one thread at a time."""
    def __init__(self, path, lock):
        self._path, self._lock = path, lock

    def __enter__(self):
        self._lock.acquire()
        try:
            self._db = sqlite3.connect(self._path, timeout=30)
        except BaseException:
            self._lock.release()
            raise
        return self._db

    def __exit__(self, kind, *_):
        try:
            if kind is None:
                self._db.commit()
            self._db.close()
        finally:
            self._lock.release()


def fetch(client, store, runs):
    """Fetches these runs and keeps them. Returns the rate-limit meters. A run that Warcraft Logs
    refuses by itself (made private or deleted since) is kept as "no numbers", so it isn't asked again."""
    try:
        data = client.query(query(runs))
    except (wcl.DatabaseLimit, wcl.RateLimited, wcl.ServiceUnavailable):
        raise
    except wcl.WCLError as e:
        if not str(e).startswith("[") or "limit" in str(e).lower():
            raise  # not an answer about these reports (e.g. the API key was refused)
        if len(runs) == 1:
            store.add_run(runs[0][1], runs[0][2], {})
            return {}
        rate = {}
        for run in runs:
            rate = fetch(client, store, [run]) or rate
        return rate
    reports = data.get("reportData") or {}
    for i, (_, code, fight) in enumerate(runs):
        store.add_run(code, fight, read_report(reports.get(f"r{i}")))
    return data.get("rateLimitData") or {}


def _ranks(groups, percentile):
    """{group: {amount: percentile}}, for groups where most runs were fetched. None = not fetched,
    False = fetched, but there was nothing to damage."""
    ranks = {}
    for group, amounts in groups.items():
        fetched = [a for a in amounts if a is not None]
        have = sorted((a for a in fetched if a is not False), reverse=True)
        if len(have) >= 5 and len(fetched) >= 0.8 * len(amounts):
            ranks[group] = {a: percentile(i, len(have)) for i, a in reversed(list(enumerate(have)))}
    return ranks


def add_to_lines(dungeon_id, lines, store, percentile):
    """Puts the numbers we have into a dungeon's synced lines: "prio:142000:88" as their 13th field,
    "boss:202000:91" as their 14th and "mobs:252053=18512:91,..." (total damage to each chosen mob, in
    thousands) as their 15th. Older addons read fewer. The percentiles compare with the same spec, key
    level and role, and are left out until most of those runs were fetched."""
    shown = store.shown(dungeon_id)
    if not shown:
        return lines
    runs, ids = store.runs(dungeon_id), mob_ids(dungeon_id).values()
    rows, groups = [], {}
    for line in lines:
        f = line.split("|")
        try:
            known, seconds = shown.get((f[0], f[1], int(f[8]))), int(f[4])
        except (IndexError, ValueError):
            known = None
        if not known:
            rows.append((f, None, {}))
            continue
        run, name = runs.get((known[1], known[2])), f[0].split("-", 1)[0]
        mine = dict(zip(("boss", "prio"), numbers(dungeon_id, run, name, seconds)))
        mobs = mob_damage(dungeon_id, run, name)
        mine.update({i: None if mobs is None else mobs.get(i, False) for i in ids})
        group = (known[0], f[1], f[2])
        rows.append((f, group, mine))
        for what, amount in mine.items():
            groups.setdefault((what, group), []).append(amount)
    ranks = _ranks(groups, percentile)
    out = []
    for f, group, mine in rows:
        if group:
            def rank(what):
                return ranks.get((what, group), {}).get(mine[what], "")
            f = f[:12]  # without the numbers of an earlier list of mobs
            mobs = ",".join(f"{i}={round(mine[i] / 1000)}:{rank(i)}" for i in ids if mine[i])
            extra = [f"{what}:{round(mine[what])}:{rank(what)}" if mine[what] is not None else "" for what in ("prio", "boss")]
            extra.append("mobs:" + mobs if mobs else "")
            while extra and not extra[-1]:
                extra.pop()
            if extra:
                f += [""] * (12 - len(f)) + extra
        out.append("|".join(f))
    return out


def missing_runs(dungeon_id, lines, store, min_key):
    """The runs behind these synced lines that still need fetching: {(code, fight): key level}.
    Second value: lines from before PugLogs kept the link to their log (they need a sync first)."""
    if dungeon_id not in BOSSES:
        return {}, 0
    shown, runs, unknown = store.shown(dungeon_id), {}, 0
    for line in lines:
        f = line.split("|")
        try:
            key, at = int(f[2]), int(f[8])
        except (IndexError, ValueError):
            continue
        if key < min_key:
            continue
        known = shown.get((f[0], f[1], at))
        if not known:
            unknown += 1
        elif not known[3]:
            runs[known[1], known[2]] = key
    return runs, unknown
