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
