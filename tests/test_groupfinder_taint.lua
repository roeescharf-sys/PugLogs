-- PugLogs must never call Blizzard's applicant-list functions or change Blizzard's applicant list.
-- Doing so taints the Group Finder: "LFGList.lua:1760: attempt to compare a secret number value
-- (execution tainted by 'PugLogs')" when your group changes (reported 13 Nov 2026, BugSack).
local env, ns = ...

-- A Mythic+ listing with applicants, and a filter that changes the result (minimum DPS).
ns.GetListingDungeon = function() return { name = "Test Dungeon" } end
PugLogsDB.filters = PugLogsDB.filters or {}
PugLogsDB.filters.minDps = 300

-- Things that re-apply the filters: a paste, your group changing, the panel's sort buttons.
if ns.OnLiveResultsPasted then ns.OnLiveResultsPasted() end
env.Fire("GROUP_ROSTER_UPDATE")
if ns.OnFiltersChanged then ns.OnFiltersChanged() end
if ns.OnPanelChanged then ns.OnPanelChanged() end
if ns.SetSort then ns.SetSort("rating") end
env.RunTimers()

for _, name in ipairs({ "LFGListApplicationViewer_UpdateResultList", "LFGListApplicationViewer_UpdateResults",
		"LFGListApplicationViewer_UpdateInfo" }) do
	assert(not env.blizzardCalls[name], "PugLogs called Blizzard's " .. name .. " (taints the Group Finder)")
end

-- Blizzard sorting its own list: nothing of PugLogs may run on or change that table.
local applicants = { 3, 1, 2 }
LFGListUtil_SortApplicants(applicants)
assert(#applicants == 3 and applicants[1] == 1 and applicants[2] == 2 and applicants[3] == 3,
	"PugLogs changed Blizzard's applicant list after LFGListUtil_SortApplicants")
