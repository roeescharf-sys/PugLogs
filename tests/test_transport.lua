-- Transport.lua: every change of the applicant list reaches the PugLogs app, no screenshot is taken
-- while a loading screen covers the code, follower NPCs aren't sent, realm slugs match Warcraft Logs.
local env, ns = ...

-- A clock this test moves forward, with timers that wait for it (the stand-in runs all at once).
local NOW = 2000000000
time = function() return math.floor(NOW) end
GetTime = function() return NOW end
local timers = {}
C_Timer = {
	After = function(delay, fn) timers[#timers + 1] = { at = NOW + delay, fn = fn } end,
	NewTimer = function(delay, fn)
		local timer = { at = NOW + delay, fn = fn }
		function timer:Cancel() self.cancelled = true end
		timers[#timers + 1] = timer
		return timer
	end,
}
local function RunDue()
	local due, later = {}, {}
	for _, t in ipairs(timers) do
		if t.at <= NOW + 1e-9 then due[#due + 1] = t else later[#later + 1] = t end
	end
	timers = later
	for _, t in ipairs(due) do
		if not t.cancelled then t.fn() end
	end
end

GetPhysicalScreenSize = function() return 3840, 2160 end
local shots = 0
Screenshot = function() shots = shots + 1 end
local SAVE_TIME = 0.3 -- seconds WoW takes to save a screenshot
local savedAt
local codes = {} -- the text of every code drawn
local realQR = ns.qrcode
ns.qrcode = function(text, ...)
	codes[#codes + 1] = text
	return realQR(text, ...)
end

-- Moves the game on: timers, drawn frames (20 a second), screenshots WoW finished saving.
local function Advance(seconds)
	local stop = NOW + seconds
	while NOW < stop - 1e-9 do
		NOW = NOW + 0.05
		RunDue()
		local before = shots
		env.Tick(0.05)
		if shots > before then
			savedAt = NOW + SAVE_TIME
		end
		if savedAt and NOW >= savedAt - 1e-9 then
			savedAt = nil
			env.Fire("SCREENSHOT_SUCCEEDED")
		end
	end
end

local function LastCode()
	return codes[#codes] or ""
end

local function Count(name)
	local n = 0
	for _, text in ipairs(codes) do
		if text:find("\t" .. name .. "\t", 1, true) then
			n = n + 1
		end
	end
	return n
end

-- A Mythic+ listing; each applicant is one player ("Name-Realm").
local dungeon = { name = "Test Dungeon", wclEncounterID = 12345, challengeMapID = 1 }
local applicants = {}
local function Apply(...)
	applicants = { ... }
	env.Fire("LFG_LIST_APPLICANT_LIST_UPDATED")
end
PugLogsDB.live = true
ns.GetListingTarget = function() return dungeon end
ns.ApplicantFilterReason = function() return nil end
C_LFGList.GetActiveEntryInfo = function() return { activityIDs = { 1 } } end
C_LFGList.GetApplicants = function()
	local ids = {}
	for i = 1, #applicants do
		ids[i] = i
	end
	return ids
end
C_LFGList.GetApplicantInfo = function() return { applicationStatus = "applied", numMembers = 1 } end
C_LFGList.GetApplicantMemberInfo = function(id)
	return applicants[id], "MAGE", nil, nil, 700, nil, nil, nil, nil, "DAMAGER", nil, 3000, nil, nil, nil, 63
end

-- 1. Someone applies while an update is still being captured (a slow screenshot): the newer list
--    is sent right after it. It used to be dropped, so the app first heard of them from the paste box.
SAVE_TIME = 2.5
Apply("Alpha-Silvermoon")
Advance(1.5)
assert(Count("Alpha") == 1 and shots == 0, "the update's code is drawn")
Apply("Alpha-Silvermoon", "Bravo-Silvermoon")
Advance(8)
assert(Count("Bravo") == 1, "an applicant who applied during a capture is sent once it's done")
assert(shots == 2, "two screenshots: " .. shots)
SAVE_TIME = 0.3

-- 2. A loading screen: nothing is captured while it lasts (the screenshot would show only the
--    loading screen), and the list is sent once it's gone.
env.Fire("LOADING_SCREEN_ENABLED")
Apply("Alpha-Silvermoon", "Bravo-Silvermoon", "Charlie-Silvermoon")
Advance(5)
assert(shots == 2 and Count("Charlie") == 0, "no capture during a loading screen")
env.Fire("LOADING_SCREEN_DISABLED")
Advance(5)
assert(shots == 3 and Count("Charlie") == 1, "the list is sent after the loading screen")

-- 3. A loading screen comes up while a code is on screen, before its screenshot: no screenshot,
--    and the same list is sent again afterwards (it never reached the app).
Apply("Alpha-Silvermoon", "Bravo-Silvermoon", "Charlie-Silvermoon", "Echo-Silvermoon")
Advance(1.5)
assert(Count("Echo") == 1 and shots == 3, "the code is drawn, no screenshot yet")
env.Fire("LOADING_SCREEN_ENABLED")
Advance(5)
assert(shots == 3, "no screenshot of the loading screen")
env.Fire("LOADING_SCREEN_DISABLED")
Advance(5)
assert(shots == 4 and Count("Echo") == 2, "the stopped update is sent again with the same list")

-- 4. Group lookups: follower dungeon NPCs aren't sent, players are (with Warcraft Logs' realm slug).
applicants = {}
IsInGroup = function() return true end
GetNumSubgroupMembers = function() return 2 end
UnitName = function(unit)
	if unit == "party1" then
		return "Crenna Earth-Daughter", nil
	elseif unit == "party2" then
		return "Delta", "AzjolNerub"
	end
	return "Tester", nil
end
UnitIsPlayer = function(unit) return unit ~= "party1" end
UnitInPartyIsAI = function(unit) return unit == "party1" end
ns.GetGroupDungeon = function() return dungeon end
env.Fire("GROUP_ROSTER_UPDATE")
Advance(5)
assert(LastCode():find("\tDelta\tazjolnerub\t", 1, true), "the group's player is sent: " .. LastCode())
assert(not LastCode():find("Crenna", 1, true), "follower NPCs aren't sent")
IsInGroup = function() return false end

-- 5. Realm slugs as Warcraft Logs has them ("azjol-nerub" found no one).
assert(ns.GetRealmSlug("AzjolNerub") == "azjolnerub", "Azjol-Nerub")
assert(ns.GetRealmSlug("Azjol-Nerub") == "azjolnerub", "Azjol-Nerub with its hyphen")
assert(ns.GetRealmSlug("Arak-arahm") == "arakarahm", "Arak-arahm")
assert(ns.GetRealmSlug("TwistingNether") == "twisting-nether", "Twisting Nether")
