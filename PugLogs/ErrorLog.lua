local addonName, ns = ...

-- Keeps PugLogs' own Lua errors in PugLogsDB.errors, so the PugLogs app can include them in
-- error reports. Other addons' errors are ignored.
--
-- It never replaces the game's error handler (that would spread taint into Blizzard's code).
-- Instead it listens after the fact: Blizzard's error handler logs every readable error with
-- C_Log.LogErrorMessage("Lua Error: <message>\n<stack>"), and a hooksecurefunc post-hook runs
-- after it without changing anything. With BugGrabber installed the game's handler is replaced,
-- so BugGrabber's own "error caught" event is used as well.

local MAX_KEPT = 20               -- different errors kept
local MAX_TEXT = 2000             -- characters of message plus stack per error
local KEEP_DAYS = 14

local early = {}                  -- errors before PugLogsDB is loaded
local busy = false

-- A plain string, or nil when it can't be read (secret values since Midnight).
local function Readable(value)
	if type(value) ~= "string" then
		return nil
	end
	if issecretvalue and issecretvalue(value) then
		return nil
	end
	if canaccessvalue and not canaccessvalue(value) then
		return nil
	end
	return value
end

-- PugLogs files appear as "PugLogs/Live.lua:123" (with or without "Interface/AddOns/").
-- PugLogs_App's files don't match: "PugLogs_App/" has an underscore after the name.
-- Taint errors happen in Blizzard's code and name PugLogs only in the message:
-- "... (execution tainted by 'PugLogs')" or "... while execution tainted by 'PugLogs')".
local function Ours(text)
	return text:find("PugLogs[/\\][%w_/\\]+%.lua") ~= nil or text:find("PugLogs[/\\][%w_/\\]+%.xml") ~= nil
		or text:find("tainted by 'PugLogs'", 1, true) ~= nil
end

local function Version()
	local getter = C_AddOns and C_AddOns.GetAddOnMetadata
	return getter and getter(addonName, "Version") or "?"
end

local function Store(list, message, stack)
	local now = time()
	for _, entry in ipairs(list) do
		if entry.message == message then
			entry.count = (entry.count or 1) + 1
			entry.last = now
			return
		end
	end
	list[#list + 1] = {
		message = message,
		stack = stack,
		count = 1,
		first = now,
		last = now,
		version = Version(),
		build = (GetBuildInfo()),
	}
	while #list > MAX_KEPT do
		table.remove(list, 1)
	end
end

local function Record(message, stack, known)
	message, stack = Readable(message), Readable(stack) or ""
	if not message or not (known or Ours(message) or Ours(stack)) then
		return
	end
	message = message:sub(1, 500)
	stack = stack:sub(1, MAX_TEXT - #message)
	local list = PugLogsDB and PugLogsDB.errors or early
	Store(list, message, stack)
end

local function SafeRecord(message, stack, known)
	if busy then
		return -- an error while recording: never loop
	end
	busy = true
	pcall(Record, message, stack, known)
	busy = false
end

-- Blizzard's handler: "Lua Error: <message>\n<stack>".
local function OnLogged(text)
	text = Readable(text)
	if not text or text:sub(1, 11) ~= "Lua Error: " then
		return
	end
	local body = text:sub(12)
	local cut = body:find("\n", 1, true)
	if cut then
		SafeRecord(body:sub(1, cut - 1), body:sub(cut + 1))
	else
		SafeRecord(body, "")
	end
end

if C_Log and type(C_Log.LogErrorMessage) == "function" then
	hooksecurefunc(C_Log, "LogErrorMessage", OnLogged)
end

-- BugGrabber (BugSack) replaces the game's handler, so Blizzard's never logs. BugGrabber 12.x
-- announces each error it catches with EventRegistry "BugGrabber.BugGrabbed" (the error table's
-- id); BugGrabber:GetErrorByID gives the error with message and stack. Registering works whether
-- BugGrabber loads before or after PugLogs.
local function OnBugGrabbed(_, tableID)
	local grabber = _G.BugGrabber
	if type(grabber) ~= "table" or type(tableID) ~= "string" then
		return
	end
	local ok, err = pcall(grabber.GetErrorByID, grabber, tableID)
	if ok and type(err) == "table" then
		SafeRecord(err.message, err.stack)
	end
end

if EventRegistry and type(EventRegistry.RegisterCallback) == "function" then
	EventRegistry:RegisterCallback("BugGrabber.BugGrabbed", OnBugGrabbed, ns)
end

-- Blocked protected actions name the addon instead of raising a Lua error.
local events = CreateFrame("Frame")
events:RegisterEvent("ADDON_LOADED")
events:RegisterEvent("ADDON_ACTION_BLOCKED")
events:RegisterEvent("ADDON_ACTION_FORBIDDEN")
events:SetScript("OnEvent", function(_, event, who, what)
	if event == "ADDON_LOADED" then
		if who ~= addonName then
			return
		end
		PugLogsDB = PugLogsDB or {}
		local list = type(PugLogsDB.errors) == "table" and PugLogsDB.errors or {}
		local oldest = time() - KEEP_DAYS * 86400
		for i = #list, 1, -1 do
			if type(list[i]) ~= "table" or (list[i].last or 0) < oldest then
				table.remove(list, i)
			end
		end
		for _, entry in ipairs(early) do
			Store(list, entry.message, entry.stack)
		end
		early = {}
		PugLogsDB.errors = list
		return
	end
	if Readable(who) == addonName then
		SafeRecord(("%s: PugLogs called %s"):format(event, Readable(what) or "?"), "", true)
	end
end)
