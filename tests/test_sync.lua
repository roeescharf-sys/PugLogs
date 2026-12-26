-- Synced leaderboard data works with live QR lookups completely turned off.
local env, ns = ...

local dungeon = ns.Season.dungeons[1] -- Altar of Fangs (12993)
assert(dungeon and dungeon.wclEncounterID == 12993, "expected Altar of Fangs")

-- Live mode OFF: no screenshots, no paste box, only synced data.
ns.SetLive(false)
ns.SyncedLogs = nil
assert(not ns.LiveEnabled(), "live should be off")
assert(not ns.HasSyncedLogs(), "no synced logs initially")

ns.SyncedLogs = {
	version = 1,
	syncedAt = time(),
	region = "eu",
	minKey = 21,
	playerCount = 3,
	entryCount = 4,
	dungeons = {
		[12993] = [=[ownxx-tarren-mill|D|23|1|1737|444360|98|Frost|1797627161|dps|bossdps:86121:92
multirole-kazzak|T|22|1|1810|210000|91|Guardian|1797627161|dps
multirole-kazzak|H|21|1|1900|295000|88|Restoration|1797627161|hps
tvknochén-blackhand|D|21|0|2100|330000|75|Balance|1797627161|dps]=],
	},
}

assert(ns.HasSyncedLogs(), "synced logs should be detected")
assert(ns.LogsAvailable(), "logs should be available without live mode")

-- Exact role & spec match + extra Boss DPS metric.
local e = ns.LiveEntry("Ownxx-TarrenMill", dungeon, "DAMAGER", "Frost")
assert(e and e.synced, "expected synced entry")
assert(e.key == 23 and e.timed == true and e.dps == 444360 and e.percent == 98, "wrong run fields")
assert(e.specMismatch == nil or e.specMismatch == 0, "exact spec should not mismatch")
assert(e.also and e.also.boss and e.also.amount == 86121 and e.also.percent == 92, "missing bossdps extra")

-- Same role, different spec -> orange mismatch (1), without mutating cached entry.
local e2 = ns.LiveEntry("Ownxx-TarrenMill", dungeon, "DAMAGER", "Arcane")
assert(e2 and e2.specMismatch == 1, "different spec in same role should set mismatch 1")
local e3 = ns.LiveEntry("Ownxx-TarrenMill", dungeon, "DAMAGER", "Frost")
assert(e3 and (e3.specMismatch == nil or e3.specMismatch == 0), "cached entry must not be mutated")

-- Different role -> red mismatch (2).
local e4 = ns.LiveEntry("Ownxx-TarrenMill", dungeon, "HEALER", "Holy")
assert(e4 and e4.specMismatch == 2, "different role should set mismatch 2")

-- Multi-role player gets the run matching the role they applied as.
local tank = ns.LiveEntry("Multirole-Kazzak", dungeon, "TANK", "Guardian")
local heal = ns.LiveEntry("Multirole-Kazzak", dungeon, "HEALER", "Restoration")
assert(tank and tank.key == 22 and not tank.hps and tank.runSpec == "Guardian", "expected tank run")
assert(heal and heal.key == 21 and heal.hps and heal.runSpec == "Restoration", "expected healer run")

-- Non-ASCII character name matches Lua's ASCII-only lowercasing.
local nonAscii = ns.LiveEntry("Tvknochén-Blackhand", dungeon, "DAMAGER", "Balance")
assert(nonAscii and nonAscii.key == 21 and nonAscii.timed == false, "non-ASCII name should match")

-- Group lookups (screenshots) stay OFF while group tooltips work.
assert(not ns.GroupLookupsActive(), "group screenshots must remain off when live is off")
