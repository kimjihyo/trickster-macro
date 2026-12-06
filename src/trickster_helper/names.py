"""Monster and item names from trickster-db (data/monsters.json, data/items.json),
where monsters appear (data/monster_spawns.json) and where NPCs stand
(data/npc_locations.json).

The hunt and drill filters compare exact game names, so names coming from
MCP are checked here: ``resolve`` maps a name typed with other spacing or
case to the game's spelling, ``suggest`` ranks candidates the same way as the
app's autocomplete (client/src/suggest.js). Regenerate the files with
tools/import_trickster_db.py.
"""

import json
from functools import cache, lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
KINDS = ("monsters", "items")


def normalized(text):
    return "".join(str(text).split()).lower()


class NameList:
    def __init__(self, names):
        self.names = []
        self.keys = []
        self.by_key = {}
        seen = set()
        for name in names:
            if not name or name in seen:
                continue
            seen.add(name)
            key = normalized(name)
            self.names.append(name)
            self.keys.append(key)
            self.by_key.setdefault(key, name)  # the list order decides between spellings

    def resolve(self, name):
        """The listed name equal to ``name`` (spaces and case ignored), or None."""
        name = str(name).strip()
        if name in self.by_key.values():
            return name
        return self.by_key.get(normalized(name))

    def suggest(self, query, limit=5):
        """Up to ``limit`` names: exact, then prefix, then contains; shorter first."""
        q = normalized(query)
        if not q:
            return []
        hits = []
        for order, (name, key) in enumerate(zip(self.names, self.keys, strict=True)):
            at = key.find(q)
            if at >= 0:
                rank = 0 if len(key) == len(q) else 1 if at == 0 else 2
                hits.append((rank, len(key), order, name))
        return [h[3] for h in sorted(hits)[:limit]]


SOURCES = {"region": "일반", "mission": "미션", "harcon_defense": "하르콘 수호전"}


class Spawns:
    """Monster name -> levels and maps (several client records can share a name)."""

    def __init__(self, entries):
        self.entries = {e["name"]: e for e in entries}
        self.names = NameList([e["name"] for e in entries])

    def find(self, query, limit=5):
        """The monster named ``query`` (spaces and case ignored), else up to ``limit`` candidates."""
        exact = self.names.resolve(query)
        names = [exact] if exact else self.names.suggest(query, limit)
        return dict(
            exact=exact is not None,
            monsters=[
                dict(
                    name=name,
                    levels=self.entries[name]["levels"],
                    maps=[
                        dict(
                            map=m["map"],
                            map_name=m["map_name"],
                            source=", ".join(SOURCES.get(k, k) for k in m["kinds"]),
                        )
                        for m in self.entries[name]["maps"]
                    ],
                )
                for name in names
            ],
        )


@lru_cache(maxsize=1)
def monster_spawns():
    return Spawns(json.loads((DATA / "monster_spawns.json").read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def npc_places():
    """NPC name -> maps it is placed on, with its spots (client placement files)."""
    entries = json.loads((DATA / "npc_locations.json").read_text(encoding="utf-8"))
    return {e["name"]: e["maps"] for e in entries}


@cache
def name_list(kind):
    if kind not in KINDS:
        raise ValueError(f"알 수 없는 이름 목록: {kind}")
    return NameList(json.loads((DATA / f"{kind}.json").read_text(encoding="utf-8")))
