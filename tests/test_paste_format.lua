-- Live.lua reads the app's paste text: a player whose name belongs to another character on
-- Warcraft Logs counts as "no logs", with a line that says why.
local env, ns = ...

local data = ns.ParseLiveData("PLR1;61877;0;Temple of Sethraliss;Samename-blackrock,0,other,Druid;"
	.. "Nologs-blackrock,0;Hider-blackrock,0,hidden;Vague-blackrock,0,other;!keep,7")
local other = data.players["samename-blackrock"]
assert(other and other.none and other.other == "Druid" and not other.hidden, "another character's runs: no logs")
assert(ns.OtherCharacterText(other):find("another character (Druid)", 1, true), ns.OtherCharacterText(other))
local plain = data.players["nologs-blackrock"]
assert(plain.none and plain.other == nil and not plain.hidden, "plain no logs")
assert(data.players["hider-blackrock"].hidden and data.players["hider-blackrock"].other == nil, "hidden logs")
assert(data.players["vague-blackrock"].other == "", "the class may be missing")
assert(not ns.OtherCharacterText(data.players["vague-blackrock"]):find("(", 1, true), "then no brackets")
assert(data.count == 4, "four players: " .. data.count)

-- Field 33: damage to priority targets. Older apps don't send it.
local fields = { "Prio-kazzak", "21", "1", "1800", "300000", "80" }
for i = #fields + 1, 32 do fields[i] = "" end
fields[33], fields[34], fields[35] = "120000", "250000", "262011=10000 270306=0"
local prio = ns.ParseLiveData("PLR1;12993;0;Altar of Fangs;" .. table.concat(fields, ",") .. ";Old-kazzak,21,1,1800,300000,80;!keep,7")
assert(prio.players["prio-kazzak"].prio.amount == 120000 and ns.PriorityShare(prio.players["prio-kazzak"]) == 40, "priority damage")
assert(prio.players["prio-kazzak"].bossFight.amount == 250000 and prio.players["old-kazzak"].bossFight == nil, "boss-fight DPS")
assert(prio.players["prio-kazzak"].mobs[262011].amount == 10000000 and prio.players["prio-kazzak"].mobs[270306].amount == 0
	and prio.players["old-kazzak"].mobs == nil, "damage per mob")
assert(prio.players["old-kazzak"].prio == nil, "none from older apps")
