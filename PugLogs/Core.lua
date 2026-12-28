local _, ns = ...

ns.REGION = "eu"

-- Link templates. If Warcraft Logs changes its URL format, only these need updating.
local CHARACTER_URL = "https://www.warcraftlogs.com/character/%s/%s/%s"
local DUNGEON_QUERY = "?zone=%d&boss=%d"
local RAID_QUERY = "?zone=%d&difficulty=%d"
local RAID_BOSS_QUERY = "?zone=%d&boss=%d&difficulty=%d"

local PREFIX = "|cff00ccffPugLogs:|r "
ns.APP_URL = "https://github.com/roeescharf-sys/PugLogs/releases/latest"

function ns.Print(msg)
	print(PREFIX .. msg)
end

-- Live lookups (QR screenshots to the PugLogs app). Off means only "Check logs" and the
-- filters: no screenshots at all. The default is on only if the app is installed - it adds
-- a tiny "PugLogs_App" addon that sets PugLogsAppInstalled.
local liveListeners = {}

function ns.AppInstalled()
	return PugLogsAppInstalled == true
end

function ns.LiveEnabled()
	return PugLogsDB ~= nil and PugLogsDB.live == true
end

function ns.HasSyncedLogs()
	return ns.SyncedLogs ~= nil and type(ns.SyncedLogs.dungeons) == "table" and next(ns.SyncedLogs.dungeons) ~= nil
end

function ns.LogsAvailable()
	return ns.LiveEnabled() or ns.HasSyncedLogs()
end

function ns.SetLive(on)
	PugLogsDB.live = on and true or false
	for _, listener in ipairs(liveListeners) do
		listener(PugLogsDB.live)
	end
end

function ns.OnLiveChanged(listener)
	liveListeners[#liveListeners + 1] = listener
end

-- Whether you can invite applicants: group leader or assistant, or listing on your own.
function ns.CanInvite()
	if not IsInGroup() then
		return true
	end
	local leader, assistant = UnitIsGroupLeader("player"), UnitIsGroupAssistant("player")
	if ns.IsSecret(leader) or ns.IsSecret(assistant) then
		return true -- can't tell right now: don't block updates
	end
	return leader or assistant or false
end

-- Automatic updates to the PugLogs app: live lookups on and, unless that option is off, only
-- while you can invite (as a group member PugLogs stays quiet and takes no screenshots).
function ns.LiveActive()
	return ns.LiveEnabled() and (PugLogsDB.liveLeaderOnly == false or ns.CanInvite())
end

-- Since Midnight, some API values can be "secret" (unreadable by addons), e.g. in combat.
function ns.IsSecret(value)
	return issecretvalue ~= nil and issecretvalue(value)
end

-- Dungeon lookups ------------------------------------------------------------

local byActivityID, byChallengeMapID, byMapID = {}, {}, {}
for _, dungeon in ipairs(ns.Season.dungeons) do
	for _, activityID in ipairs(dungeon.activityIDs) do
		byActivityID[activityID] = dungeon
	end
	byChallengeMapID[dungeon.challengeMapID] = dungeon
	byMapID[dungeon.mapID] = dungeon
end

function ns.FindDungeonByName(text)
	text = text:lower()
	for _, dungeon in ipairs(ns.Season.dungeons) do
		if dungeon.name:lower():find(text, 1, true) then
			return dungeon
		end
	end
end

-- The dungeon of a Group Finder activity (your own listing, or a group in the search results).
function ns.DungeonFromActivity(activityID)
	if not activityID or ns.IsSecret(activityID) then
		return nil
	end
	if byActivityID[activityID] then
		return byActivityID[activityID]
	end
	local info = C_LFGList.GetActivityInfoTable(activityID)
	if info and not ns.IsSecret(info.mapID) and byMapID[info.mapID] then
		return byMapID[info.mapID]
	end
	if info and info.fullName and not ns.IsSecret(info.fullName) then
		for _, dungeon in ipairs(ns.Season.dungeons) do
			if info.fullName:find(dungeon.name, 1, true) then
				return dungeon
			end
		end
	end
end

-- The dungeon of your own active Group Finder listing, if any.
function ns.GetListingDungeon()
	local entry = C_LFGList.GetActiveEntryInfo()
	return ns.DungeonFromActivity(entry and entry.activityIDs and entry.activityIDs[1])
end

-- The dungeon of the keystone in your bags, if any.
function ns.GetKeystoneDungeon()
	local ok, challengeMapID = pcall(C_MythicPlus.GetOwnedKeystoneChallengeMapID)
	if ok and challengeMapID and not ns.IsSecret(challengeMapID) then
		return byChallengeMapID[challengeMapID]
	end
end

-- The dungeon of the group you're in: its listing, or the last listing it had (groups stop
-- being listed once they're full), or else your own key's.
function ns.GetGroupDungeon()
	return ns.RememberGroupDungeon() or byChallengeMapID[PugLogsDB.groupDungeon or 0] or ns.GetKeystoneDungeon()
end

-- Keeps the listing's dungeon for when the listing ends, and forgets it once you're out of the
-- group with nothing listed. Called whenever the listing or the group changes (Transport.lua):
-- when it was only called from GetGroupDungeon, a leader's new listing was never remembered and
-- the group was looked up for the dungeon of an earlier key.
function ns.RememberGroupDungeon()
	if not PugLogsDB then
		return nil
	end
	local dungeon = ns.GetListingDungeon()
	local raid = not dungeon and ns.GetListingRaid and ns.GetListingRaid(true)
	if dungeon then
		PugLogsDB.groupDungeon = dungeon.challengeMapID
		PugLogsDB.groupRaid = nil
	elseif raid then
		PugLogsDB.groupRaid = raid.wclEncounterID -- for "Check logs" once the raid group is full
	elseif not IsInGroup() then
		PugLogsDB.groupDungeon = nil
		PugLogsDB.groupRaid = nil
	end
	return dungeon
end

-- Looking up the players in your group (a setting in /pl opt, on by default).
function ns.GroupLookupsActive()
	return ns.LiveEnabled() and PugLogsDB.groupLookups ~= false and IsInGroup() and not IsInRaid()
end

-- Showing group member tooltips (works with live lookups or synced data, without screenshots).
function ns.GroupTooltipsActive()
	return ns.LogsAvailable() and PugLogsDB.groupLookups ~= false and IsInGroup() and not IsInRaid()
end

-- Raid listings ---------------------------------------------------------------------
-- A raid listing works like a dungeon for lookups. Its wclEncounterID is negative and holds
-- the Warcraft Logs zone and difficulty: -(zone * 10 + difficulty), e.g. -534 = zone 53 Heroic.
-- A one-boss raid holds the boss instead: -(boss * 10 + difficulty), e.g. -33795 = boss 3379 Mythic
-- (boss IDs are 1000 and up, zone IDs below 1000).

local WCL_DIFFICULTY = { [14] = 3, [15] = 4, [16] = 5 } -- WoW raid difficulty -> Warcraft Logs
local DIFFICULTY_NAMES = { [3] = "Normal", [4] = "Heroic", [5] = "Mythic" }

local function RaidTarget(raid, difficulty)
	return { name = DIFFICULTY_NAMES[difficulty] .. " " .. raid.name, raid = raid,
		difficulty = difficulty, wclEncounterID = -((raid.wclBossID or raid.wclZoneID) * 10 + difficulty) }
end

-- The season raid whose name is in text ("The Tidebound Grotto (Mythic)"), at the WoW
-- difficulty given, or else the one the text names.
local function FindRaid(text, wowDifficulty)
	if not text or ns.IsSecret(text) then
		return nil
	end
	for _, raid in ipairs(ns.Season.raids or {}) do
		if text:find(raid.match or raid.name, 1, true) then
			local difficulty = (wowDifficulty and not ns.IsSecret(wowDifficulty) and WCL_DIFFICULTY[wowDifficulty])
				or (text:find("Mythic", 1, true) and 5) or (text:find("Heroic", 1, true) and 4)
				or (text:find("Normal", 1, true) and 3)
			if difficulty then
				return RaidTarget(raid, difficulty)
			end
		end
	end
end

-- The raid you're listing, if any. Only while raid lookups are on (/pl opt), unless always.
function ns.GetListingRaid(always)
	if not always and not PugLogsDB.raidLookups then
		return nil
	end
	local entry = C_LFGList.GetActiveEntryInfo()
	local activityID = entry and entry.activityIDs and entry.activityIDs[1]
	if not activityID or ns.IsSecret(activityID) then
		return nil
	end
	local info = C_LFGList.GetActivityInfoTable(activityID)
	return info and FindRaid(info.fullName, info.difficultyID)
end

-- The raid of your raid group: the raid instance you're in, or else the raid it was listed for.
function ns.GetGroupRaid()
	if not IsInRaid() then
		return nil
	end
	local inInstance, instanceType = IsInInstance()
	if inInstance and instanceType == "raid" then
		local instanceName, _, difficultyID = GetInstanceInfo()
		local raid = FindRaid(instanceName, difficultyID)
		if raid then
			return raid
		end
	end
	local saved = PugLogsDB and PugLogsDB.groupRaid
	if type(saved) == "number" and saved < 0 then
		local first, difficulty = math.floor(-saved / 10), -saved % 10
		for _, raid in ipairs(ns.Season.raids or {}) do
			if (raid.wclBossID or raid.wclZoneID) == first and DIFFICULTY_NAMES[difficulty] then
				return RaidTarget(raid, difficulty)
			end
		end
	end
end

-- What you're listing: a dungeon, or a raid while raid lookups are on.
function ns.GetListingTarget()
	return ns.GetListingDungeon() or ns.GetListingRaid()
end

-- Your listing's dungeon first, then your own key's.
function ns.GetContextDungeon()
	return ns.GetListingDungeon() or ns.GetKeystoneDungeon()
end

-- Names and realms -----------------------------------------------------------

-- Splits "Name-Realm" into name and realm. Players from your own realm come without "-Realm".
function ns.SplitNameRealm(fullName, realm)
	local name, nameRealm = strsplit("-", fullName, 2)
	realm = (realm and realm ~= "") and realm or nameRealm
	if not realm or realm == "" then
		realm = GetNormalizedRealmName() or GetRealmName()
	end
	return name, realm
end

local function AsciiLower(c)
	return string.char(c:byte() + 32)
end

-- WoW gives realms without spaces ("TwistingNether"); Warcraft Logs wants "twisting-nether".
function ns.GetRealmSlug(realm)
	-- ASCII-only character classes: %s, %u and lower() can depend on the system
	-- locale and break non-Latin (e.g. Cyrillic) realm names.
	local key = realm:gsub("[ %-']", ""):gsub("\226\128\153", ""):gsub("[A-Z]", AsciiLower)
	local slugs = ns.RealmSlugs[ns.REGION]
	if slugs and slugs[key] then
		return slugs[key]
	end
	-- Unknown realm: split CamelCase as a best guess.
	local guess = realm:gsub("'", ""):gsub("([a-z])([A-Z])", "%1-%2"):gsub(" +", "-")
	return (guess:gsub("[A-Z]", AsciiLower))
end

function ns.BuildLogsURL(name, realm, dungeon)
	local url = CHARACTER_URL:format(ns.REGION, ns.GetRealmSlug(realm), name)
	if dungeon and dungeon.raid and dungeon.raid.wclBossID then
		url = url .. RAID_BOSS_QUERY:format(dungeon.raid.wclZoneID, dungeon.raid.wclBossID, dungeon.difficulty)
	elseif dungeon and dungeon.raid then
		url = url .. RAID_QUERY:format(dungeon.raid.wclZoneID, dungeon.difficulty)
	elseif dungeon then
		url = url .. DUNGEON_QUERY:format(ns.Season.wclZoneID, dungeon.wclEncounterID)
	end
	return url
end

-- Shows the copy popup for a player. fullName may be "Name" or "Name-Realm".
function ns.ShowLogsFor(fullName, realm, dungeon)
	if not fullName or ns.IsSecret(fullName) or fullName == "" then
		ns.Print("Can't read this player's name right now (try again out of combat).")
		return
	end
	local name, playerRealm = ns.SplitNameRealm(fullName, realm)
	dungeon = dungeon or ns.GetListingDungeon() or ns.GetListingRaid(true) or ns.GetGroupRaid() or ns.GetKeystoneDungeon()
	local title = name .. " - " .. (dungeon and dungeon.name or "all dungeons")
	ns.ShowCopyPopup(title, ns.BuildLogsURL(name, playerRealm, dungeon))
end

-- Slash command ---------------------------------------------------------------

local function PrintHelp()
	ns.Print("Commands:")
	print("  /pl opt  - settings: live lookups, filters and the applicant panel")
	print("  /pl panel  - open the PugLogs panel (applicants, my players and search; drag it to move it)")
	print("  /pl players  - your saved players (Good / Okay / Avoid, with notes)")
	print("  /pl find Name-Realm  - a player's runs in every dungeon (also just the start of a name)")
	print("  /pl synced  - what you synced from Warcraft Logs, and when")
	print("  /pl mobs  - choose the mobs whose damage you want to see in tooltips")
	print("  /pl Name-Realm [dungeon]  - link to a player's logs")
	print("  Or right-click an applicant or group member and choose \"Check logs\".")
end

-- Commands that were replaced by buttons and settings: say where they went instead of
-- looking up a player called "paste".
local MOVED = {
	app = "The PugLogs app download link is in /pl opt.",
	sort = "Sort applicants with the buttons at the top of the PugLogs panel.",
	live = "Turn live lookups on or off in /pl opt.",
	wcl = "Use \"Change API Key\" at the bottom of the PugLogs app window.",
}

SLASH_PUGLOGS1 = "/pl"
SLASH_PUGLOGS2 = "/puglogs"
SlashCmdList.PUGLOGS = function(msg)
	msg = strtrim(msg or "")
	if msg == "" or msg:lower() == "help" then
		PrintHelp()
	elseif msg:lower():match("^panel") then -- also the old "/pl panel on"
		if ns.OpenPanel then
			ns.OpenPanel()
		end
	elseif msg:lower() == "players" then
		if ns.OpenMyPlayers then
			ns.OpenMyPlayers()
		else
			ns.Print("My players needs a full restart of WoW after updating PugLogs (/reload isn't enough).")
		end
	elseif msg:lower() == "synced" or msg:lower() == "find" then
		ns.OpenSearch("")
	elseif msg:lower():match("^find%s") then
		ns.OpenSearch(msg:sub(6))
	elseif msg:lower() == "mobs" then
		ns.OpenMobMenu()
	elseif msg == "opt" then
		ns.OpenFilters()
	elseif msg == "paste" then
		ns.OpenPasteBox() -- for groups that aren't listed, where there's no Paste logs button
	elseif MOVED[msg:match("^%a+") or ""] and not msg:find("-", 1, true) then
		ns.Print(MOVED[msg:match("^%a+")])
	elseif ns.HandleLiveSlash and ns.HandleLiveSlash(msg) then
		return
	elseif msg == "debug" then
		local entry = C_LFGList.GetActiveEntryInfo()
		local activityID = entry and entry.activityIDs and entry.activityIDs[1]
		local info = activityID and C_LFGList.GetActivityInfoTable(activityID)
		ns.Print(("Listing activity: %s (%s, map %s)"):format(
			tostring(activityID), tostring(info and info.fullName), tostring(info and info.mapID)))
		local ok, keyMap = pcall(C_MythicPlus.GetOwnedKeystoneChallengeMapID)
		ns.Print("Keystone challenge map: " .. tostring(ok and keyMap))
		local dungeon = ns.GetContextDungeon()
		ns.Print("Detected dungeon: " .. (dungeon and dungeon.name or "none"))
	else
		local player, dungeonText = msg:match("^(%S+)%s*(.*)$")
		local dungeon
		if dungeonText ~= "" then
			dungeon = ns.FindDungeonByName(dungeonText)
			if not dungeon then
				ns.Print("Unknown dungeon: " .. dungeonText)
				return
			end
		end
		ns.ShowLogsFor(player, nil, dungeon)
	end
end

-- First login after installing: explain what needs the PugLogs app.
local welcome = CreateFrame("Frame")
welcome:RegisterEvent("PLAYER_LOGIN")
welcome:SetScript("OnEvent", function()
	PugLogsDB = PugLogsDB or {}
	if PugLogsDB.live == nil then
		ns.SetLive(ns.AppInstalled()) -- first run: on only if the app is installed
	end
	if PugLogsDB.welcomed then
		return
	end
	PugLogsDB.welcomed = true
	C_Timer.After(8, function()
		ns.Print("Thanks for installing PugLogs! Right-click \"Check logs\" and the filters (/pl opt) work right away.")
		if ns.AppInstalled() then
			ns.Print("The PugLogs app is installed - live Warcraft Logs runs are on (turn them off in /pl opt).")
		else
			ns.Print("For live Warcraft Logs runs of your applicants, install the free PugLogs app: the link is in |cffffd100/pl opt|r.")
		end
	end)
end)
