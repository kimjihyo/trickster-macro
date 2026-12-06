"""Trim trickster-db's map graph to what travel needs: map names and walkable links.

Usage:
    python tools/import_map_graph.py <trickster-map-graph.json>

Writes src/trickster_helper/data/map_graph.json. Kept:
- map id -> name for registered maps (numeric ids; ``asset:`` nodes are skipped),
- ``region_portal`` links (walk into ``bounds``),
- ``door_portal`` links (walk onto ``position``).
NPC teleports, arrival hints and unresolved records are left out (travel does
not talk to NPCs). Re-run after the client or trickster-db changes.
"""

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "trickster_helper" / "data" / "map_graph.json"


def trim(graph):
    maps = {key: node["name"] for key, node in graph["nodes"].items() if key.isdigit() and node.get("name")}
    links = {}
    for source, edges in graph["adjacency"].items():
        if source not in maps:
            continue
        out = []
        for edge in edges:
            target = edge.get("to")
            if target not in maps or target == source:
                continue
            if edge["kind"] == "region_portal" and edge.get("bounds"):
                out.append(
                    dict(to=int(target), kind="region", bounds=edge["bounds"], layer=edge.get("layer", 0))
                )
            elif edge["kind"] == "door_portal" and edge.get("position"):
                out.append(
                    dict(to=int(target), kind="door", position=edge["position"], layer=edge.get("layer", 0))
                )
        if out:
            links[source] = out
    return {
        "source": "trickster-db trickster-map-graph.json (client MD3/LYR portals)",
        "maps": maps,
        "links": links,
    }


def main(path):
    graph = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    data = trim(graph)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    count = sum(len(v) for v in data["links"].values())
    print(f"{len(data['maps'])} maps, {count} links -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1])
