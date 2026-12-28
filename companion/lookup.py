"""Looks up applicants on Warcraft Logs: their best run in the listed dungeon.

Each new player costs one request: ~1.3 API points per number fetched (DPS, HPS, Boss DPS =
damage to bosses). Which numbers each role gets is a setting (by default healers HPS, everyone
else DPS). Dungeons also fetch the
score list: DPS and HPS rankings only hold logged runs, the score list has every run.
Warcraft Logs has two hourly meters: all points (e.g. 1000) and database points (e.g. 250), the
part spent on rankings. Rankings are refused once database points run out, so that's the one that
limits lookups. Every lookup reads both meters in the same request (free); in between, spending is
counted locally.
"""
import json
import os
import re
import sqlite3
import threading
import time

import payload
import priority
import wcl

CACHE_FILE = os.path.expanduser("~/.config/puglogs/cache.json")
PLAYER_TTL = 24 * 60 * 60  # re-fetch a player's run list after this long ("Keep lookups for" setting)


def set_keep_days(days):
    global PLAYER_TTL
    PLAYER_TTL = max(1, int(days)) * 24 * 60 * 60
RATE_CHECK_EVERY = 600    # seconds between checks of the remaining points (each check costs 1)
POINTS_RESERVE = 15       # leave this much of the hourly limit unused
DB_RESERVE = 2            # and this much of the database points
LOOKUP_COST = 1.1         # measured: ~1 point per player lookup
RAID_COST = 5.0           # measured: ~5 points per player and number for a whole raid
# Database points per ranking; replaced by what Warcraft Logs reports for each lookup.
DB_COST = {"dungeon": 1.0, "raid": 5.0}
TIMED_MEDALS = {"gold", "silver", "bronze"}
CACHE_VERSION = 3         # bump when the stored run data changes meaning
SCORE = "playerscore"     # the ranking that also lists runs nobody logged
SAVE_EVERY = 60           # seconds: while lookups keep coming, they're written to disk at most this often


def percent(run):
    """DPS percentile within the run's key level, as the Warcraft Logs site shows it."""
    value = run.get("todayPercent")
    return value if value is not None else run.get("rankPercent")

def raid_target(encounter_id):
    """Raid listings come with a negative ID holding the Warcraft Logs zone and difficulty:
    -(zone * 10 + difficulty), e.g. -534 = zone 53 Heroic. Returns (zone, difficulty) or None.
    A one-boss raid (The Tidebound Grotto) sends the boss instead of the zone: -(boss * 10 +
    difficulty), e.g. -33795 = boss 3379 Mythic. Boss IDs are 1000 and up, zone IDs below 1000."""
    if encounter_id >= 0:
        return None
    return -encounter_id // 10, -encounter_id % 10


def raid_boss(encounter_id):
    """The boss of a one-boss raid listing (see raid_target), else None."""
    raid = raid_target(encounter_id)
    return raid[0] if raid and raid[0] >= 1000 else None


def zone_raid(encounter_id):
    """True for a whole-raid listing (zoneRankings, about 5 database points per number)."""
    return bool(raid_target(encounter_id)) and not raid_boss(encounter_id)


def ranks_query(metrics, encounter_id=0):
    """One request for all the numbers wanted, e.g. ["dps", "hps", "bossdps"] (each costs about the same)."""
    raid = raid_target(encounter_id)
    if raid_boss(encounter_id):
        fields = "\n    ".join(f"{m}: encounterRankings(encounterID: {raid[0]}, difficulty: {raid[1]}, metric: {m})"
                                for m in metrics)
        enc = ""
    elif raid:
        fields = "\n    ".join(f"{m}: zoneRankings(zoneID: {raid[0]}, difficulty: {raid[1]}, metric: {m})"
                                for m in metrics)
        enc = ""  # a raid needs no encounter variable (an unused one is an error)
    else:
        fields = "\n    ".join(f"{m}: encounterRankings(encounterID: $enc, metric: {m}, byBracket: true)"
                                for m in metrics)
        enc = ", $enc: Int"
    return f"""query($name: String, $realm: String, $region: String{enc}) {{
  characterData {{ character(name: $name, serverSlug: $realm, serverRegion: $region) {{
    hidden
    {fields}
  }} }}
  rateLimitData {{ {wcl.RATE_FIELDS} currentRequest }}
}}"""


def character_url(region, realm_slug, name, zone_id=None, encounter_id=None):
    url = f"https://www.warcraftlogs.com/character/{region}/{realm_slug}/{name}"
    if zone_id and encounter_id:
        url += f"?zone={zone_id}&boss={encounter_id}"
    return url


def report_url(code, fight_id, metric="dps"):
    kind = "healing" if metric == "hps" else "damage-done"  # Boss DPS opens Damage Done too
    return f"https://www.warcraftlogs.com/reports/{code}#fight={fight_id}&type={kind}"


# Which numbers to fetch per role (the window's "Look up DPS/HPS/Boss DPS for" setting).
METRICS = {"TANK": ["dps"], "HEALER": ["hps"], "DAMAGER": ["dps"]}
ALL_METRICS = ("dps", "hps", "bossdps")  # bossdps = damage to bosses only, with its own percentile


def set_metrics(by_role):
    for role in METRICS:
        # Nothing ticked = that role isn't looked up at all (saves Warcraft Logs points).
        METRICS[role] = [m for m in ALL_METRICS if m in (by_role.get(role) or [])]


PRIORITY = False  # also look up boss-fight DPS and priority damage (the window's setting)
PRIORITY_FILE = os.path.expanduser("~/.config/puglogs/priority.db")  # shared with the sync


def set_priority(on):
    global PRIORITY
    PRIORITY = bool(on)


def fill_priority(found, store=None):
    """Works out a result's boss-fight and priority DPS from the run we kept (also after the player
    chose other priority mobs)."""
    run = (found or {}).get("featured") or {}
    if run.get("priorityFor"):
        encounter_id, name = run["priorityFor"]
        kept = (store or priority.Store(PRIORITY_FILE)).run(*run["report"])
        run["bossFight"], run["priority"] = priority.numbers(encounter_id, kept, name, run["duration"] / 1000)
        names = {i: mob for mob, i in priority.mob_ids(encounter_id).items()}
        run["mobs"] = [[i, names[i], total] for i, total in (priority.mob_damage(encounter_id, kept, name) or {}).items()]


def metrics_for(member):
    """The numbers to fetch for this member, the main one first: healing for healers when
    it's wanted, damage for everyone else, then damage to bosses. Empty = not looked up."""
    wanted = METRICS.get(member.role, ["dps"])
    order = ["hps", "dps", "bossdps"] if member.role == "HEALER" else ["dps", "bossdps", "hps"]
    return sorted(wanted, key=order.index)


def cache_key(member, region, encounter_id, metric="dps"):
    # Healing rankings are stored apart from damage rankings (DPS keys keep the old form).
    suffix = {"hps": "-hps", "bossdps": "-bossdps", SCORE: "-score"}.get(metric, "")
    return f"{member.key}-{region}-{encounter_id}{suffix}"


class Cache:
    """The saved lookups (CACHE_FILE). Lookups older than "Keep lookups for" are fetched again, so
    they're dropped when saving."""
    def __init__(self):
        self.players = {}   # "name-realm-region-encounter" -> {"at": time, "ranks": [...]}
        self.changed = False  # lookups added or dropped since the last save
        self._saved_at = time.time()
        self._lock = threading.Lock()   # one save at a time
        self._edit = threading.Lock()   # storing, dropping and copying lookups (always short)
        try:
            with open(CACHE_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("version") == CACHE_VERSION:  # older caches had percentiles across all keys
                self.players = data.get("players", {})
        except (FileNotFoundError, ValueError):
            pass

    def put(self, key, entry):
        with self._edit:
            self.players[key] = entry
            self.changed = True

    def drop(self, key):
        with self._edit:
            if self.players.pop(key, None) is not None:
                self.changed = True

    def save(self, idle=True):
        """Writes the lookups to disk if they changed: right away when no lookups are waiting (idle),
        else at most every SAVE_EVERY seconds. With thousands of players saved, writing takes a
        second or two, so the app does it beside the lookups (app.py), never between them.
        Returns True if it wrote the file."""
        with self._lock:
            with self._edit:
                if not self.changed or (not idle and time.time() - self._saved_at < SAVE_EVERY):
                    return False
                self.changed = False
                self._saved_at = time.time()
                oldest = time.time() - PLAYER_TTL
                for key in [k for k, e in self.players.items() if (e.get("at") or 0) < oldest]:
                    del self.players[key]  # older than "Keep lookups for": fetched again anyway
                players = dict(self.players)  # lookups stored while writing are saved next time
            tmp = CACHE_FILE + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"version": CACHE_VERSION, "players": players}, f)
                os.replace(tmp, CACHE_FILE)
            except BaseException:
                self.changed = True  # try again next time
                raise
            return True


class Lookup:
    def __init__(self, log=print):
        self.client = wcl.Client()
        self.cache = Cache()
        self.log = log
        self.rate = {}
        self._rate_checked = 0
        self._spent_since_check = 0
        self._db_since_check = 0
        self._rate_lock = threading.Lock()

    def refresh_rate(self, force=False):
        """Asks Warcraft Logs how many points are left (costs 1 point), at most every 10 minutes."""
        if force or time.time() - self._rate_checked >= RATE_CHECK_EVERY:
            self._set_rate(self.client.rate_limit())
        return self.estimated_rate()

    def share_rate(self, rate):
        """Point counts that a sync got from Warcraft Logs: lookups and the window use the same ones."""
        if rate.get("limitPerHour") and rate.get("pointsResetIn") is not None:
            self._set_rate({**self.rate, **rate})

    def _set_rate(self, rate):
        with self._rate_lock:
            self.rate = {k: v for k, v in rate.items() if k != "currentRequest"}
            self._rate_checked = time.time()
            self._spent_since_check = 0
            self._db_since_check = 0

    def estimated_rate(self):
        """The last known numbers plus what we've spent since, without asking (free)."""
        with self._rate_lock:
            rate = dict(self.rate)
            if rate:
                left = (rate.get("pointsResetIn") or 0) - (time.time() - self._rate_checked)
                if left > 0:
                    rate["pointsSpentThisHour"] = (rate.get("pointsSpentThisHour") or 0) + self._spent_since_check
                    rate["databasePointsSpentThisHour"] = (rate.get("databasePointsSpentThisHour") or 0) + self._db_since_check
                    rate["pointsResetIn"] = left
                else:  # the hour has reset since the last check: only what we spent since counts
                    rate["pointsSpentThisHour"] = self._spent_since_check
                    rate["databasePointsSpentThisHour"] = self._db_since_check
                    rate["pointsResetIn"] = None  # unknown until the next check
            return rate

    def _room(self):
        """(points left, database points left) this hour, after the reserves."""
        rate = self.estimated_rate()
        if rate and rate.get("pointsResetIn") is None:
            rate = self.refresh_rate(force=True)  # the hour has reset: ask for the new numbers
        points = (rate.get("limitPerHour") or 720) - POINTS_RESERVE - (rate.get("pointsSpentThisHour") or 0)
        db_limit = rate.get("databaseLimitPerHour")
        db = float("inf") if db_limit is None else db_limit - DB_RESERVE - (rate.get("databasePointsSpentThisHour") or 0)
        return points, db

    def _fit(self, missing, raid, main):
        """The metrics we can afford to fetch now: all of them, or else the main number and the score
        list (the extra numbers are left out and fetched next time). Raises BudgetError if not even
        those fit."""
        cost, db_cost = (RAID_COST, DB_COST["raid"]) if raid else (LOOKUP_COST, DB_COST["dungeon"])
        for attempt in range(2):
            points, db = self._room()
            for wanted in (missing, [m for m in missing if m in (main, SCORE)]):
                if wanted and cost * len(wanted) <= points and db_cost * len(wanted) <= db:
                    return wanted
            if attempt == 0 and time.time() - self._rate_checked > 60:
                self.refresh_rate(force=True)  # our count says no; ask (at most once a minute) to be sure
            else:
                break
        raise BudgetError("database" if db < db_cost else "points")

    def player_runs(self, member, region, encounter_id):
        """{metric: ranks} for the numbers wanted for this member; saved ones are free, the
        missing ones are fetched together in one request."""
        runs, missing = {}, []
        raid = bool(raid_target(encounter_id))
        for metric in metrics_for(member) + ([] if raid else [SCORE]):
            cached = self.cache.players.get(cache_key(member, region, encounter_id, metric))
            if cached and time.time() - cached["at"] < PLAYER_TTL:
                runs[metric] = cached["ranks"]
            else:
                missing.append(metric)
        if not missing:
            return runs
        missing = self._fit(missing, zone_raid(encounter_id), metrics_for(member)[0])
        variables = {"name": member.name, "realm": member.realm_slug, "region": region}
        if not raid:
            variables["enc"] = encounter_id
        try:
            data = self.client.query(ranks_query(missing, encounter_id), variables)
        except wcl.DatabaseLimit:
            try:
                self.refresh_rate(force=True)  # the limit and reset time (normal points still work)
            except wcl.WCLError:
                pass
            with self._rate_lock:  # Warcraft Logs says it's used up, whatever our count says
                self.rate["databasePointsSpentThisHour"] = self.rate.get("databaseLimitPerHour") or 0
                self._db_since_check = 0
            raise BudgetError("database")
        rate = data.get("rateLimitData") or {}
        if rate:
            used = (rate.get("currentRequest") or {}).get("database")
            if used:  # learn what one ranking really costs
                DB_COST["raid" if zone_raid(encounter_id) else "dungeon"] = used / len(missing)
            self._set_rate(rate)
        else:
            self._spent_since_check += (RAID_COST if zone_raid(encounter_id) else LOOKUP_COST) * len(missing)
            self._db_since_check += DB_COST["raid" if zone_raid(encounter_id) else "dungeon"] * len(missing)
        character = data["characterData"]["character"]
        for metric in missing:
            if raid:  # a raid: the whole summary is kept
                ranks = ((character or {}).get(metric) or None) if character else None
            else:
                ranks = ((character or {}).get(metric) or {}).get("ranks", []) if character else None
            self.cache.put(cache_key(member, region, encounter_id, metric), {
                "at": time.time(), "ranks": ranks, "hidden": bool(character and character.get("hidden"))})
            runs[metric] = ranks
        return runs

    def players_left(self, raid=False):
        """About how many more players can be looked up this hour (for the window)."""
        points, db = self._room()
        per = 2 if raid else 3  # a typical player: main number + score list (+ one extra)
        cost, db_cost = (RAID_COST, DB_COST["raid"]) if raid else (LOOKUP_COST, DB_COST["dungeon"])
        return max(0, int(min(points / (cost * per), db / (db_cost * per))))

    def forget(self, member, region, encounter_id):
        """Drops a player's saved lookup, so the next one asks Warcraft Logs again."""
        for metric in ALL_METRICS + (SCORE,):
            self.cache.drop(cache_key(member, region, encounter_id, metric))

    def looked_up_at(self, member, region, encounter_id):
        """When this player's runs were fetched from Warcraft Logs (the oldest of their numbers)."""
        times = [(self.cache.players.get(cache_key(member, region, encounter_id, m)) or {}).get("at")
                 for m in metrics_for(member) or ["dps"]]
        return min((t for t in times if t), default=None)

    def is_hidden(self, member, region, encounter_id):
        """True if the player hid their rankings on Warcraft Logs (from the last lookup)."""
        main = (metrics_for(member) or ["dps"])[0]
        return bool((self.cache.players.get(cache_key(member, region, encounter_id, main)) or {}).get("hidden"))

    def look_up(self, member, region, encounter_id):
        """Returns {"featured", "reason"}: the member's best logged run in this dungeon, plus "top"
        when their highest timed run has no log (featured is None if nothing has a log).
        None if they have no runs in this dungeon, {"hidden": True} if they hid their logs.
        Only this dungeon (encounter_id) is ever requested."""
        runs = self.player_runs(member, region, encounter_id)
        if self.is_hidden(member, region, encounter_id):
            return {"hidden": True}
        metrics = metrics_for(member)
        runs, other = own_runs(runs, member.class_file)
        found = self._look_up(member, region, encounter_id, runs, metrics)
        if found and raid_target(encounter_id) and not class_has_spec(member.class_file, found["featured"]["spec"]):
            found, other = None, ""  # a raid summary carries no class: go by the spec
        if not found and other is not None:
            # Warcraft Logs only has another character's runs under this name: no logs for this one.
            return {"otherClass": payload.CLASS_NAMES.get(other, "")}
        if found and PRIORITY:
            self._add_priority(found, member, encounter_id)
        if found and any(m not in runs for m in metrics):
            found["partial"] = True  # an extra number was left out (hourly limit): fetch it after the reset
        return found

    def _add_priority(self, found, member, encounter_id):
        """Adds "bossFight" and "priority" (see priority.py) to the run shown. Extras: if they can't be
        fetched, the lookup is still complete without them."""
        run = found.get("featured") or {}
        if encounter_id not in priority.BOSSES or not run.get("report") or not run.get("duration"):
            return
        code, fight = run["report"]
        try:
            store = priority.Store(PRIORITY_FILE)
            if store.run(code, fight) is None:
                if self._room()[0] < priority.RUN_COST:
                    return
                rate = priority.fetch(self.client, store, [(encounter_id, code, fight)])
                if rate:
                    self._set_rate(rate)
            run["priorityFor"] = [encounter_id, member.name]
            fill_priority(found, store)
        except (wcl.WCLError, sqlite3.Error) as e:
            self.log(f"No boss-fight or priority damage for {member.name}: {e}")

    def _look_up(self, member, region, encounter_id, runs, metrics):
        if raid_target(encounter_id):
            return raid_summary(member, runs, metrics, region, encounter_id)
        metric = metrics[0]
        ranks = usable(runs.get(metric))
        r, reason = pick_featured(ranks, member.role) if ranks else (None, "")
        top = higher_run(runs.get(SCORE), r, member.role)
        if not r and not top:
            return None
        result = {"featured": None, "reason": ""}
        over = over_run(ranks, runs.get(SCORE), top or r, member.role)
        if over:
            logged = over.get("report", {}).get("fightID") is not None and over in ranks
            result["over"] = {
                "key": level(over),
                "duration": over.get("duration"),
                "spec": spec_display(over.get("spec")),
                "date": over.get("startTime"),
                "amount": over.get("amount") if logged else None,
                "percent": percent(over) if logged else None,
                "metric": metric,
                "url": report_url(over["report"]["code"], over["report"]["fightID"], metric) if logged else None,
                "reason": dated("highest over time", over),
            }
        if top:
            result["top"] = {
                "key": level(top),
                "duration": top.get("duration"),
                "spec": spec_display(top.get("spec")),
                "date": top.get("startTime"),
                "reason": dated("highest timed", top),
            }
        if not r:
            return result
        reason = dated(reason, r)
        also = []
        for other in metrics[1:]:
            # The other number of the same run when it's there, else their best one by itself.
            other_ranks = usable(runs.get(other))
            same = [o for o in other_ranks if same_fight(o, r)]
            o = same[0] if same else (pick_featured(other_ranks, member.role)[0] if other_ranks else None)
            if o:
                also.append({"metric": other, "amount": o.get("amount"), "percent": percent(o)})
        return {
            **result,
            "featured": {
                "key": r.get("bracketData"),
                "duration": r.get("duration"),
                "timed": r.get("medal") in TIMED_MEDALS,
                "dps": r.get("amount"),  # healing per second when metric is "hps", boss damage for "bossdps"
                "metric": metric,
                "percent": percent(r),
                "spec": spec_display(r.get("spec")),
                "date": r.get("startTime"),
                "url": report_url(r["report"]["code"], r["report"]["fightID"], metric),
                "report": [r["report"]["code"], r["report"]["fightID"]],
                "also": also,  # the other numbers asked for, e.g. HPS or Boss DPS of the same run
            },
            "reason": reason,
        }


# Warcraft Logs' own class numbers: every run in a ranking carries one.
WCL_CLASSES = {1: "DEATHKNIGHT", 2: "DRUID", 3: "HUNTER", 4: "MAGE", 5: "MONK", 6: "PALADIN", 7: "PRIEST",
               8: "ROGUE", 9: "SHAMAN", 10: "WARLOCK", 11: "WARRIOR", 12: "DEMONHUNTER", 13: "EVOKER"}


def own_runs(runs, class_file):
    """The runs without those of another class, and that class ("DRUID") or None.
    Warcraft Logs keeps a character by name and realm. After a rename, transfer or deletion the
    name can belong to someone else, and their page still holds the earlier character's runs
    (a Rogue was shown a Guardian Druid's +16). A character can't change class, so runs of another
    class are never this player's. class_file "" (unknown) keeps everything."""
    if not class_file:
        return runs, None
    own, other = {}, None
    for metric, ranks in runs.items():
        if not isinstance(ranks, list):  # a raid summary, or None
            own[metric] = ranks
            continue
        own[metric] = []
        for run in ranks:
            run_class = WCL_CLASSES.get(run.get("class"))
            if run_class and run_class != class_file:
                other = run_class
            else:
                own[metric].append(run)
    return own, other


def class_has_spec(class_file, spec):
    """False only when we know the class and the spec isn't one of its specs."""
    specs = payload.SPECS.get(class_file)
    return not (specs and spec) or spec_display(spec) in specs


def raid_numbers(zone):
    """(bosses killed, bosses, best average percentile, median average, main spec) from a
    zoneRankings answer, or None when they killed nothing at that difficulty. For a one-boss raid
    (an encounterRankings answer): (1, 1, best percentile, median percentile, main spec, amount),
    amount = the DPS or HPS of the kill with the best percentile (a whole raid has none: None)."""
    if zone and "ranks" in zone:
        kills = [r for r in zone.get("ranks") or [] if r.get("rankPercent") is not None]
        if not kills:
            return None
        specs = [r.get("spec") for r in kills if r.get("spec")]
        spec = max(set(specs), key=specs.count) if specs else ""
        best = max(kills, key=lambda r: r["rankPercent"])
        return (1, 1, best["rankPercent"], zone.get("medianPerformance"), spec_display(spec), best.get("amount"))
    rankings = (zone or {}).get("rankings") or []
    killed = [r for r in rankings if r.get("totalKills")]
    if not killed:
        return None
    specs = [r.get("spec") for r in killed if r.get("spec")]
    spec = max(set(specs), key=specs.count) if specs else ""
    return (len(killed), len(rankings), zone.get("bestPerformanceAverage"),
            zone.get("medianPerformanceAverage"), spec_display(spec), None)


def kill_count(n):
    return "1 kill" if n == 1 else f"{n} kills"


def raid_query(encounter_id, answer=None):
    """The part of a raid page link after the player: zone and difficulty, plus the boss for a
    one-boss raid (its zone comes with the answer; Warcraft Logs shows the newest zone without)."""
    first, difficulty = raid_target(encounter_id)
    if first < 1000:
        return f"?zone={first}&difficulty={difficulty}"
    zone = (answer or {}).get("zone")
    return (f"?zone={zone}" if zone else "?") + f"{'&' if zone else ''}boss={first}&difficulty={difficulty}"


def raid_summary(member, runs, metrics, region, encounter_id):
    zone_id, difficulty = raid_target(encounter_id)
    boss = raid_boss(encounter_id)
    main = raid_numbers(runs.get(metrics[0]))
    if not main:
        return None
    kills, bosses, best, median, spec, amount = main
    also = []
    for other in metrics[1:]:
        numbers = raid_numbers(runs.get(other))
        if numbers:
            also.append({"metric": other, "amount": numbers[3], "percent": numbers[2], "bestAmount": numbers[5]})
    return {
        "featured": {
            "raid": True, "kills": kills, "bosses": bosses, "best": best, "median": median,
            "spec": spec, "metric": metrics[0], "also": also,
            "amount": amount,  # one-boss raid: DPS or HPS of the best kill
            "url": character_url(region, member.realm_slug, member.name) + raid_query(encounter_id, runs.get(metrics[0])),
        },
        "reason": kill_count(len((runs.get(metrics[0]) or {}).get('ranks') or [])) if boss
        else f"{kills}/{bosses} bosses killed",
    }


def usable(ranks):
    return [r for r in ranks or [] if r.get("report", {}).get("fightID") is not None]


def same_fight(a, b):
    return (a.get("report", {}).get("code"), a.get("report", {}).get("fightID")) == \
        (b.get("report", {}).get("code"), b.get("report", {}).get("fightID"))


# Spec names that aren't damage dealers (names are unique per role across classes).
SPEC_ROLES = {
    "Restoration": "HEALER", "Holy": "HEALER", "Discipline": "HEALER", "Mistweaver": "HEALER",
    "Preservation": "HEALER",
    "Protection": "TANK", "Blood": "TANK", "Brewmaster": "TANK", "Guardian": "TANK", "Vengeance": "TANK",
}
ROLE_NAMES = {"TANK": "tank", "HEALER": "healer", "DAMAGER": "DPS"}


def spec_display(spec):
    """Warcraft Logs writes multi-word specs without spaces ("BeastMastery"); WoW writes
    "Beast Mastery". Use WoW's spelling."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", spec or "")


def _same_spec(a, b):
    return (a or "").replace(" ", "").lower() == (b or "").replace(" ", "").lower()


def spec_role(spec):
    return SPEC_ROLES.get(spec or "", "DAMAGER")


def spec_mismatch(applied_spec, run_spec):
    """0 = same spec (or unknown), 1 = other spec in the same role, 2 = a different role
    (e.g. a healing run for someone who applied as DPS)."""
    if not applied_spec or not run_spec or _same_spec(applied_spec, run_spec):
        return 0
    return 2 if spec_role(applied_spec) != spec_role(run_spec) else 1


def level(run):
    """A run's key level. Warcraft Logs sometimes sends it as null, so treat that as 0."""
    return run.get("bracketData") or 0


def dated(reason, run):
    """The reason text with the run's date: "highest timed, 3 Oct 2026"."""
    start = run.get("startTime")
    if not start:
        return reason
    t = time.localtime(start / 1000)
    return reason + ", %d %s %d" % (t.tm_mday, time.strftime("%b", t), t.tm_year)


def higher_run(score_ranks, logged, role=""):
    """Their highest timed run in the role they applied as, if it beats the logged run (a timed
    key above it, or the logged run is over time or in another role). Else None."""
    timed = [r for r in score_ranks or [] if level(r) and r.get("medal") in TIMED_MEDALS]
    timed = _in_role(timed, role) if role else timed
    if not timed:
        return None
    top = max(timed, key=level)
    if (not logged or logged.get("medal") not in TIMED_MEDALS or level(top) > level(logged)
            or (role and not _in_role([logged], role))):
        return top
    return None


def over_run(logged, score_ranks, shown, role=""):
    """Their highest run when it was over time and above the run shown (a +21 that ran out of
    time above their timed +20), in the role they applied as when they have runs in it. The
    logged one when there's a log of it (it has their numbers). Else None."""
    runs = [r for r in (logged or []) + (score_ranks or []) if level(r)]
    runs = _in_role(runs, role) or runs
    over = [r for r in runs if r.get("medal") not in TIMED_MEDALS
            and level(r) > (level(shown) if shown else 0)]
    if not over:
        return None
    top = max(map(level, over))
    with_log = [r for r in over if level(r) == top and r in (logged or [])]
    return max(with_log, key=lambda r: percent(r) or 0) if with_log else \
        max((r for r in over if level(r) == top), key=lambda r: r.get("startTime") or 0)


def pick_featured(ranks, applied_role=""):
    """The run to show: their highest timed run, played in the role they applied as when they have
    one (a healing run says little about their DPS)."""
    run, reason = _pick(_in_role(ranks, applied_role) or ranks)
    if applied_role and spec_role(run.get("spec")) != applied_role:
        reason = f"no logs as {ROLE_NAMES.get(applied_role, applied_role)} - {reason}"
    return run, reason


def _in_role(ranks, role):
    return [r for r in ranks if spec_role(r.get("spec")) == role] if role else []


def _pick(ranks):
    # Runs without a key level can't be compared with your key; use them only if nothing else.
    ranks = [r for r in ranks if level(r)] or ranks
    if not any(level(r) for r in ranks):
        timed = [r for r in ranks if r.get("medal") in TIMED_MEDALS]
        return max(timed or ranks, key=lambda r: percent(r) or 0), "key level unknown"
    timed = [r for r in ranks if r.get("medal") in TIMED_MEDALS]
    best = lambda runs: max(runs, key=lambda r: (level(r), percent(r) or 0))
    if not timed:
        return best(ranks), "no timed runs"
    return best(timed), "highest timed"


class BudgetError(Exception):
    """Not enough of the hourly API limit left. args[0]: "database" (rankings) or "points"."""
    @property
    def kind(self):
        return self.args[0] if self.args else "points"
