"""The app's bundled game data, from trickster-db's trickster.sqlite.

Usage:
    python tools/import_trickster_db.py <trickster-db checkout or trickster.sqlite>

Writes into src/trickster_helper/data:
- items.json: item names for the item filters (inventory items, cash-shop
  items last; camp furniture and PC-room items never drop, so they are left out),
- monsters.json: monster names for the monster filter (monsters placed on a map first),
- monster_spawns.json: per monster name, its levels and the maps it appears on
  (MCP find_monster),
- map_graph.json: map names and the portals one can walk through
  (region_portal: walk into ``bounds``; door_portal: walk onto ``position``) for travel,
- npc_locations.json: per NPC name, the maps it is placed on and its spots
  (MCP find_npc, which also works with the game closed).

trickster-db is private; the app never fetches it. Re-run this after the
client or trickster-db changes.
"""

import json
import sqlite3
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "trickster_helper" / "data"
CASH_TABLE = "ItemParamCM2"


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
    rows = db.execute(
        "SELECT name FROM items WHERE namespace = 'inventory' ORDER BY source_table = ?, rowid", (CASH_TABLE,)
    )
    return unique(name for (name,) in rows)


def located_monsters(db):
    """Monster rows, those placed on a map first (the ones a hunt filter names)."""
    return db.execute(
        """SELECT monster_id, name, level FROM monsters AS m
           ORDER BY NOT EXISTS (SELECT 1 FROM monster_locations AS l WHERE l.monster_id = m.monster_id),
                    m.rowid"""
    ).fetchall()


def map_names(db):
    return {map_id: name for map_id, name in db.execute("SELECT map_id, name FROM maps")}


def monster_spawns(db):
    """One entry per monster name (several client records can share a name)."""
    names = map_names(db)
    kinds = {}
    for monster_id, map_id, kind in db.execute(
        "SELECT monster_id, map_id, kind FROM monster_location_evidence ORDER BY monster_id, map_id, evidence_no"
    ):
        kinds.setdefault((monster_id, map_id), set()).add(kind)
    places = {}
    for monster_id, map_id in db.execute("SELECT monster_id, map_id FROM monster_locations ORDER BY rowid"):
        places.setdefault(monster_id, []).append(map_id)
    by_name = {}
    for monster_id, name, level in located_monsters(db):
        name = (name or "").strip()
        if not name:
            continue
        entry = by_name.setdefault(name, dict(name=name, levels=[], maps=[]))
        if level is not None and level not in entry["levels"]:
            entry["levels"].append(level)
        for map_id in places.get(monster_id, []):
            found = kinds.get((monster_id, map_id), set())
            spot = next((m for m in entry["maps"] if m["map"] == map_id), None)
            if spot is None:
                entry["maps"].append(dict(map=map_id, map_name=names.get(map_id), kinds=sorted(found)))
            else:
                spot["kinds"] = sorted(set(spot["kinds"]) | found)
    for entry in by_name.values():
        entry["levels"].sort()
    return list(by_name.values())


def map_graph(db):
    maps = {
        key: name
        for key, name in db.execute("SELECT node_key, name FROM map_nodes ORDER BY rowid")
        if key.isdigit() and name
    }
    links = {}
    for source, target, kind, evidence in db.execute(
        "SELECT from_key, to_key, kind, evidence_json FROM map_edges ORDER BY edge_id"
    ):
        if source not in maps or target not in maps or target == source:
            continue
        edge = json.loads(evidence or "{}")
        if kind == "region_portal" and edge.get("bounds"):
            link = dict(to=int(target), kind="region", bounds=edge["bounds"], layer=edge.get("layer", 0))
        elif kind == "door_portal" and edge.get("position"):
            link = dict(to=int(target), kind="door", position=edge["position"], layer=edge.get("layer", 0))
        else:
            continue  # NPC teleports and rules: travel only walks
        links.setdefault(source, []).append(link)
    return {
        "source": "trickster-db trickster.sqlite map_nodes/map_edges (client MD3/LYR portals)",
        "maps": maps,
        "links": links,
    }


def npc_locations(db):
    """One entry per NPC name: the maps it is placed on and its spots (map px)."""
    names = map_names(db)
    by_name = {}
    for name, map_id, coordinates in db.execute(
        """SELECT n.name, l.map_id, l.coordinates_json FROM npc_locations AS l
           JOIN npcs AS n ON n.npc_id = l.npc_id ORDER BY n.rowid, l.rowid"""
    ):
        name = (name or "").strip()
        if not name:
            continue
        entry = by_name.setdefault(name, dict(name=name, maps=[]))
        spot = next((m for m in entry["maps"] if m["map"] == map_id), None)
        if spot is None:
            spot = dict(map=map_id, map_name=names.get(map_id), positions=[])
            entry["maps"].append(spot)
        for point in json.loads(coordinates or "[]"):
            position = [point["x"], point["y"]]
            if position not in spot["positions"]:
                spot["positions"].append(position)
    return list(by_name.values())


def read(path):
    """Every bundled file's content, by file name."""
    db = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        return {
            "items.json": item_names(db),
            "monsters.json": unique(name for _, name, _ in located_monsters(db)),
            "monster_spawns.json": monster_spawns(db),
            "map_graph.json": map_graph(db),
            "npc_locations.json": npc_locations(db),
        }
    finally:
        db.close()


def main(source):
    path = Path(source)
    if path.is_dir():
        path = path / "trickster.sqlite"
    OUT.mkdir(parents=True, exist_ok=True)
    for name, values in read(path).items():
        target = OUT / name
        target.write_text(
            json.dumps(values, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8"
        )
        if name == "map_graph.json":
            links = sum(len(v) for v in values["links"].values())
            count = f"{len(values['maps']):,} maps, {links:,} links"
        else:
            count = f"{len(values):,} entries"
        print(f"{name}: {count} ({target.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main(sys.argv[1])
