-- Sends your applicants to the PugLogs companion on your computer.
--
-- Addons can't talk to other programs, so when the applicant list changes we briefly
-- draw a QR code in the top-left corner and take a normal screenshot. The companion
-- watches the Screenshots folder, reads the code and deletes the screenshot.
-- Format: see companion/payload.py.
local _, ns = ...

local QUIET_ZONE = 4       -- white border, in squares
-- Bytes per code. A code holds about 30 players, so most lists need one screenshot; longer lists
-- use several codes in a row, a second apart. (It was 350, about 6 players: a list of 25 took four
-- screenshots for every change and the paste box waited 6 seconds for its four.) Codes of this
-- size and larger were read from WoW-quality JPGs at every screen size tried.
local MAX_PAGE_BYTES = 1500
local DEBOUNCE = 1.5       -- seconds to wait for more applicant changes before capturing
local EC_LEVEL = 2         -- QR error correction level M
local SETTLE_FRAMES = 2    -- rendered frames the code is on screen before the screenshot
-- "subtle" (default): dark grey on near-black. "classic": black on white. /pl qr subtle|classic
-- module = screen pixels per QR square (2 survives JPG screenshots).
local STYLES = {
	subtle = { background = 0.05, squares = 0.11, module = 2 },
	classic = { background = 1, squares = 0, module = 2 },
}
local QR_TOP = 100 -- screenshot pixels between the top of the screen and the code (the app expects this)
local FAILSAFE = 4         -- give up on a capture if WoW doesn't report the screenshot

local qrFrame
local texturePool = {}
local usedTextures = 0
local pages, pageIndex = nil, 0
local lastSignature
local savedQuality, savedFormat
local style = STYLES.classic
local pendingTimer
local batchCounter = 0
local failsafeTimer
local verbose = false       -- /pl test prints each step
-- WoW's loading screen covers the code, so screenshots taken during it only show the loading
-- screen (they used to pile up in the Screenshots folder). GetTime() when it came up, or nil.
local loadingSince
local LOADING_MAX = 120     -- seconds: a loading screen that never reported its end stops blocking updates
local sendAfterCapture = false -- the list changed while a capture ran: send it once that one is done

-- QR drawing -------------------------------------------------------------------

local function CreateQRFrame()
	local frame = CreateFrame("Frame", "PugLogsQRFrame", UIParent)
	frame:SetFrameStrata("TOOLTIP")
	frame:SetFrameLevel(10000) -- the highest: cursor rings (e.g. EllesmereUI's, at 9999) can't cover the code
	frame:Hide()
	frame.bg = frame:CreateTexture(nil, "BACKGROUND")
	frame.bg:SetAllPoints()
	return frame
end

local function GetTexture()
	usedTextures = usedTextures + 1
	local tex = texturePool[usedTextures]
	if not tex then
		tex = qrFrame:CreateTexture(nil, "ARTWORK")
		texturePool[usedTextures] = tex
	end
	tex:SetColorTexture(style.squares, style.squares, style.squares, 1)
	tex:Show()
	return tex
end

local function DrawMatrix(matrix)
	qrFrame = qrFrame or CreateQRFrame()
	for i = 1, usedTextures do
		texturePool[i]:Hide()
	end
	usedTextures = 0

	local n = #matrix
	local _, physicalHeight = GetPhysicalScreenSize()
	-- At a render scale below 100% the screenshot has fewer pixels than the screen, so make
	-- the squares bigger to keep style.module real pixels each.
	local renderScale = tonumber(GetCVar("renderScale")) or 1
	local pixels = math.ceil(style.module / math.min(1, math.max(renderScale, 0.25)))
	local unit = pixels * UIParent:GetHeight() / physicalHeight -- one square, in UI units
	-- QR_TOP screenshot pixels below the top edge: other addons put bars in the very corner.
	local top = math.ceil(QR_TOP / math.min(1, math.max(renderScale, 0.25))) * UIParent:GetHeight() / physicalHeight
	qrFrame:ClearAllPoints()
	qrFrame:SetPoint("TOPLEFT", UIParent, "TOPLEFT", 0, -top)
	qrFrame:SetSize((n + 2 * QUIET_ZONE) * unit, (n + 2 * QUIET_ZONE) * unit)

	-- One texture per horizontal run of black squares keeps the texture count low.
	for y = 1, n do
		local x = 1
		while x <= n do
			if matrix[x][y] > 0 then
				local start = x
				while x <= n and matrix[x][y] > 0 do
					x = x + 1
				end
				local tex = GetTexture()
				tex:ClearAllPoints()
				tex:SetPoint("TOPLEFT", qrFrame, "TOPLEFT", (QUIET_ZONE + start - 1) * unit, -(QUIET_ZONE + y - 1) * unit)
				tex:SetSize((x - start) * unit, unit)
			else
				x = x + 1
			end
		end
	end
end

-- Short codes keep the QR small; the companion turns them back into names.
local CLASS_IDS = {
	WARRIOR = 1, PALADIN = 2, HUNTER = 3, ROGUE = 4, PRIEST = 5, DEATHKNIGHT = 6, SHAMAN = 7,
	MAGE = 8, WARLOCK = 9, MONK = 10, DRUID = 11, DEMONHUNTER = 12, EVOKER = 13,
}
local ROLE_CODES = { TANK = "T", HEALER = "H", DAMAGER = "D" }

-- specID -> its position within the class (1-4), the order the companion knows spec names in.
local specPosition
local function SpecPosition(specID)
	if not specPosition then
		specPosition = {}
		for classID = 1, 13 do
			local count = C_SpecializationInfo and C_SpecializationInfo.GetNumSpecializationsForClassID
				and C_SpecializationInfo.GetNumSpecializationsForClassID(classID) or 0
			for index = 1, count do
				local id = GetSpecializationInfoForClassID(classID, index)
				if id then
					specPosition[id] = index
				end
			end
		end
	end
	return specID and specPosition[specID] or 0
end

-- Collecting applicants ----------------------------------------------------------

local function Clean(value)
	if value == nil or ns.IsSecret(value) then
		return nil
	end
	return value
end

-- Your mark for a saved player (My players), sent so the PugLogs app can show it: G, O, A or "".
local MARK_CODES = { good = "G", okay = "O", avoid = "A" }
local function MarkCode(fullName, realm)
	local saved = ns.GetSavedPlayer and ns.GetSavedPlayer(fullName, realm)
	return saved and MARK_CODES[saved.mark] or ""
end

-- Your own key's level, if it's for the listed dungeon. The listing title can't be used: addons
-- only get a placeholder (|K...|k) that WoW swaps for the text when it draws it.
local function GetListingKeyLevel(dungeon)
	if dungeon and not dungeon.raid and ns.GetKeystoneDungeon() == dungeon then
		local ok, level = pcall(C_MythicPlus.GetOwnedKeystoneLevel)
		if ok and Clean(level) then
			return level
		end
	end
	return 0
end

-- Returns the listing's dungeon, one line per applicant member who passes your filters,
-- and how many were filtered out.
local function CollectApplicants()
	local dungeon = C_LFGList.GetActiveEntryInfo() and ns.GetListingTarget()
	if not dungeon then
		return nil, {}, 0
	end
	local lines, filtered = {}, 0
	local applicants = C_LFGList.GetApplicants() or {}
	for index, applicantID in ipairs(applicants) do
		local info = C_LFGList.GetApplicantInfo(applicantID)
		local status = info and Clean(info.applicationStatus)
		local numMembers = Clean(info and info.numMembers) or 0
		-- A group with any filtered player is left out as a whole, like the Group Finder list
		-- hides it (Filters.lua); otherwise its other players would show up in the window alone.
		local groupFiltered = false
		for memberIdx = 1, numMembers do
			if ns.ApplicantFilterReason(applicantID, memberIdx) then
				groupFiltered = true
				break
			end
		end
		groupFiltered = groupFiltered or (ns.ApplicationAvoided and ns.ApplicationAvoided(applicantID)) -- hidden Avoid players aren't sent
		if (status == "applied" or status == "invited") and groupFiltered then
			filtered = filtered + numMembers -- not sent, so never looked up
		elseif status == "applied" or status == "invited" then
			for memberIdx = 1, numMembers do
				local fullName, classFile, _, _, itemLevel, _, _, _, _, assignedRole, _, score, _, _, _, specID =
					C_LFGList.GetApplicantMemberInfo(applicantID, memberIdx)
				fullName, classFile = Clean(fullName), Clean(classFile)
				itemLevel, score = math.floor(Clean(itemLevel) or 0), math.floor(Clean(score) or 0)
				assignedRole = Clean(assignedRole)
				if fullName and classFile then
					local name, realm = ns.SplitNameRealm(fullName)
					lines[#lines + 1] = table.concat({
						index, name, ns.GetRealmSlug(realm), CLASS_IDS[classFile] or 0,
						ROLE_CODES[assignedRole or ""] or "", itemLevel, score, SpecPosition(Clean(specID)),
						MarkCode(fullName),
					}, "\t")
				end
			end
		end
	end
	return dungeon, lines, filtered
end

-- The players in your group (not you), numbered -1, -2, ... so the PugLogs app can tell them
-- from applicants. Their item level isn't known without inspecting, so it's sent as 0.
local function CollectGroup()
	local lines = {}
	if not ns.GroupLookupsActive() then
		return lines
	end
	local specs = {}
	for _, m in ipairs(ns.groupMembers or {}) do
		specs[m.name] = m.specID
	end
	for i = 1, GetNumSubgroupMembers() do
		local unit = "party" .. i
		local name, realm = UnitName(unit)
		local _, classFile = UnitClass(unit)
		name, realm, classFile = Clean(name), Clean(realm), Clean(classFile)
		-- Follower dungeon NPCs (e.g. "Crenna Earth-Daughter") have no logs: don't spend lookups on them.
		local npc = Clean(UnitInPartyIsAI and UnitInPartyIsAI(unit)) or not Clean(UnitIsPlayer(unit))
		if name and classFile and not npc then
			local summary = C_PlayerInfo and C_PlayerInfo.GetPlayerMythicPlusRatingSummary
				and C_PlayerInfo.GetPlayerMythicPlusRatingSummary(unit)
			local score = math.floor(Clean(summary and summary.currentSeasonScore) or 0)
			local _, playerRealm = ns.SplitNameRealm(name, realm)
			lines[#lines + 1] = table.concat({
				-i, name, ns.GetRealmSlug(playerRealm), CLASS_IDS[classFile] or 0,
				ROLE_CODES[Clean(UnitGroupRolesAssigned(unit)) or ""] or "", 0, score, SpecPosition(specs[name]),
				MarkCode(name, realm),
			}, "\t")
		end
	end
	return lines
end

-- Applicants (while you can invite, or for the paste box) plus the players in your group.
local function CollectAll(forRequest)
	local dungeon, lines, filtered = nil, {}, 0
	if forRequest or ns.LiveActive() then
		dungeon, lines, filtered = CollectApplicants()
	end
	local group = CollectGroup()
	if #group > 0 then
		local groupDungeon = ns.GetGroupDungeon() -- (asked even with a listing: it remembers the listing's dungeon)
		dungeon = dungeon or groupDungeon
		if dungeon then
			for _, line in ipairs(group) do
				lines[#lines + 1] = line
			end
		end
	end
	return dungeon, lines, filtered
end

-- What an automatic update holds, as one string: an update is only sent when this changes.
local function Signature(dungeon, lines, filtered)
	return (dungeon and dungeon.name or "-") .. "\n" .. filtered .. "\n" .. table.concat(lines, "\n")
end

local function BuildPages(dungeon, lines, filtered, flags)
	batchCounter = batchCounter + 1
	local batch = GetServerTime() .. "-" .. batchCounter
	if flags == "R" then
		ns.lastPasteRequest = batch -- the companion sends it back with the results
		ns.pasteRequests[batch] = GetTime()
	end
	local encounterID = dungeon and dungeon.wclEncounterID or 0
	local keyLevel = GetListingKeyLevel(dungeon)
	local dungeonName = dungeon and dungeon.name or ""

	local chunks, current, size = {}, {}, 0
	for _, line in ipairs(lines) do
		if size + #line + 1 > MAX_PAGE_BYTES - 60 and #current > 0 then
			chunks[#chunks + 1] = current
			current, size = {}, 0
		end
		current[#current + 1] = line
		size = size + #line + 1
	end
	chunks[#chunks + 1] = current

	local result = {}
	for i, chunk in ipairs(chunks) do
		-- 9th field: flags ("R" = copy request), 10th: how many applicants your filters hid
		local header = table.concat({ "PL2", batch, i, #chunks, ns.REGION, encounterID, keyLevel, dungeonName, flags or "", filtered or 0 }, "\t")
		result[i] = header .. (#chunk > 0 and ("\n" .. table.concat(chunk, "\n")) or "")
	end
	return result
end

-- Capturing ------------------------------------------------------------------------

local function Loading()
	return loadingSince ~= nil and GetTime() - loadingSince < LOADING_MAX
end

local function CanCapture()
	if InCombatLockdown() or Loading() then
		return false
	end
	local ok, active = pcall(C_ChallengeMode.IsChallengeModeActive)
	return not (ok and active)
end

local SendNow, ScheduleSend, StopCapture
local queuedRequest -- a request flag waiting for the running capture to finish

-- Paste-request tracing in chat, for bug reports: /pl debug on|off (off by default).
local function Trace(text)
	if PugLogsDB and PugLogsDB.debugPaste then
		ns.Print("|cff888888[paste] " .. text .. "|r")
	end
end
ns.TracePaste = Trace
ns.pasteRequests = {} -- paste request ID -> GetTime() when it was made
local lastProgressAt -- GetTime() when the running capture last drew a code
local pagesFlag -- request flag carried by the running capture ("R" = paste box), if any
local STALE_AFTER = FAILSAFE + 3
local lastRequestAt -- GetTime() of your last paste request as a group member (it carried the applicants)
local searchHold -- GetTime() until which updates wait for the answer about a player you searched for
local REQUEST_HOLD = 17 -- seconds: the app keeps copying for a paste request for 15 (PASTE_WAIT in app.py)

-- delivered: every screenshot of this capture was saved (so the companion can read it now).
local function FinishCapture(delivered)
	local flag = pagesFlag
	pagesFlag = nil
	if flag == "R" then
		Trace(delivered and "request screenshot(s) saved" or "request capture ended WITHOUT saving")
	end
	pages, pageIndex = nil, 0
	if flag == "R" and ns.OnPasteRequestDone then
		-- Tell the paste box whether its request reached the screenshot folder - unless a newer
		-- request started meanwhile (it reports for itself).
		local batch = ns.lastPasteRequest
		C_Timer.After(0, function()
			if batch == ns.lastPasteRequest then
				pcall(ns.OnPasteRequestDone, delivered)
			end
		end)
	end
	if queuedRequest then
		local flag = queuedRequest
		queuedRequest = nil
		sendAfterCapture = false -- a paste request carries the whole list anyway
		if flag == "R" then
			Trace("update finished - sending the waiting request")
		end
		C_Timer.After(0.2, function() ns.SendRequest(flag) end)
	elseif sendAfterCapture then
		sendAfterCapture = false
		C_Timer.After(0.2, ScheduleSend) -- the list changed while this capture ran
	end
	verbose = false
	if failsafeTimer then
		failsafeTimer:Cancel()
		failsafeTimer = nil
	end
	if savedQuality then
		SetCVar("screenshotQuality", savedQuality)
		savedQuality = nil
	end
	if savedFormat then
		SetCVar("screenshotFormat", savedFormat)
		savedFormat = nil
	end
end

-- Screenshot settings for a capture; restored by FinishCapture. Ordinary JPG screenshots at
-- the highest quality: the faint 2-pixel code survives them, and they are small (lossless TGA
-- screenshots are ~40 MB at 5K and made the game stutter).
local function BeginCapture()
	lastProgressAt = GetTime() -- a capture that stalls even before drawing is still cleared
	savedQuality = GetCVar("screenshotQuality")
	SetCVar("screenshotQuality", "10")
	style = (PugLogsDB.qrStyle == "classic") and STYLES.classic or STYLES.subtle
end

-- Takes the screenshot after the code has been drawn for a couple of frames, then hides the
-- code on the very next frame (WoW captures the frame on screen when Screenshot() is called;
-- saving the file afterwards can take a while, and the code needn't stay up for that).
local awaitingShot = false
-- The times of PugLogs' own screenshots, for the PugLogs app. It deletes every screenshot it reads
-- a code in. One it can't read a code in looks like a screenshot of yours, so the app reads these
-- times (WoW saves them at /reload and logout) to know which leftover files are safe to delete.
local MAX_SHOTS = 2000
local function RememberShot(at)
	local shots = PugLogsDB.shots or {}
	PugLogsDB.shots = shots
	shots[#shots + 1] = at
	if #shots > MAX_SHOTS then
		table.remove(shots, 1)
	end
end
-- WoW names screenshots by the second (WoWScrnShot_MMDDYY_HHMMSS), so a second screenshot in
-- the same second overwrites the first - and that QR code is lost. One screenshot per second.
local lastShotSecond
local frameWaiter = CreateFrame("Frame")
frameWaiter:Hide()
frameWaiter:SetScript("OnUpdate", function(self)
	self.frames = self.frames + 1
	if self.shotTaken then
		self:Hide()
		qrFrame:Hide()
		return
	end
	if self.frames < SETTLE_FRAMES then
		return
	end
	if Loading() or not qrFrame:IsVisible() then
		-- A loading screen or the hidden interface (Alt+Z) would leave the code out of the
		-- screenshot: no screenshot now, the list is sent again later.
		StopCapture()
		return
	end
	if time() == lastShotSecond then
		return -- wait for the next second, so this screenshot gets its own file name
	end
	lastShotSecond = time()
	RememberShot(lastShotSecond)
	-- Mark that we're waiting before asking: WoW can report the screenshot during the call.
	awaitingShot = true
	self.shotTaken = true
	local shotOK, err = pcall(Screenshot)
	if not shotOK then
		table.remove(PugLogsDB.shots) -- no file was written
		awaitingShot = false
		self:Hide()
		ns.Print("Screenshot failed: " .. tostring(err))
		return
	end
	if verbose then
		ns.Print("Screenshot requested.")
	end
end)

-- Ends the running capture without (another) screenshot. An automatic update is sent again the
-- next time anything changes (or after the loading screen), even if the list stays the same.
function StopCapture()
	local update = pages ~= nil and pagesFlag == nil
	if qrFrame then
		qrFrame:Hide()
	end
	frameWaiter:Hide()
	awaitingShot = false
	FinishCapture()
	if update then
		lastSignature = nil
	end
end

local function CaptureNextPage()
	-- The paste box is waiting: its request carries the whole applicant list, so the rest of
	-- this update isn't needed - send the request now instead of making it wait.
	if queuedRequest == "R" and pagesFlag ~= "R" then
		Trace("update cut short for the waiting request")
		FinishCapture()
		return
	end
	pageIndex = pageIndex + 1
	local text = pages and pages[pageIndex]
	if not text then
		FinishCapture(true)
		return
	end
	local ok, matrix = ns.qrcode(text, EC_LEVEL)
	if not ok then
		ns.Print("Could not build QR code: " .. tostring(matrix))
		FinishCapture()
		return
	end
	lastProgressAt = GetTime()
	DrawMatrix(matrix)
	qrFrame.bg:SetColorTexture(style.background, style.background, style.background, 1)
	qrFrame:Show()
	if verbose then
		ns.Print(("Showing QR code %d/%d (%d squares)."):format(pageIndex, #pages, #matrix))
	end
	-- Wait until the code has actually been drawn before the screenshot is taken.
	frameWaiter.frames = 0
	frameWaiter.shotTaken = false
	frameWaiter:Show()
	-- Never leave a capture hanging if the screenshot doesn't report back.
	failsafeTimer = C_Timer.NewTimer(FAILSAFE, function()
		failsafeTimer = nil
		if qrFrame:IsShown() or awaitingShot then
			qrFrame:Hide()
			frameWaiter:Hide()
			awaitingShot = false
			if not Loading() then
				ns.Print("No screenshot was taken, so the window wasn't updated. Try /pl test.")
			end
			FinishCapture()
		end
	end)
end

-- A capture that hasn't moved for a while (e.g. WoW never reported its screenshot) is
-- abandoned, so it can't block later updates and paste requests forever.
-- dropQueued: the caller is a request about to be sent itself, so a waiting one isn't needed.
local function ClearStaleCapture(dropQueued)
	if pages and lastProgressAt and GetTime() - lastProgressAt > STALE_AFTER then
		if dropQueued then
			queuedRequest = nil
		end
		StopCapture() -- sends a still-waiting request right after
	end
end

function SendNow(force)
	pendingTimer = nil
	ClearStaleCapture()
	if pages then
		-- A capture is running: send the newest list right after it. (Dropping it left new
		-- applicants unknown to the app until the paste box asked, so the paste had to wait for them.)
		sendAfterCapture = true
		return
	end
	if not (ns.LiveActive() or ns.GroupLookupsActive()) then
		return -- live lookups off, or you can't invite and aren't in a group: no screenshots
	end
	if not CanCapture() then
		return -- retried when combat or the loading screen ends
	end
	if not force and not ns.LiveActive() and lastRequestAt and GetTime() - lastRequestAt < REQUEST_HOLD then
		-- As a group member the update holds only your group. The app would swap it for the
		-- applicants the paste box just sent, while it is still copying their runs: send it after.
		pendingTimer = C_Timer.NewTimer(REQUEST_HOLD - (GetTime() - lastRequestAt) + 0.1, function() SendNow(false) end)
		return
	end
	if searchHold and not force and GetTime() < searchHold then
		pendingTimer = C_Timer.NewTimer(searchHold - GetTime() + 0.1, function() SendNow(false) end)
		return
	end
	local dungeon, lines, filtered = CollectAll(false)
	local signature = Signature(dungeon, lines, filtered)
	if signature == lastSignature and not force then
		return
	end
	if not dungeon and lastSignature == nil and not force then
		return -- nothing listed and nothing sent yet
	end
	lastSignature = signature
	pages = BuildPages(dungeon, lines, filtered)
	pageIndex = 0
	BeginCapture()
	CaptureNextPage()
end

function ScheduleSend()
	if pendingTimer then
		pendingTimer:Cancel()
	end
	pendingTimer = C_Timer.NewTimer(DEBOUNCE, function() SendNow(false) end)
end

-- The paste box about a searched player closed: the app gets your applicants and group back.
function ns.EndSearchRequest()
	searchHold = nil
	ScheduleSend()
end

-- Events ---------------------------------------------------------------------------

local events = CreateFrame("Frame")
events:RegisterEvent("ADDON_LOADED")
events:RegisterEvent("LFG_LIST_APPLICANT_LIST_UPDATED")
events:RegisterEvent("LFG_LIST_APPLICANT_UPDATED")
events:RegisterEvent("LFG_LIST_ACTIVE_ENTRY_UPDATE")
events:RegisterEvent("PLAYER_REGEN_ENABLED")
events:RegisterEvent("PARTY_LEADER_CHANGED") -- becoming leader or assistant starts the updates
events:RegisterEvent("GROUP_ROSTER_UPDATE")
events:RegisterEvent("SCREENSHOT_SUCCEEDED")
events:RegisterEvent("SCREENSHOT_FAILED")
events:RegisterEvent("LOADING_SCREEN_ENABLED")
events:RegisterEvent("LOADING_SCREEN_DISABLED")
events:SetScript("OnEvent", function(_, event, arg1)
	if event == "ADDON_LOADED" then
		if arg1 == "PugLogs" then
			PugLogsDB = PugLogsDB or {} -- the live default is decided at login (Core.lua)
		end
	elseif event == "LOADING_SCREEN_ENABLED" then
		loadingSince = GetTime()
		if pages and not awaitingShot then
			StopCapture() -- its screenshot would show the loading screen, not the code
		end
	elseif event == "LOADING_SCREEN_DISABLED" then
		loadingSince = nil
		ScheduleSend() -- whatever changed meanwhile, and an update the loading screen stopped
	elseif event == "SCREENSHOT_SUCCEEDED" or event == "SCREENSHOT_FAILED" then
		if pages and awaitingShot then
			awaitingShot = false
			if failsafeTimer then
				failsafeTimer:Cancel()
				failsafeTimer = nil
			end
			qrFrame:Hide()
			if event == "SCREENSHOT_FAILED" and PugLogsDB.shots then
				table.remove(PugLogsDB.shots) -- no file was written
			end
			if verbose then
				ns.Print(event == "SCREENSHOT_SUCCEEDED" and "Screenshot saved." or "WoW reported that the screenshot failed.")
			end
			if event == "SCREENSHOT_SUCCEEDED" then
				-- Hide the "Screen captured" message for our own screenshots.
				C_Timer.After(0, function()
					if ActionStatus and ActionStatus:IsShown() then
						ActionStatus:Hide()
					end
				end)
			end
			C_Timer.After(0.2, CaptureNextPage)
		end
	else
		ns.RememberGroupDungeon() -- the listing's dungeon, kept for the group after the listing ends
		ScheduleSend()
	end
end)

-- Slash commands, called from Core.lua --------------------------------------------

-- Live lookups turned on: send the current applicants right away.
ns.OnLiveChanged(function(on)
	if on then
		ScheduleSend()
	end
end)

-- Filters changed in the options: send the new (filtered) applicant list.
function ns.OnFiltersChanged()
	ScheduleSend()
end

-- "Look up again": asks the PugLogs app to fetch these players from Warcraft Logs again
-- even though their lookup is saved ("F" code with just their names).
function ns.SendRefresh(fullName, dungeon)
	ClearStaleCapture(true)
	if pages or not CanCapture() then
		ns.Print("Busy or in combat - try \"Look up again\" in a moment.")
		return false
	end
	local name, realm = ns.SplitNameRealm(fullName)
	pages = BuildPages(dungeon, { table.concat({ 0, name, ns.GetRealmSlug(realm), 0, "", 0, 0, 0 }, "\t") }, 0, "F")
	pagesFlag = "F"
	pageIndex = 0
	BeginCapture()
	CaptureNextPage()
	return true
end

-- Sends a request to the companion:
--   "R" = put the results on the clipboard (the paste box). It carries the current applicant
--         list, so players who applied a moment ago are looked up before the copy.
--   "S" = show the API key page (one tiny code, no players).
function ns.SendRequest(flag)
	if flag == "R" then
		Trace(("request: pages=%s waiting=%s live=%s"):format(tostring(pages and #pages), tostring(queuedRequest),
			tostring(ns.LiveEnabled())))
	end
	ClearStaleCapture(true)
	if not ns.LiveEnabled() then
		ns.Print("Live lookups with the PugLogs app are off - turn them on in /pl opt.")
		return
	end
	if pages then
		queuedRequest = flag -- sent right after the running capture
		if flag == "R" then
			Trace("busy with an update - request waits for it")
		end
		if flag == "R" and ns.OnPasteRequestStatus then
			pcall(ns.OnPasteRequestStatus, "queued")
		end
		return
	end
	if not CanCapture() then
		ns.Print("Can't reach the PugLogs window in combat or during a key - try again after.")
		Trace("not sent: in combat or a key")
		if flag == "R" and ns.OnPasteRequestDone then
			pcall(ns.OnPasteRequestDone, false)
		end
		return
	end
	local dungeon, lines, filtered
	local search = flag == "R" and ns.searchTarget
	if search then
		-- A player you searched for: the request holds only them (number 0). The app then has them
		-- instead of your applicants, so your list is sent again when the paste box closes.
		local name, realm = ns.SplitNameRealm(search.fullName)
		dungeon, filtered = search.dungeon, 0
		lines = { table.concat({ 0, name, ns.GetRealmSlug(realm), 0, ROLE_CODES[search.role or ""] or "", 0, 0, 0 }, "\t") }
		lastSignature = nil
		searchHold = GetTime() + REQUEST_HOLD
		pages = BuildPages(dungeon, lines, filtered, flag)
	elseif flag == "R" then
		dungeon, lines, filtered = CollectAll(true)
	end
	if search then
		Trace("request for a searched player")
	elseif dungeon then
		-- The next automatic update is only needed once its own list changes. As a group member
		-- that list is just your group: compared with this request's list (applicants too) it
		-- always looked new, went out right after the request and replaced the applicants in the app.
		if ns.LiveActive() then
			lastSignature = Signature(dungeon, lines, filtered)
		else
			lastSignature = Signature(CollectAll(false))
			lastRequestAt = GetTime()
		end
		pages = BuildPages(dungeon, lines, filtered, flag)
	else
		batchCounter = batchCounter + 1
		local batch = "req-" .. GetServerTime() .. "-" .. batchCounter
		if flag == "R" then
			ns.lastPasteRequest = batch
			ns.pasteRequests[batch] = GetTime()
		end
		pages = { table.concat({ "PL2", batch, 1, 1, ns.REGION, 0, 0, "", flag }, "\t") }
	end
	pagesFlag = flag
	pageIndex = 0
	if flag == "R" then
		Trace(("sending %d code(s), id %s, %d player(s)"):format(#pages, tostring(ns.lastPasteRequest), #(lines or {})))
		if ns.OnPasteRequestStatus then
			pcall(ns.OnPasteRequestStatus, "sending", #pages)
		end
	end
	BeginCapture()
	CaptureNextPage()
end

function ns.RequestCopy()
	ns.SendRequest("R")
end

function ns.HandleLiveSlash(msg)
	-- Troubleshooting commands, left out of the /pl help on purpose.
	if msg == "send" then
		SendNow(true)
		return true
	elseif msg == "qr subtle" or msg == "qr classic" then
		PugLogsDB.qrStyle = msg:sub(4)
		ns.Print("QR style: " .. PugLogsDB.qrStyle .. (PugLogsDB.qrStyle == "subtle" and " (faint dark code)." or " (black and white)."))
		return true
	elseif msg == "debug on" or msg == "debug off" then
		PugLogsDB.debugPaste = (msg == "debug on")
		ns.Print("Paste debug lines " .. (PugLogsDB.debugPaste and "on." or "off."))
		return true
	elseif msg == "test" then
		ClearStaleCapture(true)
		if pages then
			ns.Print("A capture is already running.")
			return true
		end
		verbose = true
		lastSignature = nil
		pages = { table.concat({ "PL2", "test-" .. GetServerTime(), 1, 1, ns.REGION, 0, 0, "" }, "\t") }
		pageIndex = 0
		BeginCapture()
		CaptureNextPage()
		return true
	end
	return false
end
