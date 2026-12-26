"""companion/app.py: a player the hourly Warcraft Logs limit kept waiting, who left the applicant
list before the limit reset, is looked up when they apply again. (The retry was dropped but the
"waiting" stayed, so they showed "wait 20:44" until the app was restarted.) The same for a player
whose extra numbers were left out at the limit.
Run with the app's Python: companion/.venv/bin/python tests/test_waiting.py"""
import os
import sys
import time

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))
sys.argv = [sys.argv[0], "--no-window"]

import export  # noqa: E402

export.copy = lambda text: None  # never the real clipboard
export.copy_then_restore = lambda text, recopy=False: True

import app  # noqa: E402
import lookup  # noqa: E402
import payload  # noqa: E402

lookup.set_metrics({"TANK": ["dps"], "HEALER": ["hps"], "DAMAGER": ["dps"]})  # not your Settings
app.state.filters = app.load_filters({})


def applicants(batch, names):
    head = "\t".join(["PL2", batch, "1", "1", "eu", "12923", "0", "Voidscar Arena", "", "0"])
    lines = ["\t".join([str(i), name, "silvermoon", "8", "D", "700", "3000", "1", ""]) for i, name in enumerate(names, 1)]
    app.on_page(payload.parse("\n".join([head] + lines)))


def queued():
    jobs = []
    while not app.work.empty():
        jobs.append(app.work.get_nowait()[2])
    return jobs


def reset_comes():
    """One round of app.retry_waiting (it sleeps 5 seconds between rounds, forever)."""
    class Done(Exception):
        pass

    rounds = []

    def sleep(seconds):
        rounds.append(seconds)
        if len(rounds) > 1:
            raise Done

    real, app.time.sleep = app.time.sleep, sleep
    try:
        app.retry_waiting()
    except Done:
        pass
    finally:
        app.time.sleep = real


# Alpha and Bravo apply while the hourly limit is used up: Alpha waits for the reset, Bravo is
# shown with the main number only (the extra ones are fetched after the reset).
applicants("1-1", ["Alpha", "Bravo"])
jobs = {job[2].name: job for job in queued()}
assert set(jobs) == {"Alpha", "Bravo"}, jobs
alpha, bravo = jobs["Alpha"][1], jobs["Bravo"][1]
due = time.time() - 1
app.state.results[alpha] = {"status": "waiting", "retryAt": due, "why": "database"}
app.state.results[bravo] = {"status": "done", "partial": True, "featured": None, "lookedUpAt": time.time()}
app.state.waiting[alpha] = (due, jobs["Alpha"])
app.state.waiting[bravo] = (due, jobs["Bravo"])

# Both leave the list, then the limit resets: nothing to look up right now.
applicants("1-2", [])
reset_comes()
assert not queued(), "players who left aren't looked up"
assert not app.state.waiting, "the retries are done with"

# They apply again: both are looked up.
applicants("1-3", ["Alpha", "Bravo"])
again = {job[2].name for job in queued()}
assert "Alpha" in again, "a player who was waiting at the limit is looked up when they apply again"
assert app.state.results[alpha]["status"] == "pending", app.state.results[alpha]
assert "Bravo" in again, "a player with numbers left out gets them when they apply again"
assert app.state.results[bravo]["status"] == "done", "and keeps showing their run meanwhile"

# A player who stays on the list is looked up at the reset, as before.
app.state.results[alpha] = {"status": "waiting", "retryAt": due, "why": "database"}
app.state.waiting[alpha] = (due, jobs["Alpha"])
reset_comes()
assert [job[2].name for job in queued()] == ["Alpha"], "still on the list: looked up at the reset"
assert app.state.results[alpha]["status"] == "pending"
print("ok")
