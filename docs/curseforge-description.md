# PugLogs

**See your Mythic+ applicants' Warcraft Logs runs right in the Group Finder, and filter out the
ones you'd never invite.**

When you list a key, dozens of players apply. Checking them on Warcraft Logs means finding each
character page, picking your dungeon and digging for their best run. PugLogs does that for
every applicant: hover them and you see their run, or read the whole list in a panel next to the
Group Finder.

PugLogs comes in two parts:

- **The addon** (this download): filters, the applicant panel (with Logs, Invite and Decline
  buttons and applicant notes), My players and Check logs links. These work on their own. If you
  have the Raider.IO addon, the panel also shows the rating of an applicant's main.
- **The free PugLogs app** for Windows and macOS: fetches runs from Warcraft Logs using your own
  free API key. Download: https://github.com/roeescharf-sys/PugLogs/releases/latest

You can use the app in two ways:

- **Sync to WoW:** download the leaderboards for the keys, dungeons and specs you choose into the
  addon. After that you play without the app, screenshots or pasting.
- **Live lookups:** the app looks up each applicant when they apply, and you paste the results into
  WoW.

![The PugLogs app window](https://raw.githubusercontent.com/roeescharf-sys/PugLogs/main/docs/images/app-light.png)

---

## Sync to WoW

1. In the app, click **Sync to WoW**. Choose the key levels (+21 and up by default), dungeons,
   classes and specs, and DPS, HPS or Boss DPS for each role.
2. Click **Sync Now** and wait until it's done. The app shows an estimate first. All dungeons and
   specs from +21 can take several hours, because Warcraft Logs limits how much a key can read per
   hour. The app waits for each reset and continues by itself. Fewer dungeons, specs or key levels
   are faster.
3. In WoW, type `/reload`.
4. Turn off live lookups in `/pl opt`. You can close the app now.

- **Already synced** shows for each dungeon which keys and specs you have, and from when. With
  **Keys you already synced** set to Skip, a sync only reads the key levels that are missing. If you
  have +21 and +22 and now want +20 and +23, it reads only +20 and +23.
- **Large syncs run over many hours.** The app uses the points of one hour, waits for the reset and
  goes on, also after you close and open the app. **Use each hour** keeps a half or three quarters of
  your points free for live lookups.
- **Boss and priority damage** (optional, off by default): after a sync, the app also reads the damage
  that each player did to each enemy in the logged runs. Tooltips then show the DPS **in the boss
  fights** and the **Priority DPS**, which is the damage to important trash mobs. You choose from
  which key level, and you can change the list of priority mobs for each dungeon. This takes about
  3 ordinary points and 1 second per run. Runs from a sync before version 0.11 need one more sync first.
- **Auto-sync** repeats the sync every hour, every 6 or 12 hours, or once a day while the app is
  open. Type `/reload` to load the new data.
- Synced data holds **logged runs in the key levels you chose**. For anyone else, the addon shows
  the highest key that WoW itself reports for them in your dungeon, marked **no log**.
- The percentile in synced data is calculated by PugLogs from the leaderboard, so it can differ from
  the one on Warcraft Logs.
- **After you update the addon through CurseForge or Wago, open the app once.** The update replaces
  the synced data with an empty file. The app keeps a copy and puts it back within a minute. Then
  type `/reload` in WoW.
- Raids aren't part of the sync. They need live lookups.

---

## Groups you want to join

Hover a group in the Group Finder to see the runs of its **leader** and its members in that dungeon,
before you apply. This uses your synced data and your saved lookups. WoW gives the members without
their realm, so PugLogs finds them by name and class. If several players have the same name, the
tooltip says so.

## Find any player

The panel has a **Search** tab. Type a name, or only the start of it, to see that player's runs in
every dungeon. They do not have to be in your group or your applicants. `/pl find Name-Realm` and
**Show runs** in the right-click menu do the same. If the player is not in your data and live lookups
are on, click **Load** next to a dungeon to look them up.

## Damage to single mobs

Click **Mobs** in the panel (or type `/pl mobs`) and tick the mobs that matter to you, for example
Brutal Overseer in Voidscar Arena. Tooltips then show how much damage each player did to that mob in
their run. You can choose from the priority mobs that are ticked in the app, and Boss and priority
damage must be on.

---

## Warcraft Logs runs for your applicants (with the app)

Hover an applicant and you see **their highest timed run in the dungeon you listed**. You list a
Temple of Sethraliss, you see their highest timed Temple of Sethraliss:

```
PugLogs - Temple of Sethraliss
+19  31:03 timed        364K DPS (57)
as Balance
highest timed - 12 Oct 2026
Looked up today
```

- **DPS, or HPS for healers**, with the **percentile** Warcraft Logs shows on the log (same spec,
  same key level), in Warcraft Logs' colours. In the app you choose DPS, HPS and **Boss DPS**
  (damage to bosses only) for each role, in any combination - a tank's DPS and HPS, for example.
  This Boss DPS from Warcraft Logs is divided by the time of the whole run, so it is much lower than
  the DPS in a boss fight. **Boss and priority damage** shows the DPS in the boss fights.
- **The right run:** runs in the role they applied as come first. You get their highest timed run (the
  best percentile if they timed that level more than once); if nothing is timed, their highest run, marked as over time. The date of the run is shown too.
- **Higher runs over time:** if they finished a higher key but didn't time it, you see that run in
  red as well (live lookups).
- **Higher keys from WoW:** if WoW reports a higher key than their log, you see both, for example
  `+22 (+21)`.
- **Runs without a log:** if nobody logged their highest timed run, you see it marked **no log**,
  with the numbers of their best logged run under it.
- **Warnings:** if they have no runs in the role they applied as, you see another role's run with
  a red warning; a run in another spec of the same role gets an orange one.
- **"No logs in this dungeon this season"** and **"Logs hidden"** (they hid their rankings on
  Warcraft Logs) are shown as such. If the name belongs to another character on Warcraft Logs, for
  example after a rename, live lookups tell you that too.
- **Saved lookups:** every live lookup is kept, 1 day by default (up to 365 in the app's Settings).
  Someone who applies again shows their run right away, with no new paste and no API points spent.
  The tooltip says when they were looked up. Saved runs are per dungeon.
- **Look up logs again:** right-click an applicant or group member to fetch their logs fresh, then
  Paste logs again (live lookups).

### Getting live lookups into WoW: Paste logs

If you use Sync to WoW, you don't need this.

Addons can't receive data from other programs while the game runs, but they can take text you
paste. Click **Paste logs** (above your group's role icons in the Group Finder), wait for
**"Ready"**, then press **Cmd+V / Ctrl+V**. The app has put the latest results on your clipboard;
chat says "Loaded N player(s)", and your own clipboard text is put back a minute later.

- You can also open the paste box with a key: Options > Keybindings > AddOns > PugLogs.
- The **PugLogs** checkbox next to the button turns live lookups on or off.

---

## Applicant panel

Next to the Group Finder, PugLogs shows its own list of your applicants:

- **Without the filtered ones**, grouped by role (tanks, healers, DPS).
- **Sort by Log, DPS, Rating, iLvl, Role or Applied order.** A group that applied together is
  sorted by its best member and stays together. With the Raider.IO addon,
  alts with a higher-rated main show their main's rating next to theirs and sort by the higher of
  the two.
- Each row: role, name in class colour (with a note icon if they wrote an applicant note - the full note
  is in the tooltip), item level, rating and their run (key, timed or over, percentile, DPS or HPS).
  `!` = run in another role, `*` = another spec. A number in brackets, as in `+22 (+21)`, is the
  key of their best log when their highest key has none.
- **Logs, Invite (+) and Decline (x)** buttons on each application.
- Hover a row for the full tooltip. The footer counts the filtered applicants and lists them with
  the reason on hover.
- It sits beside Raider.IO's profile window when that's open. Drag it anywhere; close it with its
  X and bring it back with `/pl panel`. It never changes Blizzard's own list.

---

## Filters (no app needed)

Set them in `/pl opt`:

- **Minimum item level** and **minimum M+ rating**
- **Roles** they applied as - e.g. no more healers once you have one
- **Classes and specs** - a box for each; ticking a class ticks all its specs
- **Specs already in your group** (you included) are filtered out automatically and come back when
  that player leaves; chat tells you when this happens. Optionally whole classes.
- **Minimum DPS** (in thousands) for DPS applicants, using the run PugLogs shows for them (needs
  synced data or a paste)

Filtered applicants are never looked up, so they cost no API points. To see why someone was
filtered, hover the panel's footer, e.g. "item level 325 < 330" or "a Frost Mage is already in your
group (Anna)". The filters are for Mythic+ only: in a raid listing every applicant is looked up.

They are hidden and sorted in the PugLogs panel only: PugLogs never changes Blizzard's Group Finder
list (since Midnight that makes the Group Finder show Lua errors).

---

## My players

Right-click any player - an applicant, someone in your group, your target, a name in chat, friends,
guild or communities - and choose **Add to my players...** to mark them **Good**, **Okay** or
**Avoid** with a note ("great tank, logs undersell him").

- Your mark and note show in their tooltip when you hover them as an applicant, in the world or in
  your party frames.
- **Chat tells you** when a saved player applies or joins your group.
- The panel's **My players** tab (or `/pl players`) lists them: filter by role and mark, click to
  edit or remove.
- **Hide players I marked Avoid** (off by default) leaves them out of the panel and never looks
  them up.
- Saved for your whole account. The app window shows your marks too.

---

## Players in your group (with the app)

Hover the players in your party, or yourself, to see their run in your group's dungeon (its listing,
the last one it had, or your own key), whether or not you're the leader. This works with synced data
right away. With live lookups, the app looks up your party members and you Paste logs first. If your
group isn't listed, `/pl paste` opens the paste box. On by default.

## Raids (with live lookups, off by default)

Turn on **Look up raid applicants** in `/pl opt`. When you list the current raid, each applicant
shows their **bosses killed** at your difficulty and their **average parse**, best and median. For a
one-boss raid such as The Tidebound Grotto, you see their kills and the DPS or HPS of their best
kill. A full raid costs more of your hourly limit than a dungeon (about 5 ranking points per player
against 2), and the filters don't apply to raids. Needs an English game client for now.

## Check logs (no app needed)

Right-click any player and choose **Check logs** to get a link to their Warcraft Logs page for your
dungeon (or your raid and difficulty). Press Cmd+C / Ctrl+C and paste it in your browser.
`/pl Name-Realm` does the same from chat, e.g. `/pl Anna-Kazzak voidscar`.

---

## The PugLogs app

- A **live window** next to the game: your applicants and your group with their runs, updating by
  itself within seconds. Click a key level to open that exact log, click a name for their Warcraft
  Logs page.
- **Sort** (applied order, role, rating, log) and its own **filters**.
- **Settings:** how long to keep lookups, DPS/HPS/Boss DPS per role, boss and priority damage for live
  lookups, coloured names, spec icons.
- **Sync to WoW**, with an estimate of the time and the number of synced runs per dungeon.
- **Two meters of your Warcraft Logs API use**, with the time until they reset: **Ranking points** for
  lookups and leaderboards, and **Ordinary points** for boss and priority damage. **Keep on top**
  floats the window over WoW (windowed mode).
- **Installs and updates the addon** for you, and tells you when a new version is out (with the
  Windows installer or the Mac app, "Update Now" installs it).
- Light and dark, following your system.

![Settings in the PugLogs app](https://raw.githubusercontent.com/roeescharf-sys/PugLogs/main/docs/images/app-settings.png)

![The PugLogs app in dark mode](https://raw.githubusercontent.com/roeescharf-sys/PugLogs/main/docs/images/app-dark.png)

---

## Setup

1. Download the app: https://github.com/roeescharf-sys/PugLogs/releases/latest - Windows installer
   (or zip) or macOS disk image.
2. Start it. It installs the addon and walks you through making a **free Warcraft Logs API key**
   (about a minute). The key stays on your computer.
3. In WoW, type `/reload` (restart the game the first time).
4. Choose how you want to use it:
   - **Sync to WoW:** follow the steps at the top of this page.
   - **Live lookups:** make sure the **PugLogs** box in the Group Finder is ticked (Paste logs only
     shows while it is), and start the app before you list a key.

Everyone who uses PugLogs makes their own free key, and Warcraft Logs limits how much each key can
read per hour. A live lookup of a new player costs 2 ranking points, plus 1 for each extra number you
turn on. With a limit of 250 ranking points, that is about 120 new players an hour. The meter in the app shows
your own limit. If the hour runs out, lookups and syncs pause and continue by themselves when it
resets.

## Commands

| | |
|---|---|
| `/pl opt` | Settings, filters, My players options and the app download link |
| `/pl panel` | Open the applicant panel |
| `/pl players` | Open your saved players |
| `/pl find Name-Realm` | A player's runs in every dungeon |
| `/pl synced` | What you synced, and when |
| `/pl mobs` | Choose the mobs whose damage you want to see |
| `/pl paste` | Open the paste box (when your group isn't listed) |
| `/pl Name-Realm [dungeon]` | Link to a player's logs |

Everything else is a button: **Paste logs** in the Group Finder, **Check logs**, **Look up logs
again**, **Show runs** and **Add to my players...** in the right-click menu.

## Good to know

- PugLogs never plays for you or sends chat messages. With live lookups on, it shows a small faint
  code near the top-left corner and takes a screenshot when your applicants or group change and when
  you paste; the app reads it and deletes it. Never in combat or during a key, and your own
  screenshots are never touched. With live lookups off, it takes no screenshots.
- The app talks to Warcraft Logs and GitHub (update check). Error reports go to the developer only
  when you click Send Report, or automatically if you turn that on.
  You can add your Discord name, so the developer can message you. Without it, reports are anonymous.
- The app adds a tiny "PugLogs (app)" addon so PugLogs knows the app is installed.
- **EU realms only** for now.
- Current season: Midnight Season 2.

Source code, help and issues: https://github.com/roeescharf-sys/PugLogs
