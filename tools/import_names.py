"""Item and monster names for the filter autocomplete, from trickster-db.

Usage:
    python tools/import_names.py <trickster-db checkout>

Reads items/catalog/inventory.jsonl, items/catalog/cash.jsonl and
monsters/catalog.json, and writes src/trickster_helper/data/items.json and
monsters.json (JSON arrays of unique display names) and monster_spawns.json
(where each monster name appears: levels and maps, for MCP find_monster). The app's filter fields
autocomplete from them and the MCP server checks filter names against them.
Items from the inventory tables come before cash-shop items (in client
order), so common drops win ties. trickster-db is private; the app never
fetches it, re-run this instead.
"""

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "trickster_helper" / "data"
ITEM_FILES = ("inventory.jsonl", "cash.jsonl")


def unique(names):
    seen = set()
    out = []
    for name in names:
        name = (name or "").strip()
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def item_names(db):
    for file in ITEM_FILES:
        with open(db / "items" / "catalog" / file, encoding="utf-8-sig") as lines:
            for line in lines:
                if line.strip():
                    yield json.loads(line).get("name")


def monster_names(db):
    catalog = json.loads((db / "monsters" / "catalog.json").read_text(encoding="utf-8-sig"))
    # Monsters placed on a map first: those are the ones a hunt filter names.
    entries = sorted(catalog["monsters"].values(), key=lambda m: not m.get("locations"))
    return (m.get("name") for m in entries)


def monster_spawns(db):
    """One entry per monster name (several client records can share a name)."""
    catalog = json.loads((db / "monsters" / "catalog.json").read_text(encoding="utf-8-sig"))
    map_names = {int(k): v.get("name") for k, v in catalog["maps"].items()}
    by_name = {}
    for monster in sorted(catalog["monsters"].values(), key=lambda m: not m.get("locations")):
        name = (monster.get("name") or "").strip()
        if not name:
            continue
        entry = by_name.setdefault(name, dict(name=name, levels=[], maps=[]))
        if monster.get("level") is not None and monster["level"] not in entry["levels"]:
            entry["levels"].append(monster["level"])
        for place in monster.get("locations") or []:
            map_id = place["mapId"]
            kinds = sorted({e["kind"] for e in place.get("evidence", [])})
            spot = next((m for m in entry["maps"] if m["map"] == map_id), None)
            if spot is None:
                entry["maps"].append(dict(map=map_id, map_name=map_names.get(map_id), kinds=kinds))
            else:
                spot["kinds"] = sorted(set(spot["kinds"]) | set(kinds))
    for entry in by_name.values():
        entry["levels"].sort()
    return list(by_name.values())


def write(name, values):
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    path.write_text(json.dumps(values, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(values):,} names -> {path} ({path.stat().st_size:,} bytes)")


def main(root):
    db = Path(root)
    write("items.json", unique(item_names(db)))
    write("monsters.json", unique(monster_names(db)))
    write("monster_spawns.json", monster_spawns(db))


if __name__ == "__main__":
    main(sys.argv[1])
