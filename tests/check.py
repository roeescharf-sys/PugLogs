"""Checks the PugLogs addon outside WoW. Every change (and every automatic fix) must pass this.

    tests/.venv/bin/python tests/check.py            all checks
    tests/.venv/bin/python tests/check.py --no-lint  skip the WoW API lint (no Node/network)
    tests/.venv/bin/python tests/check.py --update-baseline
                                                     accept today's lint findings as known

1. Syntax: every addon file compiles as Lua 5.1 (WoW's Lua).
2. Load: every file runs in .toc order in a stand-in WoW (tests/wowenv.lua), then the start-up
   events fire (ADDON_LOADED, PLAYER_LOGIN, PLAYER_ENTERING_WORLD) and timers run once.
3. Tests: every tests/test_*.lua file runs in that same loaded addon.
4. App: every companion/*.py compiles and imports with the app's Python (companion/.venv), and
   every tests/test_*.py runs with it.
5. Lint: hated-wow-mcp checks the .toc and every file against the current retail API. Findings
   already in tests/lint-baseline.json are known (several are false alarms: the tool doesn't know
   globals Blizzard defines in Lua, like GetCVar); only new ones fail.
"""
import json
import os
import re
import subprocess
import sys

from lupa import lua51

ROOT = os.environ.get("PUGLOGS_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "PugLogs")
TESTS = os.path.join(ROOT, "tests")
BASELINE = os.path.join(TESTS, "lint-baseline.json")
MCP = ["npx", "-y", "hated-wow-mcp@0.8.0"]

failures = []


def fail(what):
    failures.append(what)
    print(f"  FAIL {what}")


def toc_files():
    files = []
    with open(os.path.join(ADDON, "PugLogs.toc"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                files.append(line.replace("\\", "/"))
    return files


def read(rel):
    with open(os.path.join(ADDON, rel), encoding="utf-8") as f:
        return f.read()


def check_syntax(files):
    print("Syntax (Lua 5.1)")
    lua = lua51.LuaRuntime()
    compile_ = lua.eval("function(src, name) local f, err = loadstring(src, name) return err end")
    for rel in files:
        if rel.endswith(".lua"):
            err = compile_(read(rel), "@PugLogs/" + rel)
            if err:
                fail(f"syntax: {err}")


def load_addon(files):
    """A fresh stand-in WoW with the whole addon loaded and started. Returns (lua, env, ns)."""
    lua = lua51.LuaRuntime(unpack_returned_tuples=True)
    with open(os.path.join(TESTS, "wowenv.lua"), encoding="utf-8") as f:
        env = lua.execute(f.read())
    ns = lua.table()
    run = lua.eval("""function(src, name, ns)
        local f, err = loadstring(src, name)
        if not f then return err end
        local ok, e = pcall(f, "PugLogs", ns)
        if not ok then return tostring(e) end
    end""")
    for rel in files:
        if rel.endswith(".lua"):
            err = run(read(rel), "@PugLogs/" + rel, ns)
            if err:
                fail(f"loading {rel}: {err}")
                return lua, env, ns
    start = lua.eval("""function(env)
        local steps = {
            function() env.Fire("ADDON_LOADED", "PugLogs") end,
            function() env.Fire("PLAYER_LOGIN") end,
            function() env.Fire("PLAYER_ENTERING_WORLD", true, false) end,
            function() env.RunTimers() end,
            function() env.Tick(0.1) end,
        }
        for i, step in ipairs(steps) do
            local ok, e = pcall(step)
            if not ok then return "start-up step " .. i .. ": " .. tostring(e) end
        end
    end""")
    err = start(env)
    if err:
        fail(err)
    return lua, env, ns


def check_load(files):
    print("Load and start-up in a stand-in WoW")
    load_addon(files)


def check_tests(files):
    print("Tests (tests/test_*.lua)")
    names = sorted(n for n in os.listdir(TESTS) if n.startswith("test_") and n.endswith(".lua"))
    for name in names:
        lua, env, ns = load_addon(files)
        with open(os.path.join(TESTS, name), encoding="utf-8") as f:
            src = f.read()
        run = lua.eval("""function(src, name, env, ns)
            local f, err = loadstring(src, name)
            if not f then return err end
            local ok, e = pcall(f, env, ns)
            if not ok then return tostring(e) end
        end""")
        err = run(src, "@tests/" + name, env, ns)
        if err:
            fail(f"{name}: {err}")
        else:
            print(f"  ok {name}")


def check_app():
    print("App (companion, Python)")
    python = os.path.join(ROOT, "companion", ".venv", "bin", "python")
    if not os.path.exists(python):  # a fix worktree has no venvs: use the main checkout's
        main_checkout = os.path.dirname(os.path.dirname(sys.prefix))   # <repo>/tests/.venv -> <repo>
        python = os.path.join(main_checkout, "companion", ".venv", "bin", "python")
    modules = sorted(n[:-3] for n in os.listdir(os.path.join(ROOT, "companion"))
                     if n.endswith(".py") and n != "build.py")
    code = "import sys; sys.argv = ['x', '--no-window']\n" + "".join(f"import {m}\n" for m in modules)
    r = subprocess.run([python, "-c", code], cwd=os.path.join(ROOT, "companion"),
                       capture_output=True, text=True, timeout=120)
    if r.returncode:
        fail(f"app modules don't import: {(r.stderr or r.stdout).strip().splitlines()[-1]}")
    for name in sorted(n for n in os.listdir(TESTS) if n.startswith("test_") and n.endswith(".py")):
        r = subprocess.run([python, os.path.join(TESTS, name)], capture_output=True, text=True, timeout=300,
                           env={**os.environ, "PUGLOGS_ROOT": ROOT})
        if r.returncode:
            fail(f"{name}: {(r.stderr or r.stdout).strip().splitlines()[-1]}")
        else:
            print(f"  ok {name}")


class Mcp:
    def __init__(self):
        environ = {**os.environ, "WOW_DEFAULT_FLAVOR": "mainline", "WOW_ADDON_PATH": ROOT}
        self.p = subprocess.Popen(MCP, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, env=environ)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "puglogs-check", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def rpc(self, method, params):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("hated-wow-mcp stopped")
            msg = json.loads(line)
            if msg.get("id") == self.n:
                return msg

    def call(self, tool, args):
        res = self.rpc("tools/call", {"name": tool, "arguments": args})["result"]
        text = res["content"][0]["text"]
        if res.get("isError"):
            raise RuntimeError(text)
        return text

    def close(self):
        self.p.kill()


FINDING = re.compile(r"^\s*(\d+)(?::\d+)?\s+(error|warning|info)\s+(\S+)", re.M)


def lint_findings(files):
    """Every finding as 'file | rule | the code on that line', so line moves don't matter."""
    found = []
    mcp = Mcp()
    try:
        text = mcp.call("wow_toc_validate", {"path": ADDON})
        for m in re.finditer(r"line (\d+)\s+(error|warning)\s+(.+)", text):
            found.append(f"PugLogs.toc | {m.group(2)} | {m.group(3).strip()}")
        for rel in files:
            if not rel.endswith(".lua") or rel.startswith("Libs/") or rel.startswith("Data/"):
                continue
            lines = read(rel).splitlines()
            text = mcp.call("wow_lua_lint", {"path": os.path.join(ADDON, rel)})
            for m in FINDING.finditer(text):
                if m.group(2) == "info":
                    continue
                code = lines[int(m.group(1)) - 1].strip() if int(m.group(1)) <= len(lines) else ""
                found.append(f"{rel} | {m.group(3)} | {code}")
    finally:
        mcp.close()
    return found


def check_lint(files, update):
    print("WoW API lint (hated-wow-mcp, retail)")
    try:
        found = lint_findings(files)
    except (OSError, RuntimeError) as e:
        fail(f"lint could not run: {e}")
        return
    if update:
        with open(BASELINE, "w", encoding="utf-8") as f:
            json.dump(sorted(set(found)), f, indent=1)
            f.write("\n")
        print(f"  baseline updated: {len(set(found))} known findings")
        return
    try:
        with open(BASELINE, encoding="utf-8") as f:
            known = set(json.load(f))
    except FileNotFoundError:
        known = set()
    for finding in sorted(set(found) - known):
        fail(f"new lint finding: {finding}")


def main():
    files = toc_files()
    for rel in files:
        if not os.path.exists(os.path.join(ADDON, rel)):
            fail(f".toc lists a missing file: {rel}")
    check_syntax(files)
    check_load(files)
    check_tests(files)
    check_app()
    if "--no-lint" not in sys.argv:
        check_lint(files, "--update-baseline" in sys.argv)
    print()
    if failures:
        print(f"{len(failures)} problem(s)")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()
