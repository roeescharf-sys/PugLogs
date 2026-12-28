-- Shows the companion's results in the Group Finder applicant tooltip.
--
-- Addons can't receive data from other programs while the game runs, but they can accept
-- text you paste. The companion keeps its results on the clipboard; open the paste box
-- (button on the applicant list, or a key binding) and press Cmd+V / Ctrl+V.
-- Format (one line, from companion/export.py):
--   PLR1;encounterID;keyLevel;dungeonName;record;record;...
--   record = name-realmslug,key,timed,seconds,dps,percent,interrupts,dispels,deaths,damageTaken,reason,
--            runSpec,specMismatch,metric,lookedUpAt   (specMismatch: 0 = same spec, 1 = other spec
--            same role, 2 = different role; metric: "hps" = healing per second, "bossdps" = damage
--            to bosses, else damage;
--            lookedUpAt: when the app fetched it from Warcraft Logs, Unix time)
--            [,metric2,amount2,percent2]   (a second number, e.g. a tank's HPS)
--            [,topKey,topSeconds,topReason]   (their highest timed run has no log; the fields
--            before it are their best logged run, key 0 if nothing has a log)
--            [,metric3,amount3,percent3]   (fields 22-24: a third number, e.g. Boss DPS)
--            [,overKey,overSeconds,overAmount,overPercent,overReason]   (fields 25-29: their highest
--            run was over time, above the run shown; amount/percent empty when it has no log)
--            [,DPS,DPS2,DPS3]   (fields 30-32: a one-boss raid's best kill)
--            [,priority]   (field 33: damage per second to the big trash enemies in that run)
--            [,bossfight]   (field 34: damage to bosses per second of boss fight)
--            [,mobs]        (field 35: "252053=18512 ...": damage to each chosen mob, in thousands)
--   "!keep,7" = keep these results for 7 days (the app's "Keep lookups for" setting)
-- Pasted results are kept per dungeon (PugLogsDB.liveSaved), so a player who applies again
-- still shows their run without a new paste.
--   (stats fields are empty when not loaded; "name-realmslug,0" = no logs in this dungeon,
--    "name-realmslug,0,hidden" = they hid their rankings on Warcraft Logs,
--    "name-realmslug,0,other,Druid" = Warcraft Logs only has runs of another character (a Druid)
--    under this name, e.g. after a rename: no logs for this one)
--   "!pending,N[,copyUntil,who:waiting,who:error,...]" = N applicants still being looked up; the app
--   copies again as they finish until copyUntil (Unix time); players not looked up yet because of
--   Warcraft Logs' hourly limit ("waiting") or a failed lookup ("error"). Older addons read only N.
--   "retry:<unix time>" among them = when the app looks up the waiting ones; "off:who" = not looked
--   up (nothing ticked for their role in the app's Settings).
local _, ns = ...

local MAGIC = "PLR1"

local pasteFrame

-- Parsing ------------------------------------------------------------------------

local function Num(text)
	return tonumber(text)
end

-- "252053=18512:91,..." -> { [252053] = { amount = 18512000, percent = 91 } }
local function ParseMobs(text, separator)
	local mobs
	for part in text:gmatch("[^" .. separator .. "]+") do
		local id, amount, percent = part:match("^(%d+)=(%d+):?(%d*)$")
		if id then
			mobs = mobs or {}
			mobs[tonumber(id)] = { amount = tonumber(amount) * 1000, percent = tonumber(percent) }
		end
	end
	return mobs
end

local function Parse(text)
	local parts = { strsplit(";", text) }
	if parts[1] ~= MAGIC then
		return nil
	end
	local data = {
		encounterID = Num(parts[2]) or 0,
		keyLevel = Num(parts[3]) or 0,
		dungeon = parts[4] or "",
		players = {},
		count = 0,
		at = time(),
	}
	for i = 5, #parts do
		local f = { strsplit(",", parts[i]) }
		local who = f[1]
		if who == "!pending" then
			data.pending = Num(f[2]) or 0 -- applicants the companion was still looking up
			data.copyUntil = Num(f[3]) -- older apps don't send it (they don't keep copying)
			local retryAt
			for i = 4, #f do
				retryAt = retryAt or Num(f[i]:match("^retry:(%d+)$"))
			end
			for i = 4, #f do
				local name, status = f[i]:match("^(.+):(%a+)$")
				local off = f[i]:match("^off:(.+)$")
				if off then
					data.players[off:lower()] = { none = true, off = true }
				elseif name then
					data.players[name:lower()] = { none = true, waiting = status == "waiting" or nil, failed = status == "error" or nil,
						retryAt = status == "waiting" and retryAt or nil }
				end
			end
		elseif who == "!req" then
			data.request = f[2] -- the paste request these results answer
		elseif who == "!keep" then
			data.keepDays = Num(f[2])
		elseif who and who ~= "" then
			local key = Num(f[2]) or 0
			local topKey = Num(f[19])
			local player = key == 0 and not topKey and { none = true, hidden = f[3] == "hidden",
				other = f[3] == "other" and (f[4] or "") or nil } or {
				key = key,
				timed = f[3] == "1",
				seconds = Num(f[4]),
				dps = Num(f[5]),
				percent = Num(f[6]),
				interrupts = Num(f[7]),
				dispels = Num(f[8]),
				deaths = Num(f[9]),
				damageTaken = Num(f[10]),
				reason = f[11],
				runSpec = f[12],
				specMismatch = Num(f[13]) or 0,
				hps = f[14] == "hps", -- the amount is healing per second (healers)
				boss = f[14] == "bossdps", -- the amount is damage to bosses per second
				lookedUpAt = Num(f[15]),
				also = f[16] and f[16] ~= "" and { hps = f[16] == "hps", boss = f[16] == "bossdps", amount = Num(f[17]), percent = Num(f[18]), raidAmount = Num(f[31]) } or nil,
				also2 = f[22] and f[22] ~= "" and { hps = f[22] == "hps", boss = f[22] == "bossdps", amount = Num(f[23]), percent = Num(f[24]), raidAmount = Num(f[32]) } or nil,
				prio = Num(f[33]) and { amount = Num(f[33]) } or nil, -- damage to priority targets
				bossFight = Num(f[34]) and { amount = Num(f[34]) } or nil, -- DPS in the boss fights
				mobs = f[35] and ParseMobs(f[35], " ") or nil, -- total damage to each chosen mob
				raidAmount = Num(f[30]), -- one-boss raid: DPS or HPS of the best kill (older apps: nil)
			}
			if topKey then -- key/seconds/timed become the highest run, log* the best logged one
				player.noLog = true
				player.logKey = key > 0 and key or nil
				player.logSeconds, player.logTimed = player.seconds, player.timed
				player.key, player.seconds, player.timed = topKey, Num(f[20]), true
				player.reason = f[21]
			end
			if Num(f[25]) and not player.none then
				player.over = { key = Num(f[25]), seconds = Num(f[26]), amount = Num(f[27]), percent = Num(f[28]), reason = f[29] }
			end
			data.players[who:lower()] = player
			data.count = data.count + 1
		end
	end
	return data
end

ns.ParseLiveData = Parse -- used by tests

-- Paste box ------------------------------------------------------------------------

local PASTE_KEY = IsMacClient() and "Cmd+V" or "Ctrl+V"
local COPY_TIME = 1.2 -- seconds the companion needs after the request's screenshot is saved
local GIVE_UP_AFTER = 15 -- seconds without the request getting through
local readyTimer
local ready = false
local requestCodes = 1 -- QR codes in the current request (more codes take the companion longer)
local retries = 0
local MAX_RETRIES = 10
local openedAt -- GetTime() when the paste box was opened
local readyAt -- GetTime() when the box last said "Ready"
-- A wrong paste soon after "Ready" is usually the app still copying: asking again (new codes
-- on screen) only delays it further, pasting once more works.
local RESEND_AFTER = 8
-- Results with players still being looked up: the box stays open while the app copies again as
-- their lookups finish (it says until when), and says Ready for the rest after MORE_TIME.
local MORE_TIME = 2
local loadedRequest -- the request whose answer last closed the box

local function SetWarning(text)
	pasteFrame.warning:SetText(text or "")
	pasteFrame:SetHeight(text and 96 + (pasteFrame.warning:GetStringHeight() or 12) + 4 or 96)
end

local function SetHint(text, r, g, b)
	pasteFrame.hint:SetText(text)
	pasteFrame.hint:SetTextColor(r or 1, g or 1, b or 1)
end

-- After "Ready", a paste that isn't the answer to this box's request (your own clipboard,
-- a screenshot, older results) asks the companion again, so pressing Cmd+V once more works.
local function StartFallback()
	if readyTimer then
		readyTimer:Cancel()
	end
	-- "Ready" comes from ns.OnPasteRequestDone once the request really went out; this is a fallback.
	readyTimer = C_Timer.NewTimer(GIVE_UP_AFTER, function()
		readyTimer = nil
		ready = true
		readyAt = GetTime()
		SetHint(("Taking long - press %s to try, or click Copy for WoW in the PugLogs window."):format(PASTE_KEY), 1, 0.7, 0.3)
	end)
end

local function AskAgain(why)
	if retries >= MAX_RETRIES then
		SetWarning(("No answer from the PugLogs app - is it running? Start it, then press %s again."):format(PASTE_KEY))
		SetHint(why .. (" Click Copy for WoW in the PugLogs window, then press %s."):format(PASTE_KEY), 1, 0.4, 0.3)
		return
	end
	retries = retries + 1
	ready = false
	SetHint(why .. (" Trying again... press %s when it says Ready."):format(PASTE_KEY), 1, 0.7, 0.3)
	StartFallback()
	ns.RequestCopy()
end

-- The paste wasn't the answer to this box. Ask the app again only when it has had plenty of
-- time to answer; otherwise the next Cmd+V usually works.
local function WrongPaste(why)
	if readyAt and GetTime() - readyAt >= RESEND_AFTER then
		AskAgain(why)
		return
	end
	SetHint(why .. (" Press %s again."):format(PASTE_KEY), 1, 0.7, 0.3)
end

local function OnPasted(editBox)
	local text = strtrim(editBox:GetText() or "")
	if text == "" then
		return
	end
	editBox:SetText("")
	local data = Parse(text)
	ns.TracePaste(("pasted %s, request %s, waiting for %s"):format(data and "results" or "other text",
		tostring(data and data.request), tostring(ns.lastPasteRequest)))
	if not data then
		if ready then
			WrongPaste("That wasn't PugLogs results.")
		else
			SetHint(("Not ready yet - wait for \"Ready\", then press %s."):format(PASTE_KEY), 1, 0.7, 0.3)
		end
		return
	end
	-- Accept the answer to any request this box made (an earlier one is only seconds old).
	-- Anything else on the clipboard is older results (e.g. from a previous paste) and would
	-- hide newer applicants.
	local requested = data.request and ns.pasteRequests[data.request]
	local fromThisBox = requested and openedAt and requested >= openedAt
	if data.request and not fromThisBox then
		if ready then
			WrongPaste("Those were older results.")
		else
			SetHint(("Not ready yet - wait for \"Ready\", then press %s."):format(PASTE_KEY), 1, 0.7, 0.3)
		end
		return
	end
	if not ready and not fromThisBox then
		SetHint(("Not ready yet - wait for \"Ready\", then press %s."):format(PASTE_KEY), 1, 0.7, 0.3)
		return
	end
	if data.encounterID == 0 and data.count == 0 then
		if fromThisBox and data.request:find("^req%-") then
			-- The request carried no dungeon and the app has none either: asking again can't help.
			if readyTimer then
				readyTimer:Cancel()
				readyTimer = nil
			end
			ready = true
			SetHint("Nothing to load yet - list a key (or join a group) first.", 1, 0.7, 0.3)
			return
		end
		AskAgain("The PugLogs app is still loading.")
		return
	end
	SetWarning(nil)
	PugLogsDB.liveData = data -- also kept through /reload
	ns.RememberResults(data)
	if ns.OnPanelChanged then
		ns.OnPanelChanged()
	end
	if ns.OnLiveResultsPasted then
		ns.OnLiveResultsPasted()
	end
	local pending = data.pending or 0
	if pending > 0 and fromThisBox and data.copyUntil and time() < data.copyUntil then
		-- Players who just applied are still being looked up: the app copies again when they're
		-- done, so keep the box open for one more Cmd+V instead of making them reopen it.
		ready = false
		if readyTimer then
			readyTimer:Cancel()
		end
		SetHint(("Loaded %d - %d still being looked up..."):format(data.count, pending), 0.7, 0.7, 0.7)
		readyTimer = C_Timer.NewTimer(MORE_TIME, function()
			readyTimer = nil
			ready = true
			readyAt = GetTime()
			SetHint(("Ready - press %s for the other %d"):format(PASTE_KEY, pending), 0.3, 1, 0.4)
			pasteFrame.editBox:SetFocus()
		end)
		return
	end
	loadedRequest = data.request
	local searched = ns.searchTarget
	pasteFrame:Hide()
	if searched then
		ns.Print(("Loaded %s for %s."):format((ns.SplitNameRealm(searched.fullName)), searched.dungeon.name))
		return
	end
	ns.Print(("Loaded %d player(s) for %s%s. Hover over applicants to see their run."):format(
		data.count, data.dungeon ~= "" and data.dungeon or "?", data.keyLevel > 0 and (" +" .. data.keyLevel) or ""))
	if (data.pending or 0) > 0 then
		ns.Print(("%d more still loading - paste again in a moment."):format(data.pending))
	end
end

local function CreatePasteFrame()
	local frame = CreateFrame("Frame", "PugLogsPasteFrame", UIParent, "BackdropTemplate")
	frame:SetSize(340, 96)
	frame:SetPoint("CENTER", 0, 200)
	frame:SetFrameStrata("DIALOG")
	frame:SetToplevel(true)
	frame:EnableMouse(true)
	frame:SetScript("OnMouseDown", function(self) self.editBox:SetFocus() end) -- Cmd+V needs the box focused
	frame:SetBackdrop({
		bgFile = "Interface\\DialogFrame\\UI-DialogBox-Background-Dark",
		edgeFile = "Interface\\DialogFrame\\UI-DialogBox-Border",
		tile = true, tileSize = 32, edgeSize = 32,
		insets = { left = 11, right = 12, top = 12, bottom = 11 },
	})
	tinsert(UISpecialFrames, "PugLogsPasteFrame")
	-- A "Ready" timer left running would give the hidden edit box the keyboard.
	frame:SetScript("OnHide", function()
		if readyTimer then
			readyTimer:Cancel()
			readyTimer = nil
		end
		if ns.searchTarget then
			ns.searchTarget = nil
			ns.EndSearchRequest()
		end
	end)

	local title = frame:CreateFontString(nil, "ARTWORK", "GameFontNormal")
	title:SetPoint("TOP", 0, -18)
	title:SetText("PugLogs: paste results")

	local close = CreateFrame("Button", nil, frame, "UIPanelCloseButton")
	close:SetPoint("TOPRIGHT", -6, -6)

	local editBox = CreateFrame("EditBox", nil, frame, "InputBoxTemplate")
	editBox:SetSize(280, 24)
	editBox:SetPoint("TOP", 0, -40)
	editBox:SetAutoFocus(true)
	editBox:SetMaxLetters(0)
	editBox:SetMaxBytes(0)
	editBox:SetScript("OnEscapePressed", function() frame:Hide() end)
	editBox:SetScript("OnTextChanged", function(self, userInput)
		if userInput then
			OnPasted(self)
		end
	end)
	frame.editBox = editBox

	local hint = frame:CreateFontString(nil, "ARTWORK", "GameFontHighlightSmall")
	hint:SetPoint("TOP", editBox, "BOTTOM", 0, -6)
	frame.hint = hint

	-- A warning that stays visible while the request steps go on in the line above.
	local warning = frame:CreateFontString(nil, "ARTWORK", "GameFontHighlightSmall")
	warning:SetPoint("TOP", hint, "BOTTOM", 0, -4)
	warning:SetWidth(310)
	warning:SetTextColor(1, 0.4, 0.3)
	frame.warning = warning
	return frame
end

-- search: { fullName, dungeon, role } = ask about this one player (the panel's Search tab) instead of
-- your applicants. (As a button's click handler it gets the button.)
function ns.OpenPasteBox(search)
	search = type(search) == "table" and type(search.fullName) == "string" and search.dungeon and search or nil
	if not ns.LiveEnabled() then
		ns.Print("Live lookups with the PugLogs app are off - turn them on in /pl opt.")
		return
	end
	-- The companion only touches the clipboard when you ask, and puts your own text back afterwards.
	pasteFrame = pasteFrame or CreatePasteFrame()
	pasteFrame.editBox:SetText("")
	ready = false
	retries = 0
	if search or ns.searchTarget then
		ns.lastPasteRequest = nil -- another question than last time: that answer doesn't count
	end
	ns.searchTarget = search
	-- Reopened while its last request is still on its way: that answer still counts.
	local last = ns.lastPasteRequest and ns.pasteRequests[ns.lastPasteRequest]
	openedAt = (last and GetTime() - last < 10 and ns.lastPasteRequest ~= loadedRequest) and last or GetTime()
	readyAt = nil
	SetWarning(nil)
	SetHint("Getting the latest results...", 0.7, 0.7, 0.7)
	StartFallback()
	pasteFrame:Show()
	pasteFrame.editBox:SetFocus()
	ns.RequestCopy()
end

-- Progress of the paste box's request, from Transport.lua, so you can see where it is.
function ns.OnPasteRequestStatus(stage, codes)
	if not (pasteFrame and pasteFrame:IsShown()) then
		return
	end
	if stage == "sending" then
		-- A newer request is going out (e.g. the box was reopened): "Ready" follows this one.
		ready = false
		StartFallback()
	elseif ready then
		return
	end
	if stage == "queued" then
		SetHint("Waiting for the current update to finish...", 0.7, 0.7, 0.7)
	elseif stage == "sending" then
		requestCodes = codes or 1
		SetHint(("Sending the request%s..."):format(codes and codes > 1 and (" (" .. codes .. " codes)") or ""), 0.7, 0.7, 0.7)
	end
end

-- Called by Transport.lua when the paste box's request was saved as a screenshot (delivered)
-- or couldn't be sent. The companion reads it and copies within about a second.
function ns.OnPasteRequestDone(delivered)
	if not (pasteFrame and pasteFrame:IsShown()) or ready then
		return
	end
	if readyTimer then
		readyTimer:Cancel()
		readyTimer = nil
	end
	if not delivered then
		ready = true
		SetHint(("Couldn't send the request (no screenshot, or in combat or a key). Try again with %s."):format(PASTE_KEY), 1, 0.4, 0.3)
		return
	end
	SetHint("Waiting for the PugLogs window...", 0.7, 0.7, 0.7)
	-- The companion reads each code in turn before copying.
	readyTimer = C_Timer.NewTimer(COPY_TIME + 0.6 * (requestCodes - 1), function()
		readyTimer = nil
		ready = true
		readyAt = GetTime()
		SetHint(("Ready - press %s"):format(PASTE_KEY), 0.3, 1, 0.4)
		pasteFrame.editBox:SetFocus() -- clicking the Group Finder meanwhile takes it away
	end)
end

-- Key binding (Options > Keybindings > AddOns > PugLogs)
BINDING_HEADER_PUGLOGS = "PugLogs"
BINDING_NAME_PUGLOGS_PASTE = "Paste results from the PugLogs window"
function PugLogs_OpenPasteBox()
	ns.OpenPasteBox()
end

-- Button on the applicant list
local function AddViewerButton()
	local viewer = LFGListFrame and LFGListFrame.ApplicationViewer
	if not viewer or viewer.PugLogsButton then
		return
	end
	local button = CreateFrame("Button", nil, viewer, "UIPanelButtonTemplate")
	button:SetSize(90, 20)
	button:SetText("Paste logs")
	-- Just above your group's role icons, in the top-right of the listing info.
	if viewer.DataDisplay then
		button:SetPoint("BOTTOMRIGHT", viewer.DataDisplay, "TOPRIGHT", 0, 2)
	else
		button:SetPoint("TOPRIGHT", viewer, "TOPRIGHT", -40, -30)
	end
	button:SetScript("OnClick", ns.OpenPasteBox)
	-- Tooltips open above: Raider.IO keeps its profile window right of the Group Finder.
	button:SetScript("OnEnter", function(self)
		GameTooltip:SetOwner(self, "ANCHOR_TOP")
		GameTooltip:SetText("PugLogs")
		GameTooltip:AddLine("Loads the latest PugLogs results into applicant tooltips. Click, then press Cmd+V.", 1, 1, 1, true)
		GameTooltip:Show()
	end)
	button:SetScript("OnLeave", GameTooltip_Hide)
	viewer.PugLogsButton = button
	button:SetShown(ns.LiveEnabled())
	ns.OnLiveChanged(function(on) button:SetShown(on) end)

	-- On/off switch for live lookups, always visible (the Paste logs button hides when off).
	local toggle = CreateFrame("CheckButton", nil, viewer, "UICheckButtonTemplate")
	toggle:SetSize(20, 20)
	toggle:SetPoint("RIGHT", button, "LEFT", -46, 0)
	local label = toggle:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
	label:SetPoint("LEFT", toggle, "RIGHT", 0, 1)
	label:SetText("PugLogs")
	toggle:SetChecked(ns.LiveEnabled())
	toggle:SetScript("OnClick", function(self) ns.SetLive(self:GetChecked()) end)
	toggle:SetScript("OnEnter", function(self)
		GameTooltip:SetOwner(self, "ANCHOR_TOP")
		GameTooltip:SetText("PugLogs live lookups")
		GameTooltip:AddLine("On: your applicants are looked up in the PugLogs app. Off: no screenshots are taken.", 1, 1, 1, true)
		if PugLogsDB.liveLeaderOnly ~= false then
			GameTooltip:AddLine("Only while you can invite (leader or assistant) - change it in /pl opt.", 0.7, 0.7, 0.7, true)
		end
		GameTooltip:Show()
	end)
	toggle:SetScript("OnLeave", GameTooltip_Hide)
	ns.OnLiveChanged(function(on) toggle:SetChecked(on) end)
	viewer.PugLogsToggle = toggle
end

-- Tooltip --------------------------------------------------------------------------

local function FormatNumber(n)
	if not n then return "-" end
	if n >= 1e9 then return ("%.2fB"):format(n / 1e9) end
	if n >= 1e6 then return ("%.2fM"):format(n / 1e6) end
	if n >= 1e3 then return ("%.0fK"):format(n / 1e3) end
	return tostring(math.floor(n))
end
ns.ShortNumber = FormatNumber

local function PercentColor(p)
	if not p then return "ffffff" end
	if p >= 100 then return "e5cc80" end
	if p >= 99 then return "e268a8" end
	if p >= 95 then return "ff8000" end
	if p >= 75 then return "a335ee" end
	if p >= 50 then return "0070ff" end
	if p >= 25 then return "1eff00" end
	return "9d9d9d"
end

local function Clean(value)
	if value == nil or ns.IsSecret(value) then
		return nil
	end
	return value
end

-- The spec they applied as, in the game's language.
local function AppliedSpecName(applicantID, memberIdx)
	local specID = Clean(select(16, C_LFGList.GetApplicantMemberInfo(applicantID, memberIdx)))
	if specID and specID > 0 then
		return select(2, GetSpecializationInfoByID(specID))
	end
end

-- Which spec the run was played as, standing out when it isn't how they applied.
local function RunLeftText(key, seconds, timed)
	local timeText = seconds and ("%d:%02d"):format(math.floor(seconds / 60), seconds % 60) or "-"
	return ("+%d  %s %s"):format(key, timeText, timed and "|cff4ec36atimed|r" or "|cffe0624fover|r")
end

-- Live highest key in your listed dungeon straight from Blizzard's Group Finder API (no
-- external app or WCL points needed; Blizzard only provides key level, time and timed/over).
function ns.LiveApplicantDungeonRun(applicantID, memberIdx)
	if not (applicantID and memberIdx and C_LFGList and C_LFGList.GetApplicantDungeonScoreForListing) then
		return nil
	end
	local active = C_LFGList.GetActiveEntryInfo()
	local activityID = active and active.activityIDs and Clean(active.activityIDs[1])
	if not activityID then
		return nil
	end
	local ok, info = pcall(C_LFGList.GetApplicantDungeonScoreForListing, applicantID, memberIdx, activityID)
	if not (ok and type(info) == "table") then
		return nil
	end
	local level = Clean(info.bestRunLevel)
	if not level or level <= 0 then
		return nil
	end
	local timed = Clean(info.finishedSuccess) == true
	local ms = Clean(info.bestRunDurationMs)
	local seconds = (type(ms) == "number" and ms > 0) and math.floor(ms / 1000) or nil
	return { key = level, timed = timed, seconds = seconds }
end

function ns.IsHigherLiveRun(liveRun, entry)
	if not (liveRun and liveRun.key and entry and not entry.none and not entry.raid and not entry.noLog) then
		return false
	end
	local eKey = entry.key or 0
	if liveRun.timed then
		return (not entry.timed) or liveRun.key > eKey
	end
	return (not entry.timed) and liveRun.key > eKey
end

-- The run's key and time with its numbers. A run without a log says so, and the numbers go on a
-- "best log" line under it.
local function AddRunLines(tooltip, entry, liveRun)
	local over = entry.over -- their highest run, over time: a red line above the run shown
	if over and over.key then
		tooltip:AddDoubleLine(RunLeftText(over.key, over.seconds, false), over.amount
			and ("|cff%s%s %s (%d)|r"):format(PercentColor(over.percent), FormatNumber(over.amount), ns.MetricName(entry),
				math.floor(over.percent or 0)) or "|cff888888no log|r", 1, 1, 1, 1, 1, 1)
	end
	local left = RunLeftText(entry.key, entry.seconds, entry.timed)
	if ns.IsHigherLiveRun(liveRun, entry) then
		tooltip:AddDoubleLine(RunLeftText(liveRun.key, liveRun.seconds, liveRun.timed), "|cff888888live from WoW|r", 1, 1, 1, 1, 1, 1)
		left = "best log: " .. left
	elseif entry.noLog then
		tooltip:AddDoubleLine(left, "|cff888888no log|r", 1, 1, 1, 1, 1, 1)
		if not entry.logKey then
			return
		end
		left = "best log: " .. RunLeftText(entry.logKey, entry.logSeconds, entry.logTimed)
	end
	tooltip:AddDoubleLine(left, ("|cff%s%s %s (%d)|r"):format(PercentColor(entry.percent), FormatNumber(entry.dps),
		ns.MetricName(entry), math.floor(entry.percent or 0)), 1, 1, 1, 1, 1, 1)
	for _, also in ipairs({ entry.also or false, entry.also2 or false }) do
		-- Warcraft Logs' Boss DPS counts the time of the trash too; the real one replaces it.
		if also and also.amount and not (also.boss and entry.bossFight) then
			tooltip:AddDoubleLine(also.boss and "|cff999999over the whole run|r" or " ", ("|cff%s%s %s (%d)|r"):format(PercentColor(also.percent),
				FormatNumber(also.amount), ns.MetricName(also), math.floor(also.percent or 0)), 1, 1, 1, 1, 1, 1)
		end
	end
	if entry.bossFight and entry.bossFight.amount then
		tooltip:AddDoubleLine("|cff999999in the boss fights|r", ("|cff%s%s Boss DPS%s|r"):format(PercentColor(entry.bossFight.percent),
			FormatNumber(entry.bossFight.amount), entry.bossFight.percent and (" (%d)"):format(entry.bossFight.percent) or ""), 1, 1, 1, 1, 1, 1)
	end
	if entry.prio and entry.prio.amount then
		local share = ns.PriorityShare(entry)
		tooltip:AddDoubleLine(share and ("|cff999999%d%% of their damage|r"):format(share) or " ",
			("|cff%s%s Priority DPS%s|r"):format(PercentColor(entry.prio.percent), FormatNumber(entry.prio.amount),
				entry.prio.percent and (" (%d)"):format(entry.prio.percent) or ""), 1, 1, 1, 1, 1, 1)
	end
	if ns.AddMobLines then
		ns.AddMobLines(tooltip, entry)
	end
end

-- Damage to single mobs ----------------------------------------------------------------
-- The app gets the damage to the mobs ticked there. Which of them the tooltips show one by one is
-- chosen here, in the Mobs menu: PugLogsDB.mobs = { [NPC ID] = true }.

local function ByName(ids, names)
	table.sort(ids, function(a, b) return names[a]:lower() < names[b]:lower() end)
	return ids
end

-- The mobs of a dungeon that can be chosen, by name: those the app synced, or all of them for
-- people who only look players up live. The second result says whether they were synced.
function ns.DungeonMobs(encID)
	local names, ids = ns.Mobs and ns.Mobs[encID] or {}, {}
	local synced = ns.SyncedLogs and ns.SyncedLogs.mobs and (";" .. ns.SyncedLogs.mobs .. ";"):match(";" .. encID .. ":([^;]*);")
	if synced then
		for id in synced:gmatch("%d+") do
			if names[tonumber(id)] then
				ids[#ids + 1] = tonumber(id)
			end
		end
	else
		for id in pairs(names) do
			ids[#ids + 1] = id
		end
	end
	return ByName(ids, names), synced and true or false
end

function ns.IsMobShown(id)
	return (PugLogsDB.mobs and PugLogsDB.mobs[id]) or false
end

function ns.ToggleMob(id)
	PugLogsDB.mobs = PugLogsDB.mobs or {}
	PugLogsDB.mobs[id] = not PugLogsDB.mobs[id] or nil
end

function ns.AddMobLines(tooltip, entry)
	if not (entry.mobs or entry.fetched) or not (PugLogsDB.mobs and next(PugLogsDB.mobs)) then
		return
	end
	local names, ids = {}, {}
	for encID, mobs in pairs(ns.Mobs or {}) do
		for id, name in pairs(mobs) do
			if PugLogsDB.mobs[id] and (entry.mobs and entry.mobs[id] or entry.encID == encID) then
				names[id] = name
			end
		end
	end
	if entry.encID then -- synced: a mob the app didn't get says nothing about the player
		local synced = {}
		for _, id in ipairs((ns.DungeonMobs(entry.encID))) do
			synced[id] = true
		end
		for id in pairs(names) do
			names[id] = synced[id] and names[id] or nil
		end
	end
	for id in pairs(names) do
		ids[#ids + 1] = id
	end
	for _, id in ipairs(ByName(ids, names)) do
		local mob = entry.mobs and entry.mobs[id]
		tooltip:AddDoubleLine("|cffffd100" .. names[id] .. "|r", mob and mob.amount > 0
			and ("|cff%s%s%s|r"):format(PercentColor(mob.percent), mob.amount >= 1e6 and ("%.1fM"):format(mob.amount / 1e6) or FormatNumber(mob.amount), mob.percent and (" (%d)"):format(mob.percent) or "")
			or "|cff888888no damage|r", 1, 1, 1, 1, 1, 1)
	end
end

-- The menu: the dungeon you're doing first, the others in submenus. It stays open while you tick.
function ns.OpenMobMenu(owner)
	if not ns.Mobs then
		ns.Print("The Mobs menu needs a full restart of WoW after updating PugLogs.")
		return
	end
	local current = ns.GetGroupDungeon()
	MenuUtil.CreateContextMenu(owner or UIParent, function(_, root)
		local function Add(menu, encID)
			for _, id in ipairs((ns.DungeonMobs(encID))) do
				menu:CreateCheckbox(ns.Mobs[encID][id], ns.IsMobShown, ns.ToggleMob, id)
			end
		end
		if current and ns.Mobs[current.wclEncounterID] then
			root:CreateTitle("Show damage to - " .. current.name)
			Add(root, current.wclEncounterID)
			root:CreateDivider()
			root:CreateTitle("Other dungeons")
		else
			current = nil
			root:CreateTitle("Show damage to")
		end
		for _, dungeon in ipairs(ns.Season.dungeons) do
			if dungeon ~= current and ns.Mobs[dungeon.wclEncounterID] then
				Add(root:CreateButton(dungeon.name), dungeon.wclEncounterID)
			end
		end
	end)
end

-- How much of a run's damage went to priority targets, in percent (nil without its overall damage).
function ns.PriorityShare(entry)
	local total
	for _, t in ipairs({ { hps = entry.hps, boss = entry.boss, amount = entry.dps }, entry.also or {}, entry.also2 or {} }) do
		if t.amount and not t.hps and not t.boss then
			total = total or t.amount
		end
	end
	if not (total and total > 0 and entry.prio and entry.prio.amount) then
		return nil
	end
	return math.min(100, math.floor(100 * entry.prio.amount / total + 0.5))
end

local function AddSpecLine(entry, applicantID, memberIdx)
	if not entry.runSpec or entry.runSpec == "" then
		return
	end
	local applied = AppliedSpecName(applicantID, memberIdx)
	if entry.specMismatch == 2 then
		GameTooltip:AddLine(("Run was as %s - a different role than they applied as%s!"):format(
			entry.runSpec, applied and (" (" .. applied .. ")") or ""), 1, 0.42, 0.36, true)
	elseif entry.specMismatch == 1 then
		GameTooltip:AddLine(("Run was as %s%s"):format(entry.runSpec,
			applied and (" - they applied as " .. applied) or " (another spec)"), 1, 0.7, 0.28, true)
	else
		GameTooltip:AddLine("as " .. entry.runSpec, 0.6, 0.6, 0.6)
	end
end

-- Saved results ---------------------------------------------------------------------

local DAY = 24 * 60 * 60

local function KeepSeconds()
	return (PugLogsDB.liveKeepDays or 1) * DAY
end

-- Adds a paste to the saved results of its dungeon and drops results older than the
-- app's "Keep lookups for" setting.
function ns.RememberResults(data)
	PugLogsDB.liveKeepDays = data.keepDays or PugLogsDB.liveKeepDays or 1
	local saved = PugLogsDB.liveSaved or {}
	PugLogsDB.liveSaved = saved
	local bucket = saved[data.encounterID] or {}
	saved[data.encounterID] = bucket
	for who, entry in pairs(data.players) do
		entry.lookedUpAt = entry.lookedUpAt or data.at -- older apps don't send the date
		entry.raid = data.encounterID < 0 or nil -- raid results (see RaidText)
		local old = bucket[who]
		-- "Not looked up yet" never replaces a run we already have.
		if not ((entry.waiting or entry.failed or entry.off) and old and not (old.waiting or old.failed or old.off)) then
			bucket[who] = entry
		end
	end
	local oldest = time() - KeepSeconds()
	for _, players in pairs(saved) do
		for who, entry in pairs(players) do
			if (entry.lookedUpAt or 0) < oldest then
				players[who] = nil
			end
		end
	end
end

-- Synced leaderboard data (Data/SyncedLogs.lua) ------------------------------------
-- One long text per dungeon, a line per player and role ("name-realm|D|21|1|..."). A player's
-- lines are found by searching the text: the full data is about 84,000 lines, and turning all of
-- it into tables takes WoW a lot of memory and a visible stutter.
local syncedCache = {} -- encounter ID -> "name-realm" -> { roleCode = entry }, or false: not in there
local syncedSource
local syncedHistory -- encounter ID -> list of { spec = "MAGE:Frost", specName =, min =, max =, at = }
local ROLE_TO_CODE = { TANK = "T", HEALER = "H", DAMAGER = "D" }
local CODE_TO_ROLE = { T = "TANK", H = "HEALER", D = "DAMAGER" }

local function ParseMetricExtra(token)
	if not token or token == "" then
		return nil
	end
	local metric, amt, pct = token:match("^([^:]+):([^:]+):([^:]*)$")
	if not metric then
		return nil
	end
	return {
		hps = metric == "hps",
		boss = metric == "bossdps",
		amount = Num(amt),
		percent = Num(pct),
	}
end

local function CheckSyncedSource()
	if ns.SyncedLogs ~= syncedSource then
		syncedSource = ns.SyncedLogs
		syncedCache, syncedHistory = {}, nil
	end
end

-- What was synced: every key range of every spec, with its time. {} for data synced before
-- PugLogs kept a history.
local function SyncedHistory(encID)
	CheckSyncedSource()
	if not syncedHistory then
		syncedHistory = {}
		for line in ((ns.SyncedLogs and ns.SyncedLogs.history) or ""):gmatch("[^\r\n]+") do
			local enc, spec, low, high, at = strsplit("|", line)
			enc, low, high, at = Num(enc), Num(low), Num(high), Num(at)
			if enc and low and high and at then
				syncedHistory[enc] = syncedHistory[enc] or {}
				table.insert(syncedHistory[enc], { spec = spec, specName = spec:match(":(.+)$"), min = low, max = high, at = at })
			end
		end
	end
	return syncedHistory[encID] or {}
end

-- When the list a run came from was synced. Two classes can share a spec name ("Frost"): the older one.
local function SyncedAt(encID, specName, key)
	local at
	for _, h in ipairs(SyncedHistory(encID)) do
		if h.specName == specName and key >= h.min and key <= h.max then
			at = at and math.min(at, h.at) or h.at
		end
	end
	return at or ns.SyncedLogs.syncedAt
end

local function ParseSyncedLine(encID, line)
	local f = { strsplit("|", line) }
	local who, roleCode = f[1], f[2]
	if not (who and who ~= "" and roleCode) then
		return nil
	end
	local runTime = Num(f[9])
	local timed = f[4] == "1"
	local dateText = runTime and runTime > 0 and date("%d %b %Y", runTime):gsub("^0", "") or nil
	local metric = f[10] or "dps"
	local key = Num(f[3]) or 0
	return who, roleCode, {
		key = key,
		timed = timed,
		seconds = Num(f[5]),
		dps = Num(f[6]),
		percent = Num(f[7]),
		runSpec = f[8],
		hps = metric == "hps",
		boss = metric == "bossdps",
		reason = (timed and "highest timed" or "highest run") .. (dateText and (" - " .. dateText) or ""),
		lookedUpAt = SyncedAt(encID, f[8], key),
		also = ParseMetricExtra(f[11]),
		also2 = ParseMetricExtra(f[12]),
		prio = ParseMetricExtra(f[13]), -- damage to priority targets
		bossFight = ParseMetricExtra(f[14]), -- DPS in the boss fights
		mobs = f[15] and ParseMobs(f[15]:gsub("^mobs:", ""), ",") or nil, -- total damage to each chosen mob
		fetched = f[13] and true or nil, -- the app has this run's damage per mob
		encID = encID,
		synced = true,
	}
end

-- Calls fn(line) for every line of a dungeon that starts with this text, until fn returns true.
local function EachLineStarting(encID, start, fn)
	local raw = ns.SyncedLogs.dungeons[encID]
	if not raw then
		return
	end
	local from = raw:sub(1, #start) == start and 1 or nil
	if not from then
		local newline = raw:find("\n" .. start, 1, true)
		from = newline and newline + 1
	end
	while from do
		local stop = raw:find("\n", from, true)
		if fn(raw:sub(from, (stop or #raw + 1) - 1)) or not stop then
			return
		end
		local newline = raw:find("\n" .. start, stop, true)
		from = newline and newline + 1
	end
end

-- A player's synced runs in a dungeon by role code ("T", "H", "D"), or nil. who = "name-realmslug".
local function SyncedRoles(encID, who)
	CheckSyncedSource()
	if not (ns.HasSyncedLogs() and ns.SyncedLogs.dungeons[encID]) then
		return nil
	end
	local cache = syncedCache[encID] or {}
	syncedCache[encID] = cache
	if cache[who] == nil then
		local roles = false
		EachLineStarting(encID, who .. "|", function(line)
			local _, roleCode, entry = ParseSyncedLine(encID, line)
			if entry then
				roles = roles or {}
				roles[roleCode] = entry
			end
		end)
		cache[who] = roles
	end
	return cache[who] or nil
end

local function LowerASCII(s)
	return (s:gsub("[A-Z]", string.lower))
end

local function SyncedEntry(fullName, dungeon, appliedRole, appliedSpec)
	if not (dungeon and fullName and ns.HasSyncedLogs()) then
		return nil
	end
	local name, realm = ns.SplitNameRealm(fullName)
	local roles = SyncedRoles(dungeon.wclEncounterID, LowerASCII(name .. "-" .. ns.GetRealmSlug(realm)))
	if not roles then
		return nil
	end
	local wantCode = appliedRole and ROLE_TO_CODE[appliedRole] or nil
	local picked = wantCode and roles[wantCode] or nil
	local mismatch = 0
	if not picked then
		-- Pick highest timed key (else highest key) among any role they have logged.
		for _, cand in pairs(roles) do
			if not picked or (cand.timed and not picked.timed)
				or (cand.timed == picked.timed and (cand.key or 0) > (picked.key or 0))
				or (cand.timed == picked.timed and cand.key == picked.key and (cand.percent or 0) > (picked.percent or 0)) then
				picked = cand
			end
		end
		if picked and wantCode then
			mismatch = 2
		end
	elseif appliedSpec and appliedSpec ~= "" and picked.runSpec and picked.runSpec ~= "" and picked.runSpec ~= appliedSpec then
		mismatch = 1
	end
	if not picked then
		return nil
	end
	-- Return a shallow copy when mismatch is non-zero so we don't mutate the cached entry.
	if mismatch == 0 then
		return picked
	end
	local copy = {}
	for k, v in pairs(picked) do
		copy[k] = v
	end
	copy.specMismatch = mismatch
	return copy
end

-- The saved or synced run for a player ("Name-Realm") in the dungeon you're listing now (or the
-- given one). Also used by the applicant panel (Panel.lua) and the filters.
function ns.LiveEntry(fullName, dungeon, appliedRole, appliedSpec)
	if not ns.LogsAvailable() then
		return nil
	end
	dungeon = dungeon or ns.GetListingTarget()
	if not (dungeon and fullName) then
		return nil
	end
	local liveEntry
	if ns.LiveEnabled() then
		if not PugLogsDB.liveSaved and PugLogsDB.liveData then
			ns.RememberResults(PugLogsDB.liveData) -- results pasted before saving existed
		end
		local bucket = PugLogsDB.liveSaved and PugLogsDB.liveSaved[dungeon.wclEncounterID]
		if bucket then
			local name, realm = ns.SplitNameRealm(fullName)
			local entry = bucket[(name .. "-" .. ns.GetRealmSlug(realm)):lower()]
			if entry and (entry.lookedUpAt or 0) >= time() - KeepSeconds() then
				if entry.waiting and entry.retryAt then
					if time() <= entry.retryAt + 120 then
						liveEntry = entry
					end
				elseif (entry.waiting or entry.failed) then
					if (entry.lookedUpAt or 0) >= time() - 600 then
						liveEntry = entry
					end
				else
					liveEntry = entry
				end
			end
		end
	end
	local synced = SyncedEntry(fullName, dungeon, appliedRole, appliedSpec)
	if liveEntry and synced then
		-- Prefer live lookup if it is fresher and actually has a run; otherwise synced wins.
		if not liveEntry.waiting and not liveEntry.failed and (liveEntry.lookedUpAt or 0) >= (synced.lookedUpAt or 0) then
			return liveEntry
		end
		return synced
	end
	return liveEntry or synced
end

-- Why a player has no run yet, when the app couldn't look them up (nil otherwise).
function ns.UnavailableText(entry)
	if entry.off then
		return "Not looked up - their role is turned off in the PugLogs app's Settings."
	elseif entry.waiting then
		local at = entry.retryAt and date("%H:%M", entry.retryAt)
		return at and ("Warcraft Logs' hourly limit is used up - the PugLogs app looks them up at %s. Paste logs again then."):format(at)
			or "Warcraft Logs' hourly limit is used up - the PugLogs app looks them up after the reset. Paste logs again then."
	elseif entry.failed then
		return "The PugLogs app couldn't look them up - it tries again in a minute. Paste logs again then."
	end
end

-- No logs because Warcraft Logs' page for this name holds another character's runs.
function ns.OtherCharacterText(entry)
	return ("No logs for this character. On Warcraft Logs this name belongs to another character%s.")
		:format(entry.other ~= "" and (" (" .. entry.other .. ")") or "")
end

-- "DPS", "HPS" or "Boss DPS": which number an entry (or one of its extra numbers) holds.
function ns.MetricName(t)
	return t.hps and "HPS" or (t.boss and "Boss DPS" or "DPS")
end

-- The damage per second of a player's run, whichever of the numbers it is (nil if only HPS);
-- damage to bosses only when there's no overall damage.
function ns.EntryDamage(entry)
	if entry and entry.raid then
		-- A one-boss raid has the damage of the best kill; a whole raid only has percentiles.
		return not entry.hps and entry.raidAmount or nil
	end
	if not entry then
		return nil
	end
	local boss
	for _, t in ipairs({ { hps = entry.hps, boss = entry.boss, amount = entry.dps }, entry.also or {}, entry.also2 or {} }) do
		if t.amount and not t.hps then
			if not t.boss then
				return t.amount
			end
			boss = boss or t.amount
		end
	end
	return boss
end

-- "Look up again" (right-click menu): forget the saved result and ask the app for a fresh one.
function ns.LookUpAgain(fullName, dungeon)
	dungeon = dungeon or ns.GetListingTarget() or ns.GetGroupDungeon()
	if not (dungeon and ns.LiveEnabled()) then
		ns.Print("Nothing to look up again: no listing or group dungeon (or live lookups are off).")
		return
	end
	if ns.SendRefresh(fullName, dungeon) then
		local bucket = PugLogsDB.liveSaved and PugLogsDB.liveSaved[dungeon.wclEncounterID]
		if bucket then
			local name, realm = ns.SplitNameRealm(fullName)
			bucket[(name .. "-" .. ns.GetRealmSlug(realm)):lower()] = nil
		end
		if ns.OnPanelChanged then
			ns.OnPanelChanged()
		end
		ns.Print(("Looking %s up again - Paste logs in a few seconds."):format(ns.SplitNameRealm(fullName)))
	end
end

local function LookedUpText(at, synced)
	local days = at and math.floor((time() - at) / DAY)
	if not days then
		return nil
	end
	local verb = synced and "Synced " or "Looked up "
	return verb .. (days <= 0 and "today" or days == 1 and "yesterday" or (days .. " days ago"))
end

local function RangeText(low, high)
	if not low then
		return nil
	end
	if high and high < 28 then
		return low == high and ("+" .. low) or ("+" .. low .. "-+" .. high)
	end
	return "+" .. low .. "+"
end

-- The key levels synced for a dungeon, over all specs ("+21-+22"). nil when that says nothing.
local function SyncedRangeText(dungeon)
	local sl = ns.SyncedLogs
	if not (sl and sl.minKey) then
		return nil
	end
	local low, high
	for _, h in ipairs(dungeon and SyncedHistory(dungeon.wclEncounterID) or {}) do
		low, high = math.min(low or h.min, h.min), math.max(high or h.max, h.max)
	end
	low, high = low or sl.minKey, high or sl.maxKey
	return (low > 2 or (high and high < 28)) and RangeText(low, high) or nil
end
ns.SyncedRangeText = SyncedRangeText

-- For the panel: one row per season dungeon with what was synced, e.g. { dungeon =, ranges = {
-- { text = "+21-+22", specs = 37, oldest =, newest = } } }, the range with the most specs first.
function ns.SyncedOverview()
	local out = {}
	for _, dungeon in ipairs(ns.Season.dungeons) do
		local encID, byRange, ranges = dungeon.wclEncounterID, {}, {}
		-- A spec's neighbouring ranges count as one ("+18-+20" and "+21-+22").
		local joined = {}
		for _, h in ipairs(SyncedHistory(encID)) do
			local last = joined[#joined]
			if last and last.spec == h.spec and last.max == h.min - 1 then
				last.max, last.oldest, last.newest = h.max, math.min(last.oldest, h.at), math.max(last.newest, h.at)
			else
				joined[#joined + 1] = { spec = h.spec, min = h.min, max = h.max, oldest = h.at, newest = h.at }
			end
		end
		for _, j in ipairs(joined) do
			local text = RangeText(j.min, j.max)
			local range = byRange[text]
			if not range then
				range = { text = text, specs = 0, names = {}, oldest = j.oldest, newest = j.newest }
				byRange[text] = range
				ranges[#ranges + 1] = range
			end
			range.specs = range.specs + 1
			range.names[#range.names + 1] = j.spec:match(":(.+)$")
			range.oldest, range.newest = math.min(range.oldest, j.oldest), math.max(range.newest, j.newest)
		end
		table.sort(ranges, function(a, b)
			if a.specs ~= b.specs then
				return a.specs > b.specs
			end
			return a.text > b.text
		end)
		out[#out + 1] = { dungeon = dungeon, ranges = ranges,
			has = ns.HasSyncedLogs() and ns.SyncedLogs.dungeons[encID] ~= nil and ns.SyncedLogs.dungeons[encID] ~= "" }
	end
	return out
end

local function MissingSyncedText(dungeon)
	if dungeon and ns.SyncedLogs and ns.SyncedLogs.dungeons and not ns.SyncedLogs.dungeons[dungeon.wclEncounterID] then
		return "This dungeon isn't in your synced data yet."
	end
	local rng = SyncedRangeText(dungeon)
	if rng then
		return ("No logged %s run in synced data (unlogged, hidden, renamed, or outside %s)."):format(rng, rng)
	end
	return "No logged runs in synced data (unlogged, hidden, or renamed)."
end

-- The best synced or looked-up run in any dungeon but this one: entry, dungeon.
local function BestElsewhere(fullName, except, role, spec)
	local best, where
	for _, dungeon in ipairs(ns.Season.dungeons) do
		if dungeon ~= except then
			local e = ns.LiveEntry(fullName, dungeon, role, spec)
			if e and not e.none and not e.noLog and e.specMismatch ~= 2 and (e.key or 0) > 0 then
				if not best or (e.timed and not best.timed) or (e.timed == best.timed and
						(e.key > best.key or (e.key == best.key and (e.percent or 0) > (best.percent or 0)))) then
					best, where = e, dungeon
				end
			end
		end
	end
	return best, where
end

-- For a player without a run in this dungeon: when that was last synced (a key done after it isn't in
-- there), and their best run in another dungeon.
local function AddNoRunLines(tooltip, fullName, dungeon, role, spec)
	if not ns.HasSyncedLogs() or dungeon.raid then
		tooltip:AddLine(ns.LiveEnabled() and "Not loaded yet - Paste logs (or /pl paste) after the PugLogs app looked them up."
			or MissingSyncedText(dungeon), 0.6, 0.6, 0.6, true)
		return
	end
	local range, at = SyncedRangeText(dungeon), nil
	for _, h in ipairs(SyncedHistory(dungeon.wclEncounterID)) do
		at = math.max(at or 0, h.at)
	end
	at = at or ns.SyncedLogs.syncedAt
	local text = "This dungeon isn't in your synced data yet."
	if ns.SyncedLogs.dungeons[dungeon.wclEncounterID] then
		text = ("No %slog here when you synced%s."):format(range and (range .. " ") or "",
			at and date(" (%d %b, %H:%M)", at):gsub("%(0", "(") or "")
	end
	tooltip:AddLine(text .. (ns.LiveEnabled() and " Paste logs for newer or lower keys." or ""), 0.6, 0.6, 0.6, true)
	local best, where = BestElsewhere(fullName, dungeon, role, spec)
	if best then
		tooltip:AddLine("Best elsewhere: " .. where.name, 0.6, 0.6, 0.6)
		AddRunLines(tooltip, best)
	end
end

local function AddApplicantLines(applicantID, memberIdx)
	local dungeon = ns.GetListingTarget()
	if not dungeon then
		return
	end
	local fullName, _, _, _, _, _, _, _, _, assignedRole = C_LFGList.GetApplicantMemberInfo(applicantID, memberIdx)
	fullName, assignedRole = Clean(fullName), Clean(assignedRole)
	if not fullName then
		return
	end
	if ns.AddSavedPlayerLines then
		ns.AddSavedPlayerLines(GameTooltip, fullName)
	end
	local reason = ns.ApplicantFilterReason(applicantID, memberIdx)
	if reason then
		GameTooltip:AddLine(" ")
		GameTooltip:AddLine("PugLogs: filtered out (" .. reason .. ")", 0.6, 0.6, 0.6)
		GameTooltip:Show()
		return
	end
	-- Only results for the dungeon you're listing now (with live lookups or synced data).
	if not ns.LogsAvailable() then
		return
	end
	local entry = ns.LiveEntry(fullName, dungeon, assignedRole, AppliedSpecName(applicantID, memberIdx))
	local liveRun = not dungeon.raid and ns.LiveApplicantDungeonRun(applicantID, memberIdx) or nil

	GameTooltip:AddLine(" ")
	GameTooltip:AddLine("PugLogs - " .. dungeon.name, 0, 0.8, 1)
	if not entry then
		if liveRun then
			GameTooltip:AddDoubleLine(RunLeftText(liveRun.key, liveRun.seconds, liveRun.timed), "|cff888888no log|r", 1, 1, 1, 1, 1, 1)
		end
		AddNoRunLines(GameTooltip, fullName, dungeon, assignedRole, AppliedSpecName(applicantID, memberIdx))
	elseif ns.UnavailableText(entry) then
		GameTooltip:AddLine(ns.UnavailableText(entry), 1, 0.7, 0.28, true)
	elseif entry.hidden then
		GameTooltip:AddLine("Logs hidden - they hid their rankings on Warcraft Logs.", 1, 0.7, 0.28, true)
	elseif entry.other then
		GameTooltip:AddLine(ns.OtherCharacterText(entry), 0.6, 0.6, 0.6, true)
	elseif entry.none then
		GameTooltip:AddLine(entry.raid and "No kills at this difficulty yet." or "No logs in this dungeon this season.", 0.6, 0.6, 0.6)
	elseif entry.raid then
		-- Raid: bosses killed at this difficulty, and their average percentile (best and median).
		-- A one-boss raid also has the DPS or HPS of the best kill: "412K DPS  95 parse", plus the
		-- median parse when they have more kills than one.
		local function Line(left, best, median, t, amount)
			local text
			if amount then
				text = ("|cffffffff%s %s|r  |cff%s%d|r parse"):format(ns.ShortNumber(amount), ns.MetricName(t),
					PercentColor(best), math.floor(best or 0))
				if median and math.floor(median) ~= math.floor(best or 0) then
					text = text .. (" |cff999999(median %d)|r"):format(math.floor(median))
				end
			else
				text = ("|cff%s%s %d|r (median %d)"):format(PercentColor(best), ns.MetricName(t),
					math.floor(best or 0), math.floor(median or 0))
			end
			GameTooltip:AddDoubleLine(left, text, 1, 1, 1, 1, 1, 1)
		end
		local first = entry.raidAmount and (entry.reason ~= "" and entry.reason or "Best kill")
			or ("%d/%d bosses killed"):format(entry.key or 0, entry.seconds or 0)
		Line(first, entry.percent, entry.dps, entry, entry.raidAmount)
		for _, also in ipairs({ entry.also or false, entry.also2 or false }) do
			if also and also.percent then
				Line(" ", also.percent, also.amount, also, also.raidAmount)
			end
		end
		if entry.runSpec and entry.runSpec ~= "" then
			GameTooltip:AddLine("mostly as " .. entry.runSpec, 0.6, 0.6, 0.6)
		end
	else
		AddRunLines(GameTooltip, entry, liveRun)
		AddSpecLine(entry, applicantID, memberIdx)
		if entry.reason and entry.reason ~= "" then
			GameTooltip:AddLine(entry.reason, 0.6, 0.6, 0.6)
		end
	end
	if entry and not ns.UnavailableText(entry) and LookedUpText(entry.lookedUpAt, entry.synced) then
		GameTooltip:AddLine(LookedUpText(entry.lookedUpAt, entry.synced), 0.5, 0.5, 0.5)
	end
	GameTooltip:Show()
end

-- Players in your group (and yourself): their run in the mouse-over window (from pasted or synced results).
-- Only lines are added; nothing of Blizzard's is changed. Names WoW keeps secret (e.g. in
-- combat) are skipped.
local function AddUnitLines(tooltip)
	if tooltip ~= GameTooltip or not ns.LogsAvailable() then
		return
	end
	local _, unit = tooltip:GetUnit()
	unit = Clean(unit)
	if not unit or not Clean(UnitIsPlayer(unit)) then
		return
	end
	local isSelf = Clean(UnitIsUnit(unit, "player"))
	if not isSelf and not (ns.GroupTooltipsActive() and Clean(UnitInParty(unit))) then
		return
	end
	local name, realm = UnitName(unit)
	name, realm = Clean(name), Clean(realm)
	local dungeon = ns.GetGroupDungeon()
	if not (name and dungeon) then
		return
	end
	local role = Clean(UnitGroupRolesAssigned(unit))
	local specName
	if isSelf and C_SpecializationInfo and C_SpecializationInfo.GetSpecialization and C_SpecializationInfo.GetSpecializationInfo then
		local specIdx = C_SpecializationInfo.GetSpecialization()
		if specIdx then
			local _, sName, _, _, sRole = C_SpecializationInfo.GetSpecializationInfo(specIdx)
			specName = Clean(sName)
			if not role or role == "NONE" then
				role = Clean(sRole)
			end
		end
	end
	if role == "NONE" then
		role = nil
	end
	local entry = ns.LiveEntry((realm and realm ~= "") and (name .. "-" .. realm) or name, dungeon, role, specName)
	tooltip:AddLine(" ")
	tooltip:AddLine("PugLogs - " .. dungeon.name, 0, 0.8, 1)
	if not entry then
		AddNoRunLines(tooltip, (realm and realm ~= "") and (name .. "-" .. realm) or name, dungeon, role, specName)
	elseif ns.UnavailableText(entry) then
		tooltip:AddLine(ns.UnavailableText(entry), 1, 0.7, 0.28, true)
	elseif entry.hidden then
		tooltip:AddLine("Logs hidden - they hid their rankings on Warcraft Logs.", 1, 0.7, 0.28, true)
	elseif entry.other then
		tooltip:AddLine(ns.OtherCharacterText(entry), 0.6, 0.6, 0.6, true)
	elseif entry.none then
		tooltip:AddLine("No logs in this dungeon this season.", 0.6, 0.6, 0.6)
	else
		AddRunLines(tooltip, entry)
		if entry.runSpec and entry.runSpec ~= "" then
			tooltip:AddLine("as " .. entry.runSpec .. (entry.reason and entry.reason ~= "" and (" - " .. entry.reason) or ""), 0.6, 0.6, 0.6)
		end
	end
	if entry and not ns.UnavailableText(entry) and LookedUpText(entry.lookedUpAt, entry.synced) then
		tooltip:AddLine(LookedUpText(entry.lookedUpAt, entry.synced), 0.5, 0.5, 0.5)
	end
end

-- Groups you're looking at in the Group Finder ---------------------------------------
-- WoW always gives the leader's name. It gives the other members' class, spec and role; their
-- names are optional in the API, so members are shown only when WoW fills them in.

local function Readable(t)
	if type(t) ~= "table" or ns.IsSecret(t) then
		return nil
	end
	if canaccesstable and not canaccesstable(t) then
		return nil
	end
	return t
end

-- Whether a class has this spec ("Frost" is a mage and a death knight).
local function SpecIsClass(specName, class)
	local known = false
	for _, dungeon in ipairs(ns.Season.dungeons) do
		for _, h in ipairs(SyncedHistory(dungeon.wclEncounterID)) do
			if h.specName == specName then
				known = true
				if h.spec == class .. ":" .. specName then
					return true
				end
			end
		end
	end
	return not known -- data synced before PugLogs kept a history: any class
end

-- WoW gives the members of a listed group without their realm ("Anna"). The players of that name and
-- class in your list and the synced data: "anna-kazzak" when there is exactly one, else nil and how many.
local namesakes, namesakesSource = {}, nil
local function FindRealm(name, class, spec)
	if namesakesSource ~= ns.SyncedLogs then
		namesakes, namesakesSource = {}, ns.SyncedLogs
	end
	local start = LowerASCII(name) .. "-"
	local mine, count = nil, 0
	for who, p in pairs(ns.AllSavedPlayers and ns.AllSavedPlayers() or {}) do
		if who:sub(1, #start) == start:lower() and p.class and p.class == class then
			mine, count = who, count + 1
		end
	end
	if count == 1 then
		return mine, 1
	end
	local cacheKey = start .. (class or "") .. (spec or "")
	local found = namesakes[cacheKey]
	if not found then
		found = { all = {}, sameSpec = {} }
		local seenAll, seenSpec = {}, {}
		for _, dungeon in ipairs(ns.HasSyncedLogs() and ns.Season.dungeons or {}) do
			EachLineStarting(dungeon.wclEncounterID, start, function(line)
				local f = { strsplit("|", line) }
				local who, runSpec = f[1], f[8]
				if not class or SpecIsClass(runSpec, class) then
					if not seenAll[who] then
						seenAll[who] = true
						table.insert(found.all, who)
					end
					if runSpec == spec and not seenSpec[who] then
						seenSpec[who] = true
						table.insert(found.sameSpec, who)
					end
				end
			end)
		end
		namesakes[cacheKey] = found
	end
	if #found.all == 1 then
		return found.all[1], 1
	elseif #found.sameSpec == 1 then
		return found.sameSpec[1], 1
	end
	return nil, #found.all
end

local function AddSearchResultLines(tooltip, resultID)
	if not ns.LogsAvailable() or resultID == nil or ns.IsSecret(resultID) then
		return
	end
	local info = Readable(C_LFGList.GetSearchResultInfo(resultID))
	local activityIDs = info and Readable(info.activityIDs)
	local dungeon = activityIDs and ns.DungeonFromActivity(activityIDs[1])
	if not dungeon then
		return -- a raid, a delve, an older dungeon...
	end
	local people, leaderName = {}, Clean(info.leaderName)
	for i = 1, Clean(info.numMembers) or 0 do
		local m = Readable(C_LFGList.GetSearchResultPlayerInfo(resultID, i))
		if m then
			local isLeader = Clean(m.isLeader) == true
			-- The leader's own field has the realm; the members' names come without it.
			local name = (isLeader and leaderName) or Clean(m.name) or nil
			if name and name ~= "" then
				table.insert(people, isLeader and 1 or #people + 1,
					{ name = name, leader = isLeader, class = Clean(m.classFilename), role = Clean(m.assignedRole), spec = Clean(m.specName) })
			end
		end
	end
	if leaderName and not (people[1] and people[1].leader) then
		table.insert(people, 1, { name = leaderName, leader = true })
	end
	if #people == 0 then
		return
	end
	tooltip:AddLine(" ")
	tooltip:AddLine("PugLogs - " .. dungeon.name, 0, 0.8, 1)
	for _, p in ipairs(people) do
		local role = (p.role == "TANK" or p.role == "HEALER" or p.role == "DAMAGER") and p.role or nil
		local color = p.class and RAID_CLASS_COLORS[p.class]
		local who, namesakeCount, realmText = p.name, 1, ""
		if not p.leader and not p.name:find("-", 1, true) then
			who, namesakeCount = FindRealm(p.name, p.class, p.spec)
			-- Found by name and class only: show which realm the numbers belong to.
			realmText = who and (" |cff999999(%s)|r"):format((who:match("%-(.+)$"):gsub("%-", " "):gsub("%f[%a]%a", string.upper))) or ""
		end
		tooltip:AddLine((p.name:match("^[^-]+") or p.name) .. (p.leader and " |cff999999(leader)|r" or realmText),
			color and color.r or 1, color and color.g or 1, color and color.b or 1)
		if not who then
			tooltip:AddLine(namesakeCount > 1
				and ("%d players have this name, and WoW doesn't say which realm this one is on."):format(namesakeCount)
				or "No synced run of anyone with this name and class.", 0.6, 0.6, 0.6, true)
		else
			if ns.AddSavedPlayerLines then
				ns.AddSavedPlayerLines(tooltip, who)
			end
			local entry = ns.LiveEntry(who, dungeon, role, p.spec)
			if entry and not entry.none then
				AddRunLines(tooltip, entry)
				local text = entry.runSpec and entry.runSpec ~= "" and ("as " .. entry.runSpec) or ""
				if entry.specMismatch == 2 or entry.specMismatch == 1 then
					tooltip:AddLine(text .. (p.spec and (" - now " .. p.spec) or ""), 1, 0.7, 0.28)
				elseif text ~= "" then
					tooltip:AddLine(text, 0.6, 0.6, 0.6)
				end
			else
				if entry and entry.hidden then
					tooltip:AddLine("Logs hidden on Warcraft Logs.", 0.6, 0.6, 0.6)
				else
					AddNoRunLines(tooltip, who, dungeon, role, p.spec)
				end
			end
		end
	end
	tooltip:Show()
end
ns.AddSearchResultLines = AddSearchResultLines -- used by tests

-- Searching for any player -----------------------------------------------------------

-- Lower and upper case of the two-byte letters in player names (é, ö, я...): WoW's own lower()
-- only knows A-Z, and synced names keep other letters as WoW writes them (a capital only in front).
local function SwapCase(text, upper)
	return (text:gsub("([\195\208\209])([\128-\191])", function(a, b)
		local lead, byte = a:byte(), b:byte()
		if lead == 195 then -- Latin: À-Þ (128-158) and à-þ (160-190)
			if upper and byte >= 160 and byte <= 190 and byte ~= 183 then
				return a .. string.char(byte - 32)
			elseif not upper and byte <= 158 and byte ~= 151 then
				return a .. string.char(byte + 32)
			end
		elseif upper then -- Cyrillic
			if lead == 208 and byte >= 176 then
				return "\208" .. string.char(byte - 32)
			elseif lead == 209 and byte <= 143 then
				return "\208" .. string.char(byte + 32)
			elseif lead == 209 and byte == 145 then
				return "\208\129"
			end
		elseif lead == 208 then
			if byte >= 144 and byte <= 159 then
				return "\208" .. string.char(byte + 32)
			elseif byte >= 160 and byte <= 175 then
				return "\209" .. string.char(byte - 32)
			elseif byte == 129 then
				return "\209\145"
			end
		end
	end))
end

-- "bOB" -> "Bob", "яша" -> "Яша": a name the way WoW writes it.
local function ProperName(name)
	name = SwapCase(LowerASCII(name), false)
	local first = name:match("^[%z\1-\127\194-\244][\128-\191]*") or ""
	return SwapCase(first:upper(), true) .. name:sub(#first + 1)
end
ns.ProperName = ProperName

-- Players whose name starts with this text ("bob", "Bob-TarrenMill"), from the synced data and your
-- saved lookups: a sorted list of { who = "bob-tarren-mill", key =, percent =, spec =, timed = } with
-- each one's best run, exact names first. Second value: true when there are more than limit.
function ns.SearchPlayers(text, limit)
	text = strtrim(text or ""):gsub("%s*%-%s*", "-")
	local typedName, typedRealm = text:match("^([^-]+)%-?(.*)$")
	if not typedName or #typedName < 2 then
		return {}, false
	end
	local name = LowerASCII(ProperName(typedName))
	local starts = { typedRealm == "" and name or (name .. "-" .. ns.GetRealmSlug(typedRealm)) }
	if typedRealm ~= "" then -- a realm that's still being typed: "tarr"
		starts[2] = name .. "-" .. LowerASCII(typedRealm)
	end
	local found, list, more = {}, {}, false
	local function Add(who, entry, role)
		local p = found[who]
		if not p then
			if #list >= limit then
				more = true
				return true
			end
			p = { who = who, exact = who:match("^[^-]+") == name }
			found[who] = p
			list[#list + 1] = p
		end
		if entry and not entry.none and (entry.key or 0) > 0 and (not p.key or (entry.timed and not p.timed)
				or (entry.timed == p.timed and (entry.key > p.key or (entry.key == p.key and (entry.percent or 0) > (p.percent or 0))))) then
			p.key, p.percent, p.spec, p.timed, p.role = entry.key, entry.percent, entry.runSpec, entry.timed, role
		end
	end
	for _, start in ipairs(starts) do
		for _, dungeon in ipairs(ns.Season.dungeons) do
			local encID = dungeon.wclEncounterID
			if ns.HasSyncedLogs() then
				-- Exact name first, so a short name isn't pushed out by the longer ones.
				for _, from in ipairs(typedRealm == "" and { start .. "-", start } or { start }) do
					EachLineStarting(encID, from, function(line)
						local who, code, entry = ParseSyncedLine(encID, line)
						return who and Add(who, entry, CODE_TO_ROLE[code])
					end)
				end
			end
			for who, entry in pairs(PugLogsDB.liveSaved and PugLogsDB.liveSaved[encID] or {}) do
				if who:sub(1, #start) == start:lower() then
					Add(who, entry)
				end
			end
		end
	end
	table.sort(list, function(a, b)
		if a.exact ~= b.exact then
			return a.exact
		end
		if (a.key or 0) ~= (b.key or 0) then
			return (a.key or 0) > (b.key or 0)
		end
		return a.who < b.who
	end)
	return list, more
end

-- Every run we have of one player ("name-realmslug"): one row per season dungeon and role,
-- { dungeon =, role =, entry = }; entry nil when there's nothing for that dungeon.
function ns.PlayerRuns(who)
	local rows = {}
	for _, dungeon in ipairs(ns.Season.dungeons) do
		local encID, any = dungeon.wclEncounterID, false
		local live = ns.LiveEnabled() and PugLogsDB.liveSaved and PugLogsDB.liveSaved[encID]
			and PugLogsDB.liveSaved[encID][who:lower()]
		if live and (live.lookedUpAt or 0) < time() - KeepSeconds() then
			live = nil
		end
		local roles = SyncedRoles(encID, who)
		for _, code in ipairs({ "T", "H", "D" }) do
			if roles and roles[code] then
				rows[#rows + 1] = { dungeon = dungeon, role = CODE_TO_ROLE[code], entry = roles[code] }
				any = true
			end
		end
		-- A looked-up run is shown too when it says something the synced ones don't.
		if live and (not any or not live.none) then
			local same = false
			for _, code in ipairs({ "T", "H", "D" }) do
				local e = roles and roles[code]
				same = same or (e and e.key == live.key and e.runSpec == live.runSpec)
			end
			if not same then
				rows[#rows + 1] = { dungeon = dungeon, entry = live }
				any = true
			end
		end
		if not any then
			rows[#rows + 1] = { dungeon = dungeon }
		end
	end
	return rows
end

-- A run's full lines, for the Search tab's tooltip.
function ns.AddRunTooltip(tooltip, entry, dungeon)
	if not entry then
		tooltip:AddLine(ns.HasSyncedLogs() and MissingSyncedText(dungeon) or "Not looked up yet.", 0.6, 0.6, 0.6, true)
	elseif ns.UnavailableText(entry) then
		tooltip:AddLine(ns.UnavailableText(entry), 1, 0.7, 0.28, true)
	elseif entry.none then
		tooltip:AddLine(entry.hidden and "Logs hidden - they hid their rankings on Warcraft Logs."
			or entry.other and ns.OtherCharacterText(entry) or "No logs in this dungeon this season.", 0.6, 0.6, 0.6, true)
	else
		AddRunLines(tooltip, entry)
		if entry.runSpec and entry.runSpec ~= "" then
			tooltip:AddLine("as " .. entry.runSpec .. (entry.reason and entry.reason ~= "" and (" - " .. entry.reason) or ""), 0.6, 0.6, 0.6)
		end
	end
	if entry and LookedUpText(entry.lookedUpAt, entry.synced) then
		tooltip:AddLine(LookedUpText(entry.lookedUpAt, entry.synced), 0.5, 0.5, 0.5)
	end
end

if TooltipDataProcessor and Enum and Enum.TooltipDataType then
	TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Unit, function(tooltip)
		pcall(AddUnitLines, tooltip) -- a problem here must never break the mouse-over window
	end)
end

-- Shared with the applicant panel (Panel.lua).
ns.AddApplicantTooltip = AddApplicantLines
ns.PercentColor = PercentColor

local function OnApplicantEnter(self)
	local parent = self:GetParent()
	local applicantID = parent and parent.applicantID
	if applicantID and self.memberIdx and not ns.IsSecret(applicantID) then
		AddApplicantLines(applicantID, self.memberIdx)
	end
end

-- The Group Finder UI normally loads before addons; hook it once it exists.
local hooked, searchHooked = false, false
local function HookGroupFinder()
	if not hooked and LFGListApplicantMember_OnEnter then
		hooksecurefunc("LFGListApplicantMember_OnEnter", OnApplicantEnter)
		hooked = true
	end
	-- Groups in the search results. EllesmereUI's own list fills its tooltip with this function too.
	if not searchHooked and LFGListUtil_SetSearchEntryTooltip then
		hooksecurefunc("LFGListUtil_SetSearchEntryTooltip", function(tooltip, resultID)
			pcall(AddSearchResultLines, tooltip, resultID) -- must never break the Group Finder
		end)
		searchHooked = true
	end
	AddViewerButton()
end

local events = CreateFrame("Frame")
events:RegisterEvent("PLAYER_LOGIN")
events:RegisterEvent("ADDON_LOADED")
events:SetScript("OnEvent", function(_, event, name)
	if event == "PLAYER_LOGIN" or name == "Blizzard_GroupFinder" then
		HookGroupFinder()
	end
end)
