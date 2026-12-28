-- A stand-in for the WoW client, good enough to load every PugLogs file and run its start-up
-- code outside the game. Unknown game functions exist and return nothing; frames remember
-- their scripts and events so tests can fire events at them.

local env = {}
env.frames = {}
env.calls = {}            -- names of unknown game functions that were called
env.menus = {}            -- Menu.ModifyMenu callbacks, by menu tag

local function Noop() end

-- Unknown globals: callable, indexable, return nothing when called.
local function Unknown(name)
	return setmetatable({}, {
		__index = function(t, k)
			local child = Unknown(name .. "." .. tostring(k))
			rawset(t, k, child)
			return child
		end,
		__call = function()
			env.calls[name] = (env.calls[name] or 0) + 1
			if name:match("GetNum%w*$") then
				return 0 -- counts: nothing there
			end
			return nil
		end,
	})
end

-- Frames, textures, font strings, animations: one object type is enough here.
local FrameMethods = {}
local function NewFrame(kind, name, parent)
	local f = setmetatable({ kind = kind, name = name, parent = parent, scripts = {}, events = {}, shown = true },
		{ __index = function(t, k)
			local m = FrameMethods[k]
			if m then
				return m
			end
			if type(k) == "string" and (k:match("^Get%w*Texture$") or k:match("^Get%w*FontString$")
					or k:match("^Get%w*Frame$") or k == "GetScrollChild" or k:match("^Get%w*Button$")) then
				return function(self)
					local cache = rawget(self, "children") or {}
					rawset(self, "children", cache)
					cache[k] = cache[k] or NewFrame(k, nil, self)
					return cache[k]
				end
			end
			return Noop   -- any other widget method: does nothing, returns nothing
		end })
	env.frames[#env.frames + 1] = f
	if type(name) == "string" then
		_G[name] = f
	end
	return f
end
env.NewFrame = NewFrame

function FrameMethods:SetScript(what, fn) self.scripts[what] = fn end
function FrameMethods:GetScript(what) return self.scripts[what] end
function FrameMethods:HookScript(what, fn)
	local old = self.scripts[what]
	self.scripts[what] = function(...)
		if old then old(...) end
		fn(...)
	end
end
function FrameMethods:RegisterEvent(e) self.events[e] = true end
function FrameMethods:RegisterUnitEvent(e) self.events[e] = true end
function FrameMethods:UnregisterEvent(e) self.events[e] = nil end
function FrameMethods:IsEventRegistered(e) return self.events[e] == true end
function FrameMethods:Show() self.shown = true end
function FrameMethods:Hide() self.shown = false end
function FrameMethods:IsShown() return self.shown end
function FrameMethods:IsVisible() return self.shown end
function FrameMethods:SetShown(v) self.shown = v and true or false end
function FrameMethods:GetName() return self.name end
function FrameMethods:GetParent() return self.parent end
function FrameMethods:GetWidth() return 100 end
function FrameMethods:GetHeight() return 20 end
function FrameMethods:GetSize() return 100, 20 end
function FrameMethods:GetScale() return 1 end
function FrameMethods:GetEffectiveScale() return 1 end
function FrameMethods:GetFrameLevel() return 1 end
function FrameMethods:GetText() return self.text end
function FrameMethods:SetText(t) self.text = t end
function FrameMethods:GetStringWidth() return 50 end
function FrameMethods:GetChecked() return self.checked end
function FrameMethods:SetChecked(v) self.checked = v end
function FrameMethods:GetNumPoints() return 0 end
for _, maker in ipairs({ "CreateTexture", "CreateFontString", "CreateMaskTexture", "CreateLine",
		"CreateAnimationGroup", "CreateAnimation" }) do
	FrameMethods[maker] = function(self, name) return NewFrame(maker, name, self) end
end

-- Fires an event at every frame that registered it.
function env.Fire(event, ...)
	for _, f in ipairs(env.frames) do
		if f.events[event] and f.scripts.OnEvent then
			f.scripts.OnEvent(f, event, ...)
		end
	end
end

-- Runs every OnUpdate once (timers, animations).
function env.Tick(elapsed)
	for _, f in ipairs(env.frames) do
		if f.shown and f.scripts.OnUpdate then
			f.scripts.OnUpdate(f, elapsed or 0.1)
		end
	end
end

-- Timers: run when env.RunTimers() is called.
local timers = {}
function env.RunTimers()
	local due = timers
	timers = {}
	for _, fn in ipairs(due) do
		fn()
	end
end

-- Blizzard's Group Finder pieces PugLogs must never call or change (taint, see Filters.lua).
-- Every call is counted in env.blizzardCalls.
env.blizzardCalls = {}
local function Blizzard(name, fn)
	return function(...)
		env.blizzardCalls[name] = (env.blizzardCalls[name] or 0) + 1
		if fn then return fn(...) end
	end
end
local applicationViewer = NewFrame("Frame", nil)
applicationViewer.DataDisplay = NewFrame("Frame", nil, applicationViewer)

-- EventRegistry: named callbacks (BugGrabber 12.x announces errors this way).
local registry = {}
local EventRegistry = {
	RegisterCallback = function(self, event, fn, owner)
		registry[event] = registry[event] or {}
		registry[event][#registry[event] + 1] = { fn = fn, owner = owner }
	end,
	TriggerEvent = function(self, event, ...)
		for _, cb in ipairs(registry[event] or {}) do
			cb.fn(cb.owner, ...)
		end
	end,
}

local known = {
	EventRegistry = EventRegistry,
	LFGListFrame = { ApplicationViewer = applicationViewer },
	LFGListApplicationViewer_UpdateResultList = Blizzard("LFGListApplicationViewer_UpdateResultList"),
	LFGListApplicationViewer_UpdateResults = Blizzard("LFGListApplicationViewer_UpdateResults"),
	LFGListApplicationViewer_UpdateInfo = Blizzard("LFGListApplicationViewer_UpdateInfo"),
	LFGListUtil_SetSearchEntryTooltip = Noop,
	LFGListUtil_SortApplicants = Blizzard("LFGListUtil_SortApplicants", function(t) table.sort(t) end),
	CreateFrame = function(kind, name, parent) return NewFrame(kind, name, parent) end,
	UIParent = NewFrame("Frame", nil),
	WorldFrame = NewFrame("Frame", nil),
	GameTooltip = NewFrame("GameTooltip", nil),
	hooksecurefunc = function(t, name, fn)
		if type(t) == "string" then
			t, name, fn = _G, t, name
		end
		local old = rawget(t, name) or t[name]
		t[name] = function(...)
			local r = { old(...) }
			fn(...)
			return unpack(r)
		end
	end,
	C_Timer = {
		After = function(_, fn) timers[#timers + 1] = fn end,
		NewTimer = function(_, fn) timers[#timers + 1] = fn return { Cancel = Noop, IsCancelled = Noop } end,
		NewTicker = function(_, fn) timers[#timers + 1] = fn return { Cancel = Noop, IsCancelled = Noop } end,
	},
	C_Log = { LogErrorMessage = Noop, LogMessage = Noop },
	-- Right-click menus: the changes PugLogs registers, by menu tag, for tests to open.
	Menu = { ModifyMenu = function(tag, fn) env.menus[tag] = fn end },
	C_AddOns = {
		GetAddOnMetadata = function(_, field) return field == "Version" and "test" or nil end,
		IsAddOnLoaded = function() return false end,
		LoadAddOn = Noop,
	},
	time = os.time,
	date = os.date,
	GetTime = function() return os.clock() end,
	GetServerTime = os.time,
	GetBuildInfo = function() return "12.0.5", "70000", "Nov 1 2026", 120105 end,
	GetLocale = function() return "enUS" end,
	GetCurrentRegion = function() return 3 end,
	issecretvalue = function() return false end,
	canaccessvalue = function() return true end,
	InCombatLockdown = function() return false end,
	IsInGroup = function() return false end,
	IsInRaid = function() return false end,
	GetNumGroupMembers = function() return 0 end,
	UnitName = function() return "Tester", nil end,
	UnitFullName = function() return "Tester", "Silvermoon" end,
	GetRealmName = function() return "Silvermoon" end,
	GetNormalizedRealmName = function() return "Silvermoon" end,
	UnitClass = function() return "Mage", "MAGE", 8 end,
	UnitGUID = function() return "Player-0000-00000000" end,
	SlashCmdList = {},
	StaticPopupDialogs = {},
	print = Noop,
	strtrim = function(s) return (tostring(s):gsub("^%s+", ""):gsub("%s+$", "")) end,
	strsplit = function(sep, s, limit)
		local out, pos = {}, 1
		while true do
			if limit and #out == limit - 1 then break end
			local a, b = s:find(sep, pos, true)
			if not a then break end
			out[#out + 1] = s:sub(pos, a - 1)
			pos = b + 1
		end
		out[#out + 1] = s:sub(pos)
		return unpack(out)
	end,
	wipe = function(t) for k in pairs(t) do t[k] = nil end return t end,
	tinsert = table.insert,
	tremove = table.remove,
	format = string.format,
	strlower = string.lower,
	strupper = string.upper,
	strsub = string.sub,
	strfind = string.find,
	gsub = string.gsub,
	floor = math.floor,
	ceil = math.ceil,
	min = math.min,
	max = math.max,
	abs = math.abs,
	debugstack = function() return "" end,
	RAID_CLASS_COLORS = setmetatable({}, { __index = function() return { r = 1, g = 1, b = 1, colorStr = "ffffffff" } end }),
}
for k, v in pairs(known) do
	_G[k] = v
end
setmetatable(_G, { __index = function(t, k)
	-- PugLogs' own globals (saved variables, the app marker) start out missing, like in the game.
	if type(k) == "string" and k:match("^[A-Z_][%w_]*$") and not k:match("^PugLogs") then
		local u = Unknown(k)
		rawset(t, k, u)
		return u
	end
	return nil
end })

return env
