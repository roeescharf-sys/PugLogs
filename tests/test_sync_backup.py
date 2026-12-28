"""An addon update through CurseForge or Wago replaces the user's synced data with the empty file in
the download. The app keeps a copy of each user's own data and puts it back."""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import sync

EMPTY = "-- Populated by PugLogs Sync (no synced data yet).\nlocal _, ns = ...\n\nns.SyncedLogs = nil\n"
META = {"syncedAt": 1798300000, "region": "EU", "minKey": 21}
MAGE = ["ownxx-tarren-mill|D|23|1|1737|444360|98|Frost|1797627161|dps"]
PRIEST = ["alice-kazzak|H|22|1|1800|250000|90|Holy|1797627161|hps"]


def setup():
    """A WoW folder with the addon as downloaded, and no copy kept yet."""
    tmp = tempfile.mkdtemp()
    sync.BACKUP_FILE = os.path.join(tmp, "config", "synced-logs.lua")
    sync.STATE_FILE = os.path.join(tmp, "config", "sync-state.json")  # (priority.db is beside it)
    path = sync.addon_data_path(tmp)
    os.makedirs(os.path.dirname(path))
    write(path, EMPTY)
    return tmp, path


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def test_never_synced():
    wow, path = setup()
    assert sync.keep_synced_data(wow) is None
    assert read(path) == EMPTY and not os.path.exists(sync.BACKUP_FILE)
    assert sync.keep_synced_data(None) is None
    assert sync.keep_synced_data(tempfile.mkdtemp()) is None  # addon not installed


def test_restored_after_update():
    wow, path = setup()
    sync.write_synced_lua(wow, {12993: MAGE}, META)
    synced = read(path)
    write(path, EMPTY)  # the addon update
    messages = []
    assert sync.keep_synced_data(wow, messages.append) == "restored"
    assert read(path) == synced
    assert len(messages) == 1 and "/reload" in messages[0]
    assert sync.keep_synced_data(wow, messages.append) is None  # and only once
    assert len(messages) == 1


def test_data_from_before_this_version():
    """Synced with 0.10.0, which kept no copy: the first start keeps one."""
    wow, path = setup()
    synced = sync.render_lua({12993: MAGE}, META)
    write(path, synced)
    assert sync.keep_synced_data(wow) == "saved"
    write(path, EMPTY)
    assert sync.keep_synced_data(wow) == "restored"
    assert read(path) == synced


def test_newer_data_is_never_replaced():
    wow, path = setup()
    sync.write_synced_lua(wow, {12993: MAGE}, META)
    newer = sync.render_lua({12993: MAGE, 12825: PRIEST}, META)
    write(path, newer)
    assert sync.keep_synced_data(wow) == "saved"
    assert read(path) == newer == read(sync.BACKUP_FILE)


def test_cut_off_file():
    wow, path = setup()
    sync.write_synced_lua(wow, {12993: MAGE}, META)
    synced = read(path)
    write(path, synced[:len(synced) // 2])
    assert sync.keep_synced_data(wow) == "restored"
    assert read(path) == synced


def test_sync_right_after_update():
    """One dungeon synced before the app put the data back: the other dungeons stay."""
    wow, path = setup()
    sync.write_synced_lua(wow, {12993: MAGE}, META)
    write(path, EMPTY)
    sync.write_synced_lua(wow, {12825: PRIEST}, META)
    assert set(sync.read_existing_dungeons(wow)) == {12993, 12825}
    assert read(path) == read(sync.BACKUP_FILE)


def test_running_app_restores():
    """The app checks by itself while it runs (no call from outside)."""
    wow, path = setup()
    sync.write_synced_lua(wow, {12993: MAGE}, META)
    synced = read(path)
    write(path, EMPTY)
    syncer = sync.Syncer(lambda: None, lambda: wow)
    syncer._config["autoEveryHours"] = 0

    class Stop(BaseException):
        pass

    naps = []

    def sleep(seconds):
        naps.append(seconds)
        if len(naps) > 1:
            raise Stop

    real, sync.time.sleep = sync.time.sleep, sleep
    try:
        syncer._scheduler_loop()
    except Stop:
        pass
    finally:
        sync.time.sleep = real
    assert read(path) == synced


def test_download_ships_the_empty_file():
    """What users download has no one's data in it."""
    r = subprocess.run(["git", "-C", ROOT, "show", "HEAD:PugLogs/Data/SyncedLogs.lua"], capture_output=True)
    if r.returncode == 0:
        assert b"ns.SyncedLogs = nil" in r.stdout and len(r.stdout) < 500


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("ok")
