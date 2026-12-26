-- Core.lua and Menu.lua with raids: a one-boss raid listing (The Tidebound Grotto) is looked up
-- for its boss, "Check logs" opens the listed raid instead of the key in your bags (also once the
-- raid group is full and no longer listed), and the PugLogs menu entries have a PugLogs heading.
local env, ns = ...

PugLogsDB.raidLookups = true
local listing -- the activity's full name, or nil when nothing is listed
C_LFGList.GetActiveEntryInfo = function() return listing and { activityIDs = { 9999 } } or nil end
C_LFGList.GetActivityInfoTable = function() return { fullName = listing, difficultyID = 16 } end
C_MythicPlus.GetOwnedKeystoneChallengeMapID = function() return 250 end -- Temple of Sethraliss
local inRaid = false
IsInGroup = function() return inRaid end
IsInRaid = function() return inRaid end
IsInInstance = function() return false, "none" end

listing = "The Tidebound Grotto (Mythic)"
local raid = ns.GetListingTarget()
assert(raid and raid.raid, "The Tidebound Grotto is a raid listing")
assert(raid.wclEncounterID == -33795, "a one-boss raid sends its boss: " .. tostring(raid.wclEncounterID))
assert(raid.name == "Mythic The Tidebound Grotto", raid.name)

local shown
ns.ShowCopyPopup = function(title, url) shown = { title = title, url = url } end
ns.ShowLogsFor("Motosham-Silvermoon")
assert(shown.url:find("?zone=53&boss=3379&difficulty=5", 1, true), "Check logs opens the raid boss: " .. shown.url)
assert(shown.title:find("Tidebound", 1, true), shown.title)

listing = "The Venomous Abyss (Heroic)"
C_LFGList.GetActivityInfoTable = function() return { fullName = listing, difficultyID = 15 } end
raid = ns.GetListingTarget()
assert(raid.wclEncounterID == -534, "the whole raid still sends its zone: " .. tostring(raid.wclEncounterID))
ns.ShowLogsFor("Motosham-Silvermoon")
assert(shown.url:find("?zone=53&difficulty=4", 1, true), shown.url)

-- The raid group fills up and stops being listed: Check logs keeps the raid.
listing = "The Tidebound Grotto (Mythic)"
C_LFGList.GetActivityInfoTable = function() return { fullName = listing, difficultyID = 16 } end
inRaid = true
ns.RememberGroupDungeon()
listing = nil
ns.ShowLogsFor("Motosham-Silvermoon")
assert(shown.url:find("boss=3379&difficulty=5", 1, true), "after the listing ends: " .. shown.url)

-- Out of the raid group: back to your own key.
inRaid = false
ns.RememberGroupDungeon()
ns.ShowLogsFor("Motosham-Silvermoon")
assert(shown.url:find("boss=61877", 1, true), "no raid group: your key's dungeon: " .. shown.url)

-- Right-click menus: a PugLogs heading right above "Check logs".
local function Open(tag, ...)
	local items = {}
	local root = setmetatable({}, { __index = function(_, method)
		return function(_, text) items[#items + 1] = method .. ":" .. tostring(text) end
	end })
	env.menus[tag](select(1, ...), root, select(2, ...))
	return table.concat(items, " | ")
end
local unit = Open("MENU_UNIT_PARTY", nil, { name = "Motosham", server = "Silvermoon" })
assert(unit:find("CreateDivider:nil | CreateTitle:PugLogs | CreateButton:Check logs", 1, true), unit)
C_LFGList.GetApplicantMemberInfo = function() return "Motosham-Silvermoon", "SHAMAN" end
local owner = { memberIdx = 1, GetParent = function() return { applicantID = 7 } end }
local applicant = Open("MENU_LFG_FRAME_MEMBER_APPLY", owner)
assert(applicant:find("CreateTitle:PugLogs | CreateButton:Check logs", 1, true), applicant)

-- Paste text for a one-boss raid: field 30 holds the DPS of the best kill (1/1, median 81, best 95.2).
local pasted = ns.ParseLiveData("PLR1;-33795;0;Mythic The Tidebound Grotto;"
	.. "Motosham-silvermoon,1,1,1,81,95.2,,,,,3 kills,Balance,0,,0" .. string.rep(",", 14) .. ",412345;"
	.. "Old-silvermoon,1,1,1,81,95.2,,,,,3 kills,Balance,0,,0;!keep,7")
ns.RememberResults(pasted) -- marks raid results
local e = pasted.players["motosham-silvermoon"]
assert(e and e.raid and e.raidAmount == 412345, "the DPS of the best kill: " .. tostring(e and e.raidAmount))
assert(ns.EntryDamage(e) == 412345, "sorting by DPS uses it")
local old = pasted.players["old-silvermoon"]
assert(old.raid and old.raidAmount == nil and ns.EntryDamage(old) == nil, "an older app sends no amount")
