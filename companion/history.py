"""What was synced and when: per dungeon, spec, number (DPS, HPS, Boss DPS) and key level.

The synced file in the addon holds runs, but a run can't say that its list was read to the end, and
a dungeon with no +23 runs looks the same as one that was never synced at +23. This is the record of
that. It decides what "Sync only what's missing" reads, and the addon shows it too.

Stored as {region: {dungeon ID: {"MAGE:Frost": {"dps": {"21": Unix time}}}}}.
"""
import json
import os
import threading
import time

ANY_KEY = 28  # the highest key level a sync asks for: "+21 and up" is stored as 21 to 28


class History:
    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()  # a sync adds to it while the window reads it
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
            self.exists = isinstance(self.data, dict)
        except (OSError, ValueError):
            self.exists = False
        if not self.exists:
            self.data = {}

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with self._lock:
            text = json.dumps(self.data)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, self.path)
        self.exists = True

    def mark(self, region, dungeon_id, spec_key, metric, min_key, max_key, at=None):
        """This list was read to the end for these key levels."""
        with self._lock:
            keys = (self.data.setdefault(region, {}).setdefault(str(dungeon_id), {})
                    .setdefault(spec_key, {}).setdefault(metric, {}))
            for key in range(min_key, max_key + 1):
                keys[str(key)] = int(at or time.time())

    def synced_at(self, region, dungeon_id, spec_key, metrics, min_key, max_key):
        """When all of these were synced (the oldest of them), or None if any was never synced."""
        with self._lock:
            spec = self.data.get(region, {}).get(str(dungeon_id), {}).get(spec_key, {})
            times = [spec.get(m, {}).get(str(k)) for m in metrics for k in range(min_key, max_key + 1)]
        return min(times) if times and all(times) else None

    def _levels(self, region, dungeon_id):
        """[(spec_key, {key level: newest time})]"""
        with self._lock:
            out = []
            for spec_key, metrics in sorted(self.data.get(region, {}).get(str(dungeon_id), {}).items()):
                newest = {}
                for keys in metrics.values():
                    for key, at in keys.items():
                        newest[int(key)] = max(at, newest.get(int(key), 0))
                out.append((spec_key, newest))
            return out

    def ranges(self, region, dungeon_id, same_time=False):
        """[(spec_key, lowest key, highest key, synced at)] for a dungeon, neighbouring key levels
        joined; the time is the oldest one in the range. same_time: only join key levels synced at
        the same time, so that the addon can give each run its own date."""
        out = []
        for spec_key, newest in self._levels(region, dungeon_id):
            for key in sorted(newest):
                at = newest[key]
                if out and out[-1][0] == spec_key and out[-1][2] == key - 1 and (not same_time or out[-1][3] == at):
                    out[-1] = (spec_key, out[-1][1], key, min(at, out[-1][3]))
                else:
                    out.append((spec_key, key, key, at))
        return out

    def overview(self, region, dungeon_ids):
        """For the window: {dungeon ID: [{"min", "max", "specs": [...], "oldest", "newest"}]}, the
        specs that share a key range together, the row with the most specs first."""
        out = {}
        for d in dungeon_ids:
            rows = {}
            for spec_key, low, high, at in self.ranges(region, d):
                row = rows.setdefault((low, high), {"min": low, "max": high, "specs": [], "oldest": at, "newest": at})
                row["specs"].append(spec_key)
                row["oldest"], row["newest"] = min(row["oldest"], at), max(row["newest"], at)
            out[str(d)] = sorted(rows.values(), key=lambda r: (-len(r["specs"]), -r["max"], -r["min"]))
        return out
