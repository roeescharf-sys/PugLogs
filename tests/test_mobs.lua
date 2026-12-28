-- The Mobs menu: which mobs' damage the tooltips show one by one. Roee: "the addon will let me choose
-- which ones i want to see".
local env, ns = ...
local arena, fangs = 12923, 12993
local overseer, brutalizer, chieftain
for id, name in pairs(ns.Mobs[arena]) do
	if name == "Brutal Overseer" then overseer = id elseif name == "Devouring Brutalizer" then brutalizer = id end
end
for id, name in pairs(ns.Mobs[fangs]) do
	if name == "Ritual Chieftain" then chieftain = id end
end
assert(overseer and brutalizer and chieftain)

ns.SetLive(false)
PugLogsDB.live = false
ns.SyncedLogs = { version = 1, syncedAt = time(), region = "eu", minKey = 22, maxKey = 22,
	mobs = ("%d:%d,%d;%d:%d"):format(arena, brutalizer, overseer, fangs, chieftain),
	dungeons = { [arena] = ([=[bob-kazzak|D|22|1|1776|500000|90|Frost|1797627161|dps|||prio:90000:80|boss:200000:70|mobs:%d=18512:91
eve-kazzak|D|22|1|1776|500000|90|Frost|1797627161|dps]=]):format(overseer) } }
local dungeon
for _, d in ipairs(ns.Season.dungeons) do
	dungeon = d.wclEncounterID == arena and d or dungeon
end

local function Lines(who)
	local out = {}
	local tip = env.NewFrame("GameTooltip")
	tip.AddLine = function(_, text) out[#out + 1] = tostring(text) end
	tip.AddDoubleLine = function(_, left, right) out[#out + 1] = left .. " > " .. right end
	ns.AddRunTooltip(tip, ns.LiveEntry(who, dungeon, "DAMAGER", "Frost"), dungeon)
	return table.concat(out, "\n")
end
assert(not Lines("Bob-Kazzak"):find("Overseer"), "nothing chosen: only the totals")

-- The menu, with the current dungeon first and every list by name.
local function Menu()
	local titles, boxes, other = {}, {}, {}
	local function Description(list)
		return { CreateTitle = function(_, t) titles[#titles + 1] = t end, CreateDivider = function() end,
			CreateCheckbox = function(_, text, is, set, data) list[#list + 1] = { text = text, is = is, set = set, data = data } end,
			CreateButton = function(_, text) other[text] = {} return Description(other[text]) end }
	end
	MenuUtil = { CreateContextMenu = function(_, fill) fill(nil, Description(boxes)) end }
	SlashCmdList.PUGLOGS("mobs")
	return titles, boxes, other
end
ns.GetGroupDungeon = function() return dungeon end
local titles, boxes, other = Menu()
assert(titles[1]:find("Voidscar Arena", 1, true) and #boxes == 2 and boxes[1].text == "Brutal Overseer"
	and boxes[2].text == "Devouring Brutalizer", "the synced mobs of this dungeon, by name")
assert(#other["Altar of Fangs"] == 1 and not other["Voidscar Arena"], "the others in submenus")

for _, box in ipairs(boxes) do
	assert(not box.is(box.data))
	box.set(box.data)
	assert(box.is(box.data))
end
local text = Lines("Bob-Kazzak")
assert(text:find("Brutal Overseer|r > |cff%x+18.5M %(91%)"), text)
assert(text:find("Devouring Brutalizer|r > |cff%x+no damage"), text)
assert(text:find("Brutal Overseer", 1, true) < text:find("Devouring Brutalizer", 1, true), "by name")
assert(not Lines("Eve-Kazzak"):find("Overseer"), "this run's damage was not fetched: says nothing")
boxes[2].set(boxes[2].data)
assert(not Lines("Bob-Kazzak"):find("Brutalizer") and PugLogsDB.mobs[brutalizer] == nil, "off again")

-- A mob the app no longer gets is not shown as "no damage".
ns.ToggleMob(brutalizer)
ns.SyncedLogs.mobs = ("%d:%d"):format(arena, overseer)
assert(not Lines("Bob-Kazzak"):find("Brutalizer"))

-- Without synced data (live lookups only): every mob of the dungeon.
ns.SyncedLogs = nil
ns.GetGroupDungeon = function() return nil end
titles, boxes, other = Menu()
assert(#boxes == 0 and #other["Voidscar Arena"] == 24, #other["Voidscar Arena"])
