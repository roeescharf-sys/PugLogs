"""Writes companion/mobs.py and PugLogs/Data/Mobs.lua: the trash enemies of every season dungeon, for the priority mob lists.

    python3 tools/update_mobs.py [path to the MythicDungeonTools addon folder]

Run it when a new season starts, after PugLogs/Data/Season.lua is updated. Names, IDs and enemy
forces come from Mythic Dungeon Tools. BOSSES in companion/priority.py has to be updated by hand."""
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MDT = "/Applications/World of Warcraft/_retail_/Interface/AddOns/MythicDungeonTools"


def letters(text):
    return re.sub(r"[^a-z]", "", text.lower())


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else MDT
    files = {letters(os.path.basename(p)[:-4]): p for p in glob.glob(os.path.join(folder, "*", "*.lua"))}
    with open(os.path.join(ROOT, "PugLogs", "Data", "Season.lua"), encoding="utf-8") as f:
        dungeons = re.findall(r'name = "([^"]+)",\s*wclEncounterID = (\d+)', f.read())
    out = ['"""The trash enemies of the season\'s dungeons. Made by tools/update_mobs.py, don\'t edit."""\n',
           "# {dungeon ID: {NPC ID: (name, enemy forces)}}", "MOBS = {"]
    lua = ["-- The trash enemies of the season's dungeons, for the Mobs menu. Made by tools/update_mobs.py.",
           "-- [dungeon ID] = { [NPC ID] = name }. A mob with several IDs has its lowest one here.",
           "local _, ns = ...", "", "ns.Mobs = {"]
    for name, dungeon_id in dungeons:
        with open(files[letters(name)], encoding="utf-8") as f:
            text = f.read()
        mobs = {}
        for block in re.split(r"\n  \[\d+\] = \{", text[text.index("dungeonEnemies[dungeonIndex]"):])[1:]:
            def field(key):
                m = re.search(r'\["%s"\] = (?:"((?:[^"\\]|\\.)*)"|([^,\n]+)),' % key, block)
                return (m[1] or m[2]).replace("\\", "") if m else ""
            if int(field("count") or 0) > 0:
                mobs[int(field("id"))] = (field("name"), int(field("count")))
        out.append(f"    {dungeon_id}: {{  # {name}")
        out += [f'        {i}: ("{n}", {c}),' for i, (n, c) in sorted(mobs.items(), key=lambda m: (-m[1][1], m[1][0], m[0]))]
        out.append("    },")
        first = {}
        for i, (n, _) in sorted(mobs.items()):
            first.setdefault(n, i)
        lua.append(f"\t[{dungeon_id}] = {{ -- {name}")
        lua += [f'\t\t[{i}] = "{n}",' for n, i in sorted(first.items())]
        lua.append("\t},")
        print(f"{name}: {len(mobs)} enemies")
    with open(os.path.join(ROOT, "companion", "mobs.py"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n}\n")
    with open(os.path.join(ROOT, "PugLogs", "Data", "Mobs.lua"), "w", encoding="utf-8") as f:
        f.write("\n".join(lua) + "\n}\n")


if __name__ == "__main__":
    main()
