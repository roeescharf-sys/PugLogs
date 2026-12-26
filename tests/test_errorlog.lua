-- ErrorLog.lua: keeps PugLogs' own errors, ignores everyone else's, never breaks.
local env, ns = ...

local function Log(message, stack)
	C_Log.LogErrorMessage(("Lua Error: %s\n%s"):format(message, stack or ""))
end

local function Count()
	return #PugLogsDB.errors
end

assert(type(PugLogsDB.errors) == "table", "PugLogsDB.errors set up at ADDON_LOADED")
assert(Count() == 0, "starts empty")

-- Another addon's error: ignored.
Log("Interface/AddOns/Details/core.lua:10: attempt to index nil", "[Details/core.lua]:10: in function <x>")
assert(Count() == 0, "other addons' errors are ignored")

-- PugLogs_App is not PugLogs.
Log("Interface/AddOns/PugLogs_App/App.lua:3: oops", "")
assert(Count() == 0, "PugLogs_App is not PugLogs")

-- Our error, by message.
Log("Interface/AddOns/PugLogs/Live.lua:120: attempt to compare nil with number", "[PugLogs/Live.lua]:120: in function <Live>")
assert(Count() == 1, "our error is recorded")
local e = PugLogsDB.errors[1]
assert(e.message:find("Live.lua:120", 1, true), "message kept")
assert(e.stack:find("PugLogs/Live.lua", 1, true), "stack kept")
assert(e.count == 1 and e.version == "test" and e.build == "12.0.5", "count, version, build")

-- The same error again: counted, not repeated.
Log("Interface/AddOns/PugLogs/Live.lua:120: attempt to compare nil with number", "")
assert(Count() == 1 and PugLogsDB.errors[1].count == 2, "repeats are counted")

-- Blizzard code failing inside a PugLogs callback: found through the stack.
Log("Interface/AddOns/Blizzard_GroupFinder/LFGList.lua:1760: attempt to compare a secret number value",
	"[Blizzard_GroupFinder/LFGList.lua]:1760\n[PugLogs/Panel.lua]:88: in function <Panel>")
assert(Count() == 2, "errors with PugLogs in the stack are recorded")

-- Other log lines (not Lua errors) are ignored.
C_Log.LogErrorMessage("Failed to find target1: PugLogs/Live.lua")
assert(Count() == 2, "only 'Lua Error:' lines")

-- Unreadable (secret) messages: ignored without an error.
local realSecret = issecretvalue
issecretvalue = function() return true end
Log("Interface/AddOns/PugLogs/Core.lua:1: secret", "")
issecretvalue = realSecret
assert(Count() == 2, "secret messages are skipped")

-- A failure inside the recorder must not escape (it runs inside Blizzard's error handler).
local realTime = time
time = function() error("boom") end
Log("Interface/AddOns/PugLogs/Core.lua:2: new error", "")
time = realTime
-- ...and the recorder still works afterwards.
Log("Interface/AddOns/PugLogs/Core.lua:3: after", "")
assert(PugLogsDB.errors[Count()].message:find("Core.lua:3", 1, true), "still recording after an internal failure")

-- Blocked protected actions by PugLogs, and not by others.
env.Fire("ADDON_ACTION_BLOCKED", "OtherAddon", "CastSpellByName()")
local before = Count()
env.Fire("ADDON_ACTION_FORBIDDEN", "PugLogs", "InviteUnit()")
assert(Count() == before + 1, "blocked PugLogs actions recorded")
assert(PugLogsDB.errors[Count()].message == "ADDON_ACTION_FORBIDDEN: PugLogs called InviteUnit()")

-- Never more than 20 different errors; the oldest go first.
for i = 1, 30 do
	Log(("Interface/AddOns/PugLogs/Filters.lua:%d: error %d"):format(i, i), "")
end
assert(Count() == 20, "at most 20 kept")
assert(PugLogsDB.errors[20].message:find("error 30", 1, true), "newest kept")

-- Long messages and stacks are cut.
Log("Interface/AddOns/PugLogs/Panel.lua:5: " .. string.rep("x", 3000), string.rep("y", 5000))
local last = PugLogsDB.errors[Count()]
assert(#last.message <= 500 and #last.message + #last.stack <= 2000, "text is limited")

-- Errors older than 14 days are dropped at the next login.
PugLogsDB.errors[1].last = time() - 15 * 86400
env.Fire("ADDON_LOADED", "PugLogs")
assert(Count() == 19, "old errors dropped")

-- Taint errors happen in Blizzard's code: PugLogs is named only in the message (BugSack, 13 Nov 2026).
local n = Count()
Log("Blizzard_GroupFinder/Mainline/LFGList.lua:1760: attempt to compare a secret number value (execution tainted by 'PugLogs')",
	"[Blizzard_GroupFinder/Mainline/LFGList.lua]:1760: in function 'LFGListApplicationViewer_UpdateInfo'")
Log("Blizzard_GroupFinder/Mainline/LFGList.lua:1699: attempt to perform boolean test on field 'censored' (a secret boolean value, while execution tainted by 'PugLogs')", "")
assert(Count() == math.min(20, n + 2), "taint errors naming PugLogs are recorded")
Log("Blizzard_GroupFinder/Mainline/LFGList.lua:1760: attempt to compare a secret number value (execution tainted by 'PugLogs_App')", "")
assert(Count() == math.min(20, n + 2), "PugLogs_App taint is not PugLogs")

-- BugGrabber (BugSack): errors arrive through EventRegistry "BugGrabber.BugGrabbed" with the error's id.
local grabbed = {
	["table: 01"] = { message = "Interface/AddOns/PugLogs/Panel.lua:300: attempt to index a nil value", stack = "[PugLogs/Panel.lua]:300" },
	["table: 02"] = { message = "Interface/AddOns/WeakAuras/Init.lua:5: boom", stack = "" },
}
BugGrabber = { GetErrorByID = function(self, id) return grabbed[id] end }
PugLogsDB.errors = {}
EventRegistry:TriggerEvent("BugGrabber.BugGrabbed", "table: 01")
EventRegistry:TriggerEvent("BugGrabber.BugGrabbed", "table: 02")
EventRegistry:TriggerEvent("BugGrabber.BugGrabbed", "table: 99")
assert(Count() == 1 and PugLogsDB.errors[1].message:find("Panel.lua:300", 1, true), "BugGrabber errors: ours only")
BugGrabber = { GetErrorByID = function() error("broken BugGrabber") end }
EventRegistry:TriggerEvent("BugGrabber.BugGrabbed", "table: 01")
assert(Count() == 1, "a broken BugGrabber doesn't break the recorder")
BugGrabber = nil
