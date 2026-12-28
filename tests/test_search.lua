-- Finding any player in the synced data (Search tab), what is synced and when, priority damage,
-- and the leader's runs on a group in the Group Finder's search results.
local env, ns = ...

local day = 86400
local fangs, second = ns.Season.dungeons[1], ns.Season.dungeons[2]
ns.SetLive(false)
PugLogsDB.live = false
ns.SyncedLogs = {
	version = 1, syncedAt = time(), region = "eu", minKey = 21, maxKey = 22,
	history = ([=[%d|MAGE:Frost|23|99|%d
%d|MAGE:Frost|21|22|%d
%d|DEATHKNIGHT:Frost|21|22|%d
%d|PRIEST:Holy|21|22|%d]=]):format(fangs.wclEncounterID, time() - 9 * day, fangs.wclEncounterID, time(),
		fangs.wclEncounterID, time() - 3 * day, second.wclEncounterID, time()),
	dungeons = {
		[fangs.wclEncounterID] = [=[bob-tarren-mill|D|23|1|1737|444360|98|Frost|1797627161|dps|bossdps:86121:92||prio:142000:81|boss:202421:93
bobby-kazzak|D|21|1|1737|300000|50|Fire|1797627161|dps
Éclair-kazzak|D|22|1|1700|300000|60|Fire|1797627161|dps
aбоб-gordunni|H|21|0|1700|300000|60|Holy|1797627161|hps]=],
		[second.wclEncounterID] = [=[bob-tarren-mill|H|22|1|1800|200000|70|Holy|1797627161|hps
bob-kazzak|D|21|0|1800|200000|70|Frost|1797627161|dps]=],
	},
}

-- The first line of a dungeon is found too, whole names only, with the 13th field.
local e = ns.LiveEntry("Bob-TarrenMill", fangs, "DAMAGER", "Frost")
assert(e and e.key == 23 and e.prio.amount == 142000 and e.prio.percent == 81, "first line, priority damage")
assert(ns.PriorityShare(e) == 32, "share of the overall damage: " .. tostring(ns.PriorityShare(e)))
assert(ns.LiveEntry("Bo-TarrenMill", fangs, "DAMAGER", "Frost") == nil, "a part of a name is no match")

-- Each run has the date of the sync its key and spec came from; two specs called Frost: the older.
assert(math.floor((time() - e.lookedUpAt) / day) == 9, "+23 was synced 9 days ago")
assert(math.floor((time() - ns.LiveEntry("Bob-TarrenMill", second, "HEALER", "Holy").lookedUpAt) / day) == 0, "today")
assert(ns.SyncedRangeText(fangs) == "+21+" and ns.SyncedRangeText(second) == "+21-+22",
	"a range per dungeon: " .. tostring(ns.SyncedRangeText(fangs)))

-- Overview.
local over = ns.SyncedOverview()
assert(#over == #ns.Season.dungeons and over[1].has and #over[1].ranges == 2, "two ranges in the first dungeon")
assert(not over[3].has and #over[3].ranges == 0, "nothing for the third")

-- Search: exact names first, any case, other alphabets, a realm (also half typed).
local function Names(text)
	local out = {}
	for _, p in ipairs((ns.SearchPlayers(text, 50))) do out[#out + 1] = p.who end
	return table.concat(out, " ")
end
assert(Names("BOB") == "bob-tarren-mill bob-kazzak bobby-kazzak", Names("BOB"))
assert(Names("bob-TarrenMill") == "bob-tarren-mill" and Names("Bob - Tarr") == "bob-tarren-mill", Names("bob-tarr"))
assert(Names("éclair") == "Éclair-kazzak" and Names("ÉCLAIR") == "Éclair-kazzak", "accents: " .. Names("éclair"))
assert(Names("b") == "" and Names("") == "" and Names("%a+") == "", "too short, or no pattern")
local _, more = ns.SearchPlayers("bo", 1)
assert(more, "says when there are more")
assert(ns.ProperName("яША") == "Яша" and ns.ProperName("ёЖ") == "Ёж", ns.ProperName("яША"))

local runs = ns.PlayerRuns("bob-tarren-mill")
assert(#runs == #ns.Season.dungeons and runs[1].entry.key == 23 and runs[2].role == "HEALER" and not runs[3].entry, "runs")

-- The panel's Search tab.
PVEFrame = env.NewFrame("Frame")
env.Fire("PLAYER_LOGIN")
local function Shown()
	env.RunTimers()
	local out = {}
	for _, f in ipairs(env.frames) do
		if rawget(f, "run") and rawget(f, "load") and f.shown then out[#out + 1] = f end
	end
	return out
end
ns.OpenSearch("")
local rows = Shown()
assert(#rows == #ns.Season.dungeons and rows[1].run.text:find("+21-+22", 1, true) and rows[3].run.text:find("not synced"), "overview rows")
ns.OpenSearch("bob")
rows = Shown()
assert(#rows == 3, "three players: " .. #rows)
rows[1].scripts.OnClick(rows[1])
rows = Shown()
assert(#rows == #ns.Season.dungeons + 1 and rows[2].run.text:find("+23", 1, true), "Bob's dungeons")
assert(not rows[2].load.shown and rows[2].logs.shown, "no app lookups while live is off")
for _, row in ipairs(rows) do row.scripts.OnEnter(row) end
ns.OpenSearch("Nobody-Kazzak")
rows = Shown()
assert(rows[1].name.text:find("Nobody") and rows[2].logs.fullName == "Nobody-kazzak", "someone unknown opens too")
PugLogsDB.panelTab = "applicants"
ns.OnPanelChanged()
assert(#Shown() == 0, "the applicants tab has none of those rows")

-- Group Finder search results: the leader, and members only when WoW names them.
local lines = {}
local tip = { AddLine = function(_, t) lines[#lines + 1] = t end, Show = function() end,
	AddDoubleLine = function(_, a, b) lines[#lines + 1] = a .. " " .. b end }
local members = {
	{ classFilename = "PRIEST", assignedRole = "HEALER", specName = "Holy" },
	{ classFilename = "MAGE", assignedRole = "DAMAGER", specName = "Frost", isLeader = true },
}
local info = { leaderName = "Bob-TarrenMill", numMembers = 2, activityIDs = { 1930 } }
C_LFGList.GetSearchResultInfo = function() return info end
C_LFGList.GetSearchResultPlayerInfo = function(_, i) return members[i] end
local function Tooltip()
	lines = {}
	LFGListUtil_SetSearchEntryTooltip(tip, 7)
	return table.concat(lines, "\n")
end
local text = Tooltip()
assert(text:find("Bob", 1, true) and text:find("+23", 1, true) and text:find("142K Priority DPS", 1, true), text)
assert(text:find("202K Boss DPS (93)", 1, true) and not text:find("86K", 1, true), "the boss fights' own DPS replaces Warcraft Logs' number: " .. text)
assert(not text:find("%-TarrenMill"), "only the name")
members[1].name = "Bobby-Kazzak"
text = Tooltip()
assert(text:find("Bob |cff999999(leader)", 1, true) < text:find("Bobby", 1, true), "the leader first: " .. text)
-- WoW leaves the realm out of the members' names, also the leader's (Roee: "how is this possible?",
-- everyone in a listed group had no log): the leader has it in leaderName, the others are found by name and class.
members[1].name, members[2].name = "Bobby", "Bob"
members[1].classFilename, members[1].assignedRole, members[1].specName = "MAGE", "DAMAGER", "Fire"
text = Tooltip()
assert(text:find("+23", 1, true) and not text:find("No +21", 1, true), "the leader's realm is known: " .. text)
assert(text:find("Bobby |cff999999(Kazzak)", 1, true) and text:find("+21", 1, true), "a member of another realm: " .. text)
members[1].name, members[1].classFilename, members[1].specName = "Bob", "DEATHKNIGHT", "Frost" -- two Bobs play a spec called Frost
text = Tooltip()
assert(text:find("2 players have this name", 1, true), "two namesakes: " .. text)
members[1].name = "Zed"
assert(Tooltip():find("No synced run of anyone with this name", 1, true), "no one of that name")
members[2].name = nil
info.leaderName, members[1].name = "Bob-Kazzak", nil
text = Tooltip()
assert(text:find("Best elsewhere: " .. second.name, 1, true), text)
info.activityIDs = { 1 }
assert(Tooltip() == "", "nothing for other activities")
info.activityIDs = { 1930 }
-- Secret values: say nothing, and never an error.
issecretvalue = function(v) return v == "Bob-Kazzak" or v == true end
assert(Tooltip() == "", "a secret leader name")
issecretvalue = function() return false end
C_LFGList.GetSearchResultInfo = function() error("no") end
assert(Tooltip() == "", "errors stay inside")

-- Hovering a player with no run in this dungeon (Roee: "this guy somehow isnt in my
-- sync?"; they had done the key minutes before): says when it was synced, and their best run elsewhere.
UnitName = function() return "Bob", "Kazzak" end
UnitIsPlayer = function() return true end
UnitGroupRolesAssigned = function() return "DAMAGER" end
C_LFGList.GetActiveEntryInfo = function() return { activityIDs = { 1930 } } end
C_LFGList.GetApplicantInfo = function() return { applicationStatus = "applied", numMembers = 1 } end
C_LFGList.GetApplicantMemberInfo = function() return "Bob-Kazzak", "MAGE", nil, nil, 700, nil, nil, nil, nil, "DAMAGER", nil, 3000 end
GameTooltip.AddLine, GameTooltip.AddDoubleLine = tip.AddLine, tip.AddDoubleLine
for _, live in ipairs({ true, false }) do
	PugLogsDB.live = live
	lines = {}
	ns.AddApplicantTooltip(1, 1)
	text = table.concat(lines, "\n")
	assert(text:find("log here when you synced (", 1, true) and text:find("Best elsewhere: " .. second.name, 1, true), text)
	assert(not text:find("Not loaded yet") and (text:find("Paste logs", 1, true) ~= nil) == live, text)
end
