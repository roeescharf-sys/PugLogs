"""companion/addonerrors.py: reads the addon's saved Lua errors and reports each new one once.
Run with the app's Python: companion/.venv/bin/python tests/test_addonerrors.py"""
import os
import sys
import tempfile

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "companion"))

import addonerrors  # noqa: E402
import report  # noqa: E402

# As WoW writes it: comments after array items, escaped newlines and quotes, UTF-8 names.
SAVED = r'''
PugLogsDB = {
["live"] = true,
["players"] = {
["Tvknochén-Blackhand"] = {
["mark"] = "G",
["note"] = "said \"hi\"",
},
},
["errors"] = {
{
["message"] = "Interface/AddOns/PugLogs/Live.lua:120: attempt to compare nil with number",
["stack"] = "[PugLogs/Live.lua]:120: in function <Live>\n[C]: in function 'pcall'",
["count"] = 3,
["first"] = 1762000000,
["last"] = 1762003600,
["version"] = "0.9.19",
["build"] = "12.0.5",
}, -- [1]
{
["message"] = "ADDON_ACTION_FORBIDDEN: PugLogs called InviteUnit()",
["stack"] = "",
["count"] = 1,
["last"] = 1762003600,
["version"] = "0.9.19",
}, -- [2]
},
["scale"] = 0.9,
}
PugLogsAppInstalled = nil
'''


def main():
    data = addonerrors.parse_saved_variables(SAVED)
    db = data["PugLogsDB"]
    assert db["live"] is True and db["scale"] == 0.9
    assert db["players"]["Tvknochén-Blackhand"]["note"] == 'said "hi"'
    assert data["PugLogsAppInstalled"] is None

    with tempfile.TemporaryDirectory() as wow:
        folder = os.path.join(wow, "WTF", "Account", "123#1", "SavedVariables")
        os.makedirs(folder)
        path = os.path.join(folder, "PugLogs.lua")
        with open(path, "w", encoding="utf-8") as f:
            f.write(SAVED)

        errors = addonerrors.read_errors(path)
        assert len(errors) == 2
        assert errors[0]["stack"].splitlines()[1] == "[C]: in function 'pcall'"

        recorded = []
        report.record_text = lambda where, details, sig: recorded.append((where, details, sig))
        addonerrors._save_seen = lambda seen: None
        seen, mtimes = set(), {}

        assert addonerrors.check(wow, seen, mtimes) == 2
        where, details, sig = recorded[0]
        assert "PugLogs addon 0.9.19" in details and "Seen 3 time(s)" in details
        assert "Live.lua:120" in details and "[C]: in function 'pcall'" in details
        assert sig.startswith("lua 0.9.19 Interface/AddOns/PugLogs/Live.lua:120:")

        # Unchanged file: not read again. Changed file, same errors: not reported again.
        assert addonerrors.check(wow, seen, mtimes) == 0
        os.utime(path, (1, 1))
        assert addonerrors.check(wow, seen, mtimes) == 0
        assert len(recorded) == 2

        # The same error in a new addon version is new.
        with open(path, "w", encoding="utf-8") as f:
            f.write(SAVED.replace("0.9.19", "0.9.20"))
        os.utime(path, (2, 2))
        assert addonerrors.check(wow, seen, mtimes) == 2

        # A broken file is logged, not raised.
        with open(path, "w", encoding="utf-8") as f:
            f.write("PugLogsDB = { [\"errors\"] = {")
        os.utime(path, (3, 3))
        logged = []
        assert addonerrors.check(wow, seen, mtimes, log=logged.append) == 0
        assert logged and "Could not read" in logged[0]

    # Counts and ids inside the message don't make a new error; the line number does.
    a = {"message": "PugLogs/Panel.lua:88: bad row 12 of 40", "version": "1"}
    b = {"message": "PugLogs/Panel.lua:88: bad row 3 of 41", "version": "1"}
    c = {"message": "PugLogs/Panel.lua:89: bad row 3 of 41", "version": "1"}
    assert addonerrors.signature(a) == addonerrors.signature(b) != addonerrors.signature(c)
    print("ok test_addonerrors.py")


if __name__ == "__main__":
    main()
