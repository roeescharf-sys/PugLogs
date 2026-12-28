-- Transport.lua and Core.lua, in a group: a paste request as a group member keeps its applicants
-- in the app, the group is looked up for the dungeon of its latest listing, a long applicant list
-- fits one code, and the addon keeps the times of its own screenshots for the app.
local env, ns = ...

-- A clock this test moves forward, with timers that wait for it (the stand-in runs all at once).
local NOW = 2000000000
time = function() return math.floor(NOW) end
GetTime = function() return NOW end
GetServerTime = time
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
local shots, savedAt = 0, nil
Screenshot = function() shots = shots + 1 end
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
			savedAt = NOW + 0.3
		end
		if savedAt and NOW >= savedAt - 1e-9 then
			savedAt = nil
			env.Fire("SCREENSHOT_SUCCEEDED")
		end
	end
end

-- The newest code: its dungeon, its request flag and the names in it ("group:" = a group member).
local function Last()
	local text = codes[#codes] or ""
	local head = { strsplit("\t", (text:match("^[^\n]*"))) }
	local names = {}
	for line in text:gmatch("\n([^\n]+)") do
		local id, name = line:match("^(-?%d+)\t([^\t]+)")
		names[#names + 1] = (tonumber(id) < 0 and "group:" or "") .. name
	end
	return head[8], head[9], table.concat(names, " ")
end

-- The game: a party of two (you and Friend), the group's listing and its applicants.
PugLogsDB.live = true
local listing = 1930 -- activity of the listing: Altar of Fangs
local leader = false
local applicants = { "Alpha-Silvermoon", "Bravo-Silvermoon", "Charlie-Silvermoon" }
local party = { "Friend" }
C_LFGList.GetActiveEntryInfo = function() return listing and { activityIDs = { listing } } or nil end
C_LFGList.GetActivityInfoTable = function() return {} end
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
C_MythicPlus.GetOwnedKeystoneChallengeMapID = function() return 584 end -- your own key: The Blinding Vale
C_MythicPlus.GetOwnedKeystoneLevel = function() return 21 end
IsInGroup = function() return #party > 0 end
IsInRaid = function() return false end
GetNumSubgroupMembers = function() return #party end
UnitIsGroupLeader = function() return leader end
UnitIsGroupAssistant = function() return false end
UnitName = function(unit)
	local index = tonumber(unit:match("^party(%d)$"))
	if index then
		return party[index], "Silvermoon"
	end
	return "Tester", nil
end
UnitClass = function() return "Mage", "MAGE" end
UnitIsPlayer = function() return true end
UnitInPartyIsAI = function() return false end
UnitExists = function() return true end
UnitGroupRolesAssigned = function() return "DAMAGER" end

-- 1. A group member (who can't invite) clicks Paste logs. The request carries the applicants.
--    The automatic update, which for a member holds only the group, used to go out two seconds
--    later and replace them in the app, so the paste box got the group and nobody else.
env.Fire("GROUP_ROSTER_UPDATE")
Advance(4)
local dungeonName, flag, names = Last()
assert(#codes == 1 and names == "group:Friend", "a member's update holds the group: " .. names)
ns.RequestCopy()
Advance(4)
dungeonName, flag, names = Last()
assert(#codes == 2 and flag == "R" and names == "Alpha Bravo Charlie group:Friend", "the request holds the applicants: " .. names)
env.Fire("LFG_LIST_APPLICANT_UPDATED", 1)
env.Fire("LFG_LIST_APPLICANT_LIST_UPDATED")
Advance(6)
assert(#codes == 2, "no group-only update follows the paste request")

--    Someone joins while the app still copies for the request: that update waits until it's done.
party = { "Friend", "Newcomer" }
env.Fire("GROUP_ROSTER_UPDATE")
Advance(5)
assert(#codes == 2, "a group change waits while the paste box is being answered")
Advance(10)
dungeonName, flag, names = Last()
assert(#codes == 3 and names == "group:Friend group:Newcomer", "and is sent afterwards: " .. names)
party = { "Friend" }
env.Fire("GROUP_ROSTER_UPDATE")
Advance(20)

-- 2. The group's dungeon after its listing ends. As leader with a listing it was never
--    remembered, so the group was looked up for an earlier key's dungeon.
leader = true
listing = 1754 -- Voidscar Arena
env.Fire("LFG_LIST_ACTIVE_ENTRY_UPDATE")
Advance(4)
assert(Last() == "Voidscar Arena", "the listing's dungeon: " .. tostring(Last()))
listing, applicants = nil, {}
env.Fire("LFG_LIST_ACTIVE_ENTRY_UPDATE")
Advance(4)
dungeonName, flag, names = Last()
assert(dungeonName == "Voidscar Arena" and names == "group:Friend", "the group keeps its dungeon when the listing ends")
listing, applicants = 1699, { "Delta-Silvermoon" } -- your own key: The Blinding Vale
env.Fire("LFG_LIST_ACTIVE_ENTRY_UPDATE")
Advance(4)
assert(Last() == "The Blinding Vale", "the new listing: " .. tostring(Last()))
listing, applicants = nil, {}
env.Fire("LFG_LIST_ACTIVE_ENTRY_UPDATE")
Advance(4)
dungeonName, flag, names = Last()
assert(dungeonName == "The Blinding Vale" and names == "group:Friend",
	"the group is looked up for its latest listing, not an earlier key: " .. tostring(dungeonName))
assert(ns.GetGroupDungeon().name == "The Blinding Vale", "and the mouse-over window uses the same dungeon")

--    Out of the group with nothing listed: forgotten (your own key's dungeon is the guess again).
party = {}
env.Fire("GROUP_ROSTER_UPDATE")
Advance(4)
assert(PugLogsDB.groupDungeon == nil, "the group's dungeon is forgotten after leaving")

-- 3. Twenty-five applicants fit one code (it took four, one screenshot a second, for every change).
listing, applicants = 1699, {}
for i = 1, 25 do
	applicants[i] = ("Applicant%d-TwistingNether"):format(i)
end
local before, shotsBefore = #codes, shots
env.Fire("LFG_LIST_APPLICANT_LIST_UPDATED")
Advance(6)
assert(#codes - before == 1 and shots - shotsBefore == 1, "one code for 25 applicants: " .. (#codes - before))
assert(select(2, codes[#codes]:gsub("\n", "")) == 25, "with all 25 in it")

-- 4. The addon keeps the time of each screenshot it takes (the app deletes leftover ones by them).
assert(type(PugLogsDB.shots) == "table" and #PugLogsDB.shots == shots, "one time per screenshot")
assert(PugLogsDB.shots[#PugLogsDB.shots] <= time() and PugLogsDB.shots[#PugLogsDB.shots] > time() - 10, "the time it was taken")

-- 5. A player searched for in the panel: the request holds only them, no update replaces them while
--    the paste box waits, and the applicants are sent again once it closes.
Advance(20)
before = #codes
ns.OpenPasteBox({ fullName = "Someone-tarren-mill", dungeon = ns.Season.dungeons[1], role = "HEALER" })
Advance(4)
dungeonName, flag, names = Last()
assert(#codes == before + 1 and flag == "R" and names == "Someone", "only the searched player: " .. names)
assert(codes[#codes]:find("\n0\tSomeone\ttarren-mill\t0\tH\t", 1, true), codes[#codes])
applicants = { "Echo-Silvermoon" }
env.Fire("LFG_LIST_APPLICANT_LIST_UPDATED")
Advance(5)
assert(#codes == before + 1, "a new applicant waits for the searched player's answer")
PugLogsPasteFrame:Hide()
PugLogsPasteFrame.scripts.OnHide(PugLogsPasteFrame)
Advance(5)
dungeonName, flag, names = Last()
assert(#codes == before + 2 and names == "Echo" and flag ~= "R", "then the applicants again: " .. names)
-- The normal Paste logs button (which passes itself) asks about the applicants.
ns.OpenPasteBox(PugLogsPasteFrame)
Advance(4)
assert(select(3, Last()) == "Echo", "the button asks for the applicants")
