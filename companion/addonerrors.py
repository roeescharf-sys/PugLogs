"""Lua errors from the PugLogs addon. The addon keeps its own errors in PugLogsDB.errors (see
PugLogs/ErrorLog.lua); WoW writes that to WTF/Account/<account>/SavedVariables/PugLogs.lua at
/reload and logout. This reads the file when it changes and passes new errors to report.record_text,
which sends them like the app's own errors (automatically only when the player chose that)."""
import glob
import json
import os
import re
import threading
import time

import report

SEEN_FILE = os.path.join(report.CONFIG_DIR, "addon-errors-seen.json")
CHECK_EVERY = 30   # seconds


class LuaParseError(ValueError):
    pass


_TOKEN = re.compile(r"""\s*(?:--[^\n]*\n\s*)*(
      "(?:[^"\\]|\\.)*"            # string
    | -?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?
    | true | false | nil
    | [{}\[\]=,;]
    | [A-Za-z_][A-Za-z0-9_]*
)""", re.X | re.S)

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'", "\n": "\n", "a": "\a",
            "b": "\b", "f": "\f", "v": "\v"}


def _unquote(s):
    """A Lua string literal's value. \\ddd escapes are bytes (WoW writes UTF-8), so build bytes."""
    out, i = bytearray(), 1
    while i < len(s) - 1:
        c = s[i]
        if c == "\\":
            n = s[i + 1]
            if n.isdigit():
                digits = re.match(r"\d{1,3}", s[i + 1:]).group()
                out.append(int(digits) & 0xFF)
                i += 1 + len(digits)
                continue
            out += _ESCAPES.get(n, n).encode("utf-8")
            i += 2
        else:
            out += c.encode("utf-8")
            i += 1
    return out.decode("utf-8", "replace")


def parse_saved_variables(text):
    """The values in a SavedVariables file (name = value lines) as a dict of Python values."""
    tokens = [m.group(1) for m in _TOKEN.finditer(text)]
    pos = 0

    def take():
        nonlocal pos
        if pos >= len(tokens):
            raise LuaParseError("unexpected end of file")
        pos += 1
        return tokens[pos - 1]

    def value():
        t = take()
        if t == "{":
            return table()
        if t.startswith('"'):
            return _unquote(t)
        if t in ("true", "false"):
            return t == "true"
        if t == "nil":
            return None
        try:
            return float(t) if any(c in t for c in ".eE") else int(t)
        except ValueError:
            raise LuaParseError(f"unexpected {t!r}") from None

    def table():
        nonlocal pos
        result, array = {}, []
        while True:
            t = tokens[pos] if pos < len(tokens) else None
            if t is None:
                raise LuaParseError("unclosed table")
            if t == "}":
                pos += 1
                break
            if t == "[":
                pos += 1
                key = value()
                if take() != "]" or take() != "=":
                    raise LuaParseError("bad table key")
                result[key] = value()
            elif pos + 1 < len(tokens) and tokens[pos + 1] == "=" and re.match(r"[A-Za-z_]", t):
                pos += 2
                result[t] = value()
            else:
                array.append(value())
            if pos < len(tokens) and tokens[pos] in (",", ";"):
                pos += 1
        if array and not result:
            return array
        for i, v in enumerate(array, 1):
            result[i] = v
        return result

    out = {}
    while pos < len(tokens):
        name = take()
        if take() != "=":
            raise LuaParseError(f"expected = after {name}")
        out[name] = value()
    return out


def as_list(value):
    """Lua arrays come back as lists, or as {1: ..., 2: ...} when WoW wrote explicit keys."""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value[k] for k in sorted(k for k in value if isinstance(k, int))]
    return []


def read_saved(path):
    """PugLogsDB from a SavedVariables file ({} if it isn't there)."""
    with open(path, encoding="utf-8", errors="replace") as f:
        data = parse_saved_variables(f.read())
    db = data.get("PugLogsDB")
    return db if isinstance(db, dict) else {}


def errors_in(db):
    return [e for e in as_list(db.get("errors"))
            if isinstance(e, dict) and isinstance(e.get("message"), str)]


def read_errors(path):
    return errors_in(read_saved(path))


def signature(entry):
    """The same error = same message (it starts with file:line) in the same addon version.
    Numbers inside the message other than the line number are ignored (counts, ids)."""
    msg = entry["message"]
    head, _, rest = msg.partition(": ")
    rest = re.sub(r"\d+", "N", rest)
    return f"lua {entry.get('version', '?')} {head}: {rest}"[:400]


def details(entry):
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(entry.get("last") or 0))
    lines = [
        f"Lua error in the PugLogs addon {entry.get('version', '?')} (WoW {entry.get('build', '?')})",
        f"Seen {entry.get('count', 1)} time(s), last {when}",
        entry["message"],
    ]
    if entry.get("stack"):
        lines += ["Stack:", entry["stack"].rstrip()]
    return "\n".join(lines)


_shots = {}  # SavedVariables file -> times of the screenshots the addon took (PugLogsDB.shots)


def _load_seen():
    try:
        with open(SEEN_FILE, encoding="utf-8") as f:
            return set(json.load(f))
    except (OSError, ValueError):
        return set()


def _save_seen(seen):
    os.makedirs(report.CONFIG_DIR, exist_ok=True)
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen)[-500:], f)


def check(wow_dir, seen, mtimes, log=print, on_shots=None):
    """Reads changed SavedVariables files; records errors not seen before. Returns how many.
    on_shots: called with the times of the screenshots the addon took (PugLogsDB.shots, all
    accounts together) when a file changed, so leftover ones can be deleted (inbox.set_own)."""
    new = 0
    changed = False
    for path in glob.glob(os.path.join(wow_dir, "WTF", "Account", "*", "SavedVariables", "PugLogs.lua")):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if mtimes.get(path) == mtime:
            continue
        mtimes[path] = mtime
        try:
            db = read_saved(path)
        except (OSError, LuaParseError) as e:
            log(f"Could not read the addon's saved errors: {e}")
            continue
        changed = True
        _shots[path] = [t for t in as_list(db.get("shots")) if isinstance(t, (int, float))]
        for entry in errors_in(db):
            sig = signature(entry)
            if sig in seen:
                continue
            seen.add(sig)
            new += 1
            report.record_text("playing WoW (PugLogs addon)", details(entry), sig)
    if new:
        _save_seen(seen)
    if changed and on_shots:
        on_shots([t for times in _shots.values() for t in times])
    return new


def watch(wow_dir, log=print, on_shots=None):
    """Checks every CHECK_EVERY seconds, in a background thread."""
    def run():
        seen, mtimes = _load_seen(), {}
        while True:
            try:
                check(wow_dir, seen, mtimes, log, on_shots)
            except Exception:
                report.record("reading the addon's saved errors")
            time.sleep(CHECK_EVERY)
    threading.Thread(target=run, name="addon errors", daemon=True).start()
