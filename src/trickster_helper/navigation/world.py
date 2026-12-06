"""Map-to-map routes from the portal graph (data/map_graph.json, from trickster-db).

Map ids are the client's map numbers (``state["map_index"]``). Verified
2026-12-06: the six portal regions of 아쿠아리스 (43) match the live
``Game.portal_regions`` to the pixel. Regenerate with tools/import_trickster_db.py.
"""

import heapq
import json
from functools import lru_cache
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[1] / "data" / "map_graph.json"
LAYER_COST = 3  # a portal on another layer of the map: the grid may not reach it


def normalized(text):
    return "".join(str(text).split()).lower()


def matches(query, names):
    """Names equal to ``query`` (spaces and case ignored), else those containing it."""
    key = normalized(query)
    if not key:
        return []
    exact = [n for n in names if normalized(n) == key]
    return exact or [n for n in names if key in normalized(n)]


class WorldGraph:
    def __init__(self, data):
        self.names = {int(k): v for k, v in data["maps"].items()}
        self.links = {int(k): v for k, v in data["links"].items()}

    @classmethod
    def load(cls, path=GRAPH):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def find_map(self, query):
        """(map id, candidate names): the id when exactly one map name matches."""
        hits = matches(query, sorted(set(self.names.values())))
        ids = sorted(i for i, name in self.names.items() if name in hits)
        if len(hits) == 1 and len(ids) == 1:
            return ids[0], hits
        return None, hits[:10]

    def route(self, start, goal):
        """Links to follow from ``start`` to ``goal`` (fewest portals), or None."""
        if start == goal:
            return []
        best = {start: 0}
        back = {}
        queue = [(0, start)]
        while queue:
            cost, node = heapq.heappop(queue)
            if node == goal:
                out = []
                while node != start:
                    node, link = back[node]
                    out.append(link)
                return out[::-1]
            if cost > best.get(node, 1e9):
                continue
            for link in self.links.get(node, ()):
                step = cost + 1 + (LAYER_COST if link.get("layer") else 0)
                if step < best.get(link["to"], 1e9):
                    best[link["to"]] = step
                    back[link["to"]] = (node, link)
                    heapq.heappush(queue, (step, link["to"]))
        return None


@lru_cache(maxsize=1)
def world_graph():
    return WorldGraph.load()
