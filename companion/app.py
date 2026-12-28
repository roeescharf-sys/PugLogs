"""PugLogs companion: reads applicants from the addon's QR screenshots, looks them up on
Warcraft Logs and shows them in the PugLogs window.

Run with ./run.sh or run.bat (they set up everything on first run), or as the packaged
PugLogs app. On first start it installs the addon and shows a setup page for the API key.
"""
import addonerrors
import atexit
import collections
import http.client
import itertools
import json
import os
import queue
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import export
import inbox
import installer
import lookup
import payload
import priority
import report
import sync
import updates
import wcl
import window
import wowdir

PORT = int(os.environ.get("PUGLOGS_PORT", "47615"))


def find_wow_dir():
    """The WoW _retail_ folder (PUGLOGS_WOW_DIR, WOW_DIR in the settings file, or found on
    this computer), or None - then the window asks the user to choose it."""
    configured = os.environ.get("PUGLOGS_WOW_DIR") or wcl.read_config().get("WOW_DIR")
    return wowdir.find(configured)


# Inside the packaged app, data files live in sys._MEIPASS.
RESOURCE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(RESOURCE_DIR, "web")
SEASON_ZONE_ID = 55


def load_filters(values=None):
    """The window's filters with defaults filled in (from the saved settings by default)."""
    values = values if values is not None else (window.get_setting("filters") or {})
    old_min = window.get_setting("minRating", 0) or 0  # from before there were more filters
    def ints(key, default=0):
        try:
            return max(0, int(values.get(key, default) or 0))
        except (TypeError, ValueError):
            return default
    def names(key):
        return sorted({str(v) for v in values.get(key) or []})
    return {"minItemLevel": ints("minItemLevel"), "minRating": ints("minRating", old_min),
            "excludedRoles": names("excludedRoles"), "excludedClasses": names("excludedClasses"),
            "excludedSpecs": names("excludedSpecs")}  # specs as "CLASS:position", e.g. "MAGE:3"


def filter_reason(member, f):
    """Why the window's filters hide this applicant, or None. Players already in your group
    (negative numbers from the addon) and players you search for are never hidden."""
    if member.application_id <= 0:  # 0 = a player you searched for in the addon
        return None
    if f["minItemLevel"] and member.item_level < f["minItemLevel"]:
        return "item level"
    if f["minRating"] and member.score < f["minRating"]:
        return "rating"
    if member.role and member.role in f["excludedRoles"]:
        return "role"
    if member.class_file in f["excludedClasses"]:
        return "class"
    if member.spec_index and f"{member.class_file}:{member.spec_index}" in f["excludedSpecs"]:
        return "spec"
    return None


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.listing = None          # {"dungeon", "key", "encounterId", "region", "filtered"}
        self.members = []            # applicant members in Group Finder order
        self.results = {}            # "player:encounter" -> {"status", "runs", "error"}
        self.updated_at = None
        self.messages = collections.deque(maxlen=8)
        self.rate = {}
        self.setup_needed = False    # no API key yet: the window shows the setup page
        self.setup_requested = False # Change API Key button: show the page to change the key
        self.wow_missing = False     # WoW folder not found: the window asks for it
        self.update = None           # {"version", "url"} when a newer PugLogs is released
        self.filters = load_filters()  # the window's own filters (see filter_reason)
        self.sort_by = window.get_setting("sortBy", "applied")  # window list order
        self._pages = {}             # batch -> {page number: Page}
        self.auto_copy = False       # off: only copy when the paste box in WoW asks
        self.copied_text = None
        self.paste_request = None    # ID of the latest paste-box request (sent back in the copy)
        self.answered_request = None # the paste request we last copied results for
        self.copy_until = 0          # Unix time until which copy_for_paste_box copies again
        self.copied_at = None
        self.waiting = {}            # rkey -> lookup job, retried when the hourly limit resets

    def log(self, text):
        print(f"{time.strftime('%H:%M:%S')} {text}", flush=True)
        with self.lock:
            self.messages.appendleft({"at": time.time(), "text": text})

    def add_page(self, page):
        """Collects the pages of one batch; returns the members once all pages are in."""
        pages = self._pages.setdefault(page.batch, {})
        pages[page.page] = page
        if len(pages) < max(page.pages, 1):
            return None
        self._pages = {}
        members = [m for n in sorted(pages) for m in pages[n].members]
        return page, members

    def snapshot(self):
        with self.lock:
            applications = collections.OrderedDict()
            below = 0
            for m in self.members:
                lst = self.listing or {}
                rkey = result_key(m, lst.get("encounterId"), lst.get("key"))
                result = self.results.get(rkey) or {"status": "pending"}
                if (lst.get("encounterId") or 0) >= 0 and filter_reason(m, self.filters):
                    below += 1
                    continue
                applications.setdefault(m.application_id, []).append({
                    "name": m.name, "realm": m.realm_slug, "class": m.class_file, "spec": m.spec,
                    "role": m.role, "itemLevel": m.item_level, "score": m.score, "resultKey": rkey, "mark": m.mark,
                    "profileUrl": profile_url(lst, m),
                    **result,
                    "specMismatch": lookup.spec_mismatch(m.spec, (result.get("featured") or {}).get("spec")),
                    "runRole": lookup.ROLE_NAMES[lookup.spec_role((result.get("featured") or {}).get("spec"))],
                })
            return {
                "listing": self.listing,
                "updatedAt": self.updated_at,
                "applications": [{"id": k, "members": v} for k, v in applications.items()],
                "rate": dict(_lookup.estimated_rate(), playersLeft=_lookup.players_left(
                    lookup.zone_raid((self.listing or {}).get("encounterId") or 0))) if _lookup else self.rate,
                "filters": self.filters,
                "specs": [{"class": c, "name": payload.CLASS_NAMES[c], "specs": names}
                          for c, names in payload.SPECS.items()],
                "sortBy": self.sort_by,
                "classColors": window.get_setting("classColors", "dot"),
                "specIcons": bool(window.get_setting("specIcons", True)),
                "keepDays": keep_days(),
                "metrics": lookup.METRICS,
                "priority": lookup.PRIORITY,
                "belowRating": below,
                "messages": list(self.messages),
                "setupNeeded": self.setup_needed,
                "wowMissing": self.wow_missing,
                "setupRequested": self.setup_requested,
                "version": updates.current_version(),
                "errorCount": report.error_count(),
                "canSendReport": bool(report.RELAY_URL),
                "autoReport": bool(window.get_setting("autoReport", False)),
                "contact": contact(),
                "canMessage": bool(report.DISCORD_URL),
                "lastError": last_error_for_window(),
                "update": self.update,
                "inWindow": window.available() and not HEADLESS,
                "onTop": window.is_on_top(),
                "settingsFile": wcl.ENV_FILE,
                "autoCopy": self.auto_copy,
                "connection": connection_status(),
                "copiedAt": self.copied_at,
            }


def profile_url(listing, member):
    """The player's Warcraft Logs page for the listed dungeon, or raid and difficulty."""
    region, enc = listing.get("region", "eu"), listing.get("encounterId")
    raid = lookup.raid_target(enc or 0)
    if raid:
        return lookup.character_url(region, member.realm_slug, member.name) + lookup.raid_query(enc)
    return lookup.character_url(region, member.realm_slug, member.name, SEASON_ZONE_ID, enc)


def keep_days():
    """How many days a lookup is kept before it's fetched again (the window's setting)."""
    return int(window.get_setting("keepDays", 1))


def connection_status():
    """Whether codes from WoW are arriving, for the line at the top of the window."""
    if _inbox is None:
        return None
    return {"folder": _screenshots, "folderExists": os.path.isdir(_screenshots),
            "lastCode": _inbox.last_code, "noCodeShots": _inbox.no_code_shots}


def result_key(member, encounter_id, key_level):
    # The featured run depends on your key level, the role they applied as and the numbers
    # wanted for that role (DPS/HPS/Boss DPS; none = not looked up).
    return (f"{member.key}:{encounter_id}:{key_level}:{member.role}:{'+'.join(lookup.metrics_for(member))}"
            + ("+priority" if lookup.PRIORITY else ""))


state = State()
lookup.set_keep_days(int(window.get_setting("keepDays", 1)))
lookup.set_metrics(window.get_setting("metrics", lookup.METRICS))
lookup.set_priority(window.get_setting("priority", False))
priority.set_custom(window.get_setting("priorityMobs", {}))
# (priority, order, job), processed in order.
work = queue.PriorityQueue()
_order = itertools.count()


def queue_job(priority, job):
    work.put((priority, next(_order), job))


def on_page(page):
    if "S" in page.flags:
        # Older addons' /pl wcl: show the API key page.
        with state.lock:
            state.setup_requested = True
        window.bring_to_front()
        state.log("Showing the Warcraft Logs API key page")
        return
    if "F" in page.flags:
        # "Look up again" in WoW's right-click menu: the players named in this code.
        for m in page.members:
            refresh_player(m.key)
        return
    if "R" in page.flags:
        with state.lock:
            state.paste_request = page.batch
    if "R" in page.flags and not page.encounter_id:
        # The paste box in WoW was opened (older addon, or no listing): copy what we have.
        copy_for_paste_box()
        return
    done = state.add_page(page)
    if "R" in page.flags:
        # If a code of this paste request never arrives (codes come a second apart), still
        # answer it with the applicant list we already have, rather than leaving the paste
        # box waiting: 3 seconds after its newest code.
        timer = _answer_timers.pop(page.batch, None)
        if timer:
            timer.cancel()
        if not done:
            timer = threading.Timer(3, answer_if_unanswered, args=(page.batch,))
            timer.daemon = True
            _answer_timers[page.batch] = timer
            timer.start()
    if not done:
        return
    page, members = done
    with state.lock:
        state.listing = {"dungeon": page.dungeon, "key": page.key_level,
                         "encounterId": page.encounter_id, "region": page.region,
                         "filtered": page.filtered}
        state.members = members
        state.updated_at = time.time()
        new = [m for m in members if needs_lookup(state.results.get(result_key(m, page.encounter_id, page.key_level)))]
    state.log(f"{len(members)} applicant(s) for {page.dungeon or 'no listing'}"
              + (f" +{page.key_level}" if page.key_level else "")
              + (f" ({page.filtered} filtered out)" if page.filtered else ""))
    for m in new:
        rkey = result_key(m, page.encounter_id, page.key_level)
        with state.lock:
            if page.encounter_id >= 0 and filter_reason(m, state.filters):  # (filters are for Mythic+)
                state.results[rkey] = {"status": "skipped"}  # hidden, never looked up
                continue
            if not lookup.metrics_for(m):  # nothing ticked for their role in Settings
                state.results[rkey] = {"status": "off"}
                continue
            if (state.results.get(rkey) or {}).pop("refill", None) is None:
                state.results[rkey] = {"status": "pending"}  # (a refill keeps showing their run meanwhile)
        queue_job(1, ("lookup", rkey, m, page.region, page.encounter_id, page.key_level))
    if "R" in page.flags:
        # The paste box was opened with the current applicant list: give anyone who just
        # applied a few seconds to be looked up, then copy.
        threading.Thread(target=copy_for_paste_box, args=(PASTE_WAIT,), daemon=True).start()
    elif not new and work.empty():
        copy_for_wow()


PASTE_WAIT = 15  # seconds the app keeps copying again as new applicants' lookups finish
_answer_timers = {}  # paste request ID -> timer that answers it if a code never arrives
RETRY_FAILED_AFTER = 60  # seconds before a failed lookup is tried again


def needs_lookup(result):
    """Players we haven't looked up yet - and anyone whose lookup failed (e.g. while Warcraft
    Logs was down) over a minute ago, so they get a fresh try instead of keeping the error."""
    if result is None or result.get("refill"):  # refill: numbers left out at the hourly limit (retry_waiting)
        return True
    if result.get("lookedUpAt") and time.time() - result["lookedUpAt"] > lookup.PLAYER_TTL:
        return True  # older than "Keep lookups for": fetch again
    return result.get("status") == "error" and time.time() - result.get("at", 0) > RETRY_FAILED_AFTER


def refresh_player(player_key):
    """Looks a player up again even though their lookup is saved (the window's Refresh button
    or "Look up again" in WoW). player_key is "Name-realm" or a result key."""
    with state.lock:
        lst = state.listing or {}
        enc, key = lst.get("encounterId"), lst.get("key")
        member = next((m for m in state.members
                       if m.key.lower() == player_key.lower() or result_key(m, enc, key) == player_key), None)
        if not member or not _lookup or enc is None:
            return False
        rkey = result_key(member, enc, key)
        state.results[rkey] = {"status": "pending"}
    _lookup.forget(member, lst.get("region", "eu"), enc)
    queue_job(0, ("lookup", rkey, member, lst.get("region", "eu"), enc, key))
    state.log(f"Looking {member.name} up again")
    return True


def answer_if_unanswered(batch):
    _answer_timers.pop(batch, None)
    with state.lock:
        unanswered = state.paste_request == batch and state.answered_request != batch
        if unanswered:
            state.answered_request = batch  # claim it, so it's answered only once
    if unanswered:
        state.log("Part of the paste request didn't arrive - answering with the applicants already known")
        copy_for_paste_box(PASTE_WAIT)


def lookups_in_progress():
    with state.lock:
        lst = state.listing or {}
        return sum(1 for m in state.members
                   if (state.results.get(result_key(m, lst.get("encounterId"), lst.get("key"))) or {})
                   .get("status") in ("pending", "loading"))


def copy_for_paste_box(wait=0):
    """The paste box in WoW asked for results: copy what we have right away (the box tells the
    player it's ready a moment after asking), then copy again as new applicants' lookups finish
    (the box stays open for another paste while some are still loading)."""
    state.log("Paste box opened in WoW")
    deadline = time.time() + wait
    with state.lock:
        request = state.answered_request = state.paste_request
        state.copy_until = deadline  # the paste box stays open for another paste until then
    if copy_for_wow(force=True, restore=True):
        state.log("Results copied for WoW - press Cmd+V in the paste box")
    else:
        state.log("Paste box opened, but there are no results to copy yet")
    while time.time() < deadline:
        left = lookups_in_progress()  # (before building, so the last lookup's result is copied too)
        with state.lock:
            if state.paste_request != request:
                return  # a newer paste request copies for itself
            changed = paste_text() != state.copied_text
        # Copy as soon as anyone's lookup finishes, until the last one is done.
        if changed:
            if not copy_for_wow(force=True, restore=True, recopy=True):
                return  # you copied something else meanwhile: leave the clipboard alone
            state.log("Copied again with the newly looked-up applicants - paste again to load them"
                      + (f" ({left} still loading)" if left else ""))
        if not left:
            return
        time.sleep(0.25)


def paste_text():
    """The paste text for the current results (call with state.lock held)."""
    return export.build(state.listing, state.members, state.results, result_key, state.paste_request,
                        state.copy_until)


def copy_for_wow(force=False, restore=False, recopy=False):
    """Puts the paste text for WoW on the clipboard when results changed (or when forced).
    With restore, your previous clipboard text is put back a little later.
    recopy: an update of the paste box's copy - skipped if you copied something since."""
    with state.lock:
        if not (state.auto_copy or force):
            return False
        text = paste_text()
        if not text and force and state.paste_request:
            text = f"PLR1;0;0;;!pending,0;!req,{export._clean(state.paste_request)};!keep,1"
        if not text or (text == state.copied_text and not force):
            return False
    try:
        if restore:
            if not export.copy_then_restore(text, recopy):
                return False
        else:
            export.copy(text)
    except Exception as e:
        state.log(f"Could not copy to clipboard: {e}")
        return False
    with state.lock:
        state.copied_text, state.copied_at = text, time.time()
    return True


def set_filters(new):
    """From the window: hide (and don't look up) applicants who don't match."""
    filters = load_filters(new)
    window.set_setting("filters", filters)
    jobs = []
    with state.lock:
        state.filters = filters
        lst = state.listing or {}
        for m in state.members:
            rkey = result_key(m, lst.get("encounterId"), lst.get("key"))
            status = (state.results.get(rkey) or {}).get("status")
            hidden = filter_reason(m, filters)
            if hidden and status in (None, "pending", "waiting"):
                state.results[rkey] = {"status": "skipped"}
                state.waiting.pop(rkey, None)
            elif status == "skipped" and not hidden:
                state.results[rkey] = {"status": "pending"}
                jobs.append(("lookup", rkey, m, lst.get("region"), lst.get("encounterId"), lst.get("key")))
    for job in jobs:
        queue_job(1, job)
    return filters


def reset_at(lk):
    """When Warcraft Logs' hourly meters reset (a few seconds after, to be safe)."""
    return time.time() + (lk.estimated_rate().get("pointsResetIn") or 300) + 5


def describe_error(e):
    if isinstance(e, lookup.BudgetError):
        return "Hourly API limit nearly used up - try again later"
    if isinstance(e, wcl.WCLError):
        return str(e)[:200]
    return f"{type(e).__name__}: {e}"[:200]






def do_lookup(lk, rkey, member, region, encounter_id, key_level):
    with state.lock:
        if (state.results.get(rkey) or {}).get("status") == "skipped":
            return  # filtered out while it was waiting in the queue
        if not lookup.metrics_for(member):  # their role was turned off in Settings meanwhile
            state.results[rkey] = {"status": "off"}
            return
        if (state.results.get(rkey) or {}).get("status") != "done":  # a refill keeps showing the result
            state.results[rkey] = {"status": "loading"}
    try:
        found = lk.look_up(member, region, encounter_id)
        if not found:
            result = {"status": "nodata"}
        elif found.get("hidden"):
            result = {"status": "hidden"}
        elif "otherClass" in found:  # Warcraft Logs has another character's runs under this name
            result = {"status": "nodata", "otherClass": found["otherClass"] or "another class"}
        else:
            result = {"status": "done", "playerName": member.name, **found}
            if found.get("partial"):  # shown now; the numbers left out are fetched after the reset
                with state.lock:
                    state.waiting[rkey] = (reset_at(lk), ("lookup", rkey, member, region, encounter_id, key_level))
        result["lookedUpAt"] = lk.looked_up_at(member, region, encounter_id) or time.time()
    except (lookup.BudgetError, wcl.RateLimited, wcl.DatabaseLimit) as e:
        # Out of API points (or briefly refused): wait, then look them up automatically.
        retry_at = time.time() + 60 if isinstance(e, wcl.RateLimited) else reset_at(lk)
        why = "busy" if isinstance(e, wcl.RateLimited) else getattr(e, "kind", "database")
        result = {"status": "waiting", "retryAt": retry_at, "why": why}
        with state.lock:
            state.waiting[rkey] = (retry_at, ("lookup", rkey, member, region, encounter_id, key_level))
            if (state.results.get(rkey) or {}).get("status") == "done":
                return  # a refill: keep showing what we have, try again after the reset
    except Exception as e:
        if not isinstance(e, wcl.WCLError):  # Warcraft Logs' own errors are expected; bugs aren't
            report.record(f"looking up {member.name}-{member.realm_slug} "
                          f"(dungeon {encounter_id}, key +{key_level})")
        result = {"status": "error", "error": describe_error(e), "at": time.time()}
    with state.lock:
        state.results[rkey] = result


def report_context():
    with state.lock:
        lst = state.listing or {}
        rate = dict(state.rate or {})
        messages = [f"{time.strftime('%H:%M:%S', time.localtime(m['at']))} {m['text']}"
                    for m in reversed(state.messages)]
        statuses = collections.Counter((r or {}).get("status") for r in state.results.values())
    context = [
        f"Listing: {lst.get('dungeon') or 'none'}" + (f" +{lst['key']}" if lst.get("key") else "")
        + f" (region {lst.get('region', '?')})",
        f"Lookups: {dict(statuses) or 'none'}",
        f"API: {rate.get('pointsSpentThisHour', '?')}/{rate.get('limitPerHour', '?')} points this hour, "
        f"{rate.get('databasePointsSpentThisHour', '?')}/{rate.get('databaseLimitPerHour', '?')} database points",
    ]
    return context, messages


def build_report():
    context, messages = report_context()
    return report.build(updates.current_version(), context, messages)


def contact():
    """The player's Discord name, sent with their error reports. Empty unless they typed one."""
    return window.get_setting("contact", "")


def save_contact(text):
    name = report.clean_contact(text)
    if name != contact():
        window.set_setting("contact", name)
    return name


AUTO_REPORTS_PER_SESSION = 10   # never flood the developer's channel from one computer


def send_error_report(error, automatic):
    """Sends one error (short report, no log) to the developer. Returns (ok, message)."""
    context, _ = report_context()
    text = report.build_single(updates.current_version(), context, error)
    ok, message = report.send(text, updates.current_version(),
                              note="Sent automatically" if automatic else "Sent with one click",
                              contact=contact())
    report.mark_sent(error, "sent" if ok else f"failed: {message}")
    state.log(f"Error report {'sent' if ok else 'not sent'}: {message}")
    return ok, message


_auto_sent = 0


def on_new_error(error):
    """Sends new errors automatically when the player chose that; otherwise the window asks."""
    global _auto_sent
    if not (report.RELAY_URL and window.get_setting("autoReport", False)):
        return
    if report.already_sent(error) or _auto_sent >= AUTO_REPORTS_PER_SESSION:
        report.mark_sent(error, "sent" if report.already_sent(error) else "skipped")
        return
    _auto_sent += 1
    threading.Thread(target=send_error_report, args=(dict(error), True), daemon=True).start()


report.on_new_error = on_new_error


def retry_waiting():
    """Re-queues lookups that were paused by the hourly API limit once it has reset."""
    while True:
        time.sleep(5)
        now = time.time()
        with state.lock:
            due = [(k, job) for k, (at, job) in state.waiting.items() if at <= now]
            current = {result_key(m, (state.listing or {}).get("encounterId"), (state.listing or {}).get("key"))
                       for m in state.members}
            for k, _ in due:
                del state.waiting[k]
                status = (state.results.get(k) or {}).get("status")
                if k in current and status != "done":
                    state.results[k] = {"status": "pending"}
                elif k not in current and status == "waiting":
                    # They left the list before the reset. Forget the "waiting", or they'd keep it
                    # (and never be looked up) when they apply again.
                    del state.results[k]
                elif k not in current and status == "done":
                    state.results[k]["refill"] = True  # numbers still missing: fetched if they come back
        for k, job in due:
            if k in current:  # skip applicants who are gone
                queue_job(1, job)




def worker(lk):
    while True:
        _, _, job = work.get()
        kind, args = job[0], job[1:]
        if kind == "lookup":
            if not args[3]:  # no dungeon (listing ended)
                continue
            do_lookup(lk, *args)
        # Copy once the queue is empty, so the clipboard isn't rewritten for every player.
        if work.empty():
            copy_for_wow()
        try:
            state.rate = lk.refresh_rate()
        except Exception as e:
            state.log(f"Could not check the hourly API limit: {e}")


SAVE_CHECK_EVERY = 5  # seconds between checks for new lookups to write to disk


def keep_saving(lk):
    """Writes new lookups to disk beside the lookups: as soon as none are waiting, or every minute
    while they keep coming. (With thousands of players saved, writing takes a second or two;
    done after every lookup, it held up each player behind it in the queue.)"""
    while True:
        time.sleep(SAVE_CHECK_EVERY)
        try:
            lk.cache.save(idle=work.empty())
        except Exception as e:
            state.log(f"Could not save lookups: {e}")


def save_lookups():
    """Writes lookups that aren't on disk yet, when PugLogs closes: from the window's closing
    event (on a Mac, Quit skips atexit) and from atexit. The second time, nothing is left to write."""
    if _lookup:
        try:
            _lookup.cache.save()
        except Exception as e:
            print(f"Could not save lookups: {e}", flush=True)


def last_error_for_window():
    error = report.last_error()
    if not error:
        return None
    return {"message": report.message(error), "where": report._redact(error["where"]),
            "at": error["at"], "sent": error["sent"]}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/copy":
                reply = {"copied": copy_for_wow(force=True)}
            elif self.path == "/api/setup":
                ok, error = set_up_api_client(str(body.get("clientId", "")).strip(),
                                              str(body.get("secret", "")).strip())
                reply = {"ok": ok, "error": error}
            elif self.path == "/api/setup/open":
                with state.lock:
                    state.setup_requested = True
                reply = {"ok": True}
            elif self.path == "/api/setup/close":
                with state.lock:
                    state.setup_requested = False
                reply = {"ok": True}
            elif self.path == "/api/wowdir":
                reply = choose_wow_dir(body.get("path"))
            elif self.path == "/api/report":
                copied, path = report.save_and_copy(build_report())
                reply = {"copied": copied, "path": path}
            elif self.path == "/api/report/github":
                copied, path = report.save_and_copy(build_report())
                url = report.github_issue_url(updates.current_version())
                webbrowser.open(url)
                reply = {"copied": copied, "path": path, "url": url}
            elif self.path == "/api/report/last":
                error = report.last_error()
                if not error:
                    reply = {"ok": False, "message": "No error to send."}
                elif body.get("action") == "dismiss":
                    report.mark_sent(error, "skipped")
                    reply = {"ok": True, "message": ""}
                else:
                    if "contact" in body:
                        save_contact(body["contact"])
                    ok, message = send_error_report(error, automatic=False)
                    reply = {"ok": ok, "message": message}
            elif self.path == "/api/contact":
                reply = {"contact": save_contact(body.get("contact"))}
            elif self.path == "/api/message":
                reply = {"ok": bool(report.DISCORD_URL) and webbrowser.open(report.DISCORD_URL)}
            elif self.path == "/api/autoreport":
                window.set_setting("autoReport", bool(body["on"]))
                error = report.last_error()
                if body["on"] and error and not error["sent"]:
                    threading.Thread(target=send_error_report, args=(error, True), daemon=True).start()
                reply = {"autoReport": bool(body["on"])}
            elif self.path == "/api/report/send":
                text = build_report()
                report.save_and_copy(text)
                ok, message = report.send(text, updates.current_version(),
                                          str(body.get("note", "")), save_contact(body.get("contact")))
                state.log(f"Error report {'sent' if ok else 'not sent'}: {message}")
                reply = {"ok": ok, "message": message}
            elif self.path == "/api/update":
                reply = {"started": start_update()}
            elif self.path == "/api/sort":
                value = body.get("value") if body.get("value") in ("applied", "role", "rating", "log") else "applied"
                window.set_setting("sortBy", value)
                with state.lock:
                    state.sort_by = value
                reply = {"sortBy": value}
            elif self.path == "/api/classcolors":
                value = "name" if body.get("value") == "name" else "dot"
                window.set_setting("classColors", value)
                reply = {"classColors": value}
            elif self.path == "/api/refresh":
                reply = {"ok": refresh_player(str(body.get("resultKey", "")))}
            elif self.path == "/api/keepdays":
                days = min(365, max(1, int(body["days"])))
                window.set_setting("keepDays", days)
                lookup.set_keep_days(days)
                reply = {"keepDays": days}
            elif self.path == "/api/metrics":
                lookup.set_metrics(body.get("metrics") or {})
                window.set_setting("metrics", lookup.METRICS)
                reply = {"metrics": lookup.METRICS}
            elif self.path == "/api/priority":
                lookup.set_priority(body["on"])
                window.set_setting("priority", lookup.PRIORITY)
                reply = {"priority": lookup.PRIORITY}
            elif self.path == "/api/prioritymobs":
                # {"dungeonId": 12993, "names": [...]}; names null = PugLogs' own list again
                lists = priority.custom()
                lists.pop(str(int(body["dungeonId"])), None)
                if body.get("names") is not None:
                    lists[str(int(body["dungeonId"]))] = body["names"]
                window.set_setting("priorityMobs", priority.set_custom(lists))
                for result in list(state.results.values()):
                    lookup.fill_priority(result)
                _syncer.mobs_changed()
                reply = sync_snapshot()
            elif self.path == "/api/specicons":
                window.set_setting("specIcons", bool(body["on"]))
                reply = {"specIcons": bool(body["on"])}
            elif self.path == "/api/filters":
                reply = {"filters": set_filters(body)}
            elif self.path == "/api/ontop":
                window.set_on_top(bool(body["on"]))
                reply = {"onTop": window.is_on_top()}
            elif self.path == "/api/autocopy":
                with state.lock:
                    state.auto_copy = bool(body["on"])
                if state.auto_copy:
                    copy_for_wow(force=True)
                reply = {"autoCopy": state.auto_copy}
            elif self.path == "/api/show":
                # PugLogs was started again (show_running_copy): this window comes forward instead.
                reply = {"shown": window.bring_to_front()}
            elif self.path == "/api/sync/config":
                _syncer.set_config(body)
                reply = sync_snapshot()
            elif self.path == "/api/sync/start":
                cfg = body if isinstance(body, dict) and body else None
                started = _syncer.start(cfg)
                reply = {"started": started, **sync_snapshot()}
            elif self.path == "/api/sync/dungeon":
                did = int(body["dungeonId"])
                started = _syncer.start(only_dungeons=[did])
                reply = {"started": started, **sync_snapshot()}
            elif self.path == "/api/sync/priority":
                started = _syncer.start(body or None, priority_only=True)
                reply = {"started": started, **sync_snapshot()}
            elif self.path == "/api/sync/stop":
                _syncer.stop()
                reply = sync_snapshot()
            else:
                self.send_error(404)
                return
        except (ValueError, KeyError):
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(reply).encode())

    def do_GET(self):
        if self.path == "/api/state":
            body = json.dumps(state.snapshot()).encode()
            ctype = "application/json"
        elif self.path == "/api/sync":
            body = json.dumps(sync_snapshot()).encode()
            ctype = "application/json"
        elif self.path in ("/", "/index.html"):
            with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                body = f.read()
            ctype = "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


_services_started = False
_screenshots = None
_inbox = None
_lookup = None
_syncer = sync.Syncer(lambda: wcl.Client(), find_wow_dir, log=state.log)


def sync_snapshot():
    snap = _syncer.snapshot()
    rate = snap["status"].get("rate") or (_lookup.estimated_rate() if _lookup else state.rate) or {}
    db_limit = rate.get("databaseLimitPerHour")
    if db_limit:
        snap["estimate"] = _syncer.estimate(snap["config"], db_limit, snap["coverage"])
        snap["dbLimitPerHour"] = db_limit
    return snap


def start_services():
    """Logs in to Warcraft Logs and starts looking applicants up. Raises MissingCredentials
    if no API client is set up yet."""
    global _services_started, _lookup, _inbox
    if _services_started:
        return
    lk = _lookup = lookup.Lookup(log=state.log)
    state.rate = lk.refresh_rate()
    _syncer.on_rate = lk.share_rate
    _services_started = True
    with state.lock:
        state.setup_needed = False
    threading.Thread(target=worker, args=(lk,), daemon=True).start()
    threading.Thread(target=keep_saving, args=(lk,), daemon=True).start()
    atexit.register(save_lookups)
    threading.Thread(target=retry_waiting, daemon=True).start()
    _syncer.start_scheduler()
    _inbox = inbox.Inbox(_screenshots, on_page, state.log)
    _inbox.set_own(_own_shots)
    _inbox.start()
    state.log(f"Watching {_screenshots}")


_own_shots = []


def on_addon_shots(times):
    """The times of the screenshots the addon took itself (read from its saved file at /reload
    and logout): any of them still in the folder with no code in it is deleted."""
    global _own_shots
    _own_shots = times
    if _inbox:
        _inbox.set_own(times)


def on_update_available(version, url, installer_url=None):
    with state.lock:
        state.update = {"version": version, "url": url, "status": None,
                        "canUpdate": bool(installer_url) and updates.can_update_in_place()}
        state.update_installer = installer_url
    state.log(f"PugLogs {version} is available")


def start_update():
    """From the window's "Update now" button: download and install, then restart."""
    with state.lock:
        update, url = state.update, getattr(state, "update_installer", None)
        if not update or not update.get("canUpdate") or not url or update.get("status"):
            return False
        update["status"] = "Starting..."

    def progress(text):
        with state.lock:
            state.update["status"] = text

    def run():
        try:
            updates.install(url, progress, quit_app=lambda: os._exit(0))
        except Exception as e:
            with state.lock:
                state.update["status"] = None
                state.update["error"] = f"Update failed ({e}). Download it from the page instead."
            state.log(f"Update failed: {e}")

    threading.Thread(target=run, daemon=True).start()
    return True


def set_up_api_client(client_id, secret):
    """From the setup page: checks the API client works, saves it and starts PugLogs."""
    if not client_id or not secret:
        return False, "Fill in both the Client ID and the Client Secret."
    try:
        wcl.Client(client_id, secret).rate_limit()
    except wcl.WCLError as e:
        return False, f"Warcraft Logs didn't accept these: {e}"
    except OSError as e:
        return False, f"Couldn't reach Warcraft Logs: {e}"
    wcl.save_credentials(client_id, secret)
    if _screenshots is None:
        return True, None  # saved; PugLogs starts once the WoW folder is chosen
    try:
        if _services_started:
            _lookup.client = wcl.Client(client_id, secret)  # a changed key, used from now on
            state.rate = _lookup.refresh_rate(force=True)
        else:
            start_services()
    except wcl.WCLError as e:
        return False, str(e)
    with state.lock:
        state.setup_requested = False
    state.log("API client saved - PugLogs is ready")
    return True, None


HEADLESS = "--no-window" in sys.argv or "--no-browser" in sys.argv  # server only (tests)
LOG_FILE = report.LOG_FILE


_watching_errors = False


def use_wow_dir(wow_dir):
    """Everything that needs the WoW folder: install the addon, then start PugLogs or the
    API key setup."""
    global _screenshots
    _screenshots = os.path.join(wow_dir, "Screenshots")
    with state.lock:
        state.wow_missing = False
    installer.install(wow_dir, log=state.log)
    sync.keep_synced_data(wow_dir, log=state.log)
    global _watching_errors
    if not _watching_errors:
        _watching_errors = True
        addonerrors.watch(wow_dir, log=state.log, on_shots=on_addon_shots)
    try:
        start_services()
    except wcl.MissingCredentials:
        with state.lock:
            state.setup_needed = True
        state.log("Set up your Warcraft Logs API client in the PugLogs window")
    except wcl.ServiceUnavailable as e:
        # Their side, not the API client: keep trying in the background instead of asking for a key.
        state.log(f"{e} - PugLogs keeps trying every minute, nothing to do on your side")
        threading.Thread(target=retry_start_services, daemon=True).start()
    except wcl.WCLError as e:
        with state.lock:
            state.setup_needed = True
        state.log(f"Warcraft Logs login failed ({e}) - check your API client in the PugLogs window")


RETRY_LOGIN_EVERY = 60


def retry_start_services():
    """Warcraft Logs was down at startup: try again every minute until it answers."""
    while not _services_started:
        time.sleep(RETRY_LOGIN_EVERY)
        try:
            start_services()
            state.log("Warcraft Logs is back - PugLogs is running")
            return
        except wcl.ServiceUnavailable:
            continue
        except wcl.WCLError as e:
            with state.lock:
                state.setup_needed = True
            state.log(f"Warcraft Logs login failed ({e}) - check your API client in the PugLogs window")
            return


def choose_wow_dir(typed_path=None):
    """From the window: the user picks (or types) their WoW folder."""
    path = typed_path or window.choose_folder()
    if not path:
        return {"ok": False, "error": None}  # cancelled
    retail = wowdir.normalize(path)
    if not retail:
        return {"ok": False, "error": f"That doesn't look like a World of Warcraft folder: {path}. "
                                      "Choose the folder that contains _retail_."}
    wcl.save_values({"WOW_DIR": retail})
    state.log(f"Using the World of Warcraft folder {retail}")
    use_wow_dir(retail)
    return {"ok": True, "path": retail}


def show_running_copy():
    """True if the program on PugLogs' port is PugLogs and it showed its window. Then this start
    is a second one, such as a click on the Dock icon while PugLogs runs from Terminal."""
    try:
        connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
        try:
            connection.request("POST", "/api/show", body=b"{}", headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status == 200 and json.loads(response.read()).get("shown") is True
        finally:
            connection.close()
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False


def main():
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        if show_running_copy():
            print("PugLogs is already running: its window is in front now.", flush=True)
            return
        sys.exit("PugLogs is already running - look for its window.\n\n"
                 f"(If it isn't, another program is using port {PORT}; "
                 "set PUGLOGS_PORT to another number.)")
    wow_dir = find_wow_dir()
    if wow_dir:
        use_wow_dir(wow_dir)
    else:
        with state.lock:
            state.wow_missing = True
        state.log("Couldn't find World of Warcraft - choose its folder in the PugLogs window")
    url = f"http://127.0.0.1:{PORT}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    updates.start(on_update_available)
    print("PugLogs is running. Close its window to stop it.", flush=True)
    if not HEADLESS and window.show(url, log=state.log, on_close=save_lookups):
        return  # the window was closed: quit
    if not HEADLESS:
        state.log("PugLogs is running in your web browser. To stop it, close this program "
                  "(Windows: Task Manager > PugLogs).")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def run():
    report.install_hooks()
    if getattr(sys, "frozen", False):
        # The packaged app has no console: keep a log file for troubleshooting.
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        report.rotate_log()
        try:
            log = open(LOG_FILE, "w", encoding="utf-8", buffering=1)
        except OSError:  # Windows: another PugLogs may hold the file open
            log = open(LOG_FILE + f".{os.getpid()}", "w", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log
    if "--selftest" in sys.argv:
        print("window engine OK:", window.self_test(), flush=True)
        return
    try:
        main()
    except SystemExit as e:
        if isinstance(e.code, str) and not HEADLESS and window.show_error(e.code):
            sys.exit(1)
        raise


if __name__ == "__main__":
    run()
