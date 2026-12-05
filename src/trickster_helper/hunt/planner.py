"""Collision-aware, bounded-lookahead hunting routes. No game input."""

import heapq
import math

from trickster_helper.navigation.geometry import sight_clear


def identity(m):
    return (m["actor"], m["id"])


def alive(m):
    return m["hp"] > 0 and m["phase"] >= 0 and m.get("targetable", True)


class HuntPlanner:
    def __init__(self, terrain):
        self.terrain = terrain
        self.visited = 0
        self.route = []
        self.path = []
        self.cost = 0

    def snap(self, point):
        node = (point[0] // 16, point[1] // 16)
        if node in self.terrain.reachable:
            return node
        around = [
            (node[0] + dx, node[1] + dy)
            for dx in range(-2, 3)
            for dy in range(-2, 3)
            if (node[0] + dx, node[1] + dy) in self.terrain.reachable
        ]
        return min(around, key=lambda n: math.dist((n[0] * 16 + 8, n[1] * 16 + 8), point)) if around else None

    def stand(self, point, reach=3):
        """Walkable tile to approach ``point`` from, with nothing solid in between.

        A monster's own tile is often not walkable (edges, props). The nearest
        walkable tile may then be behind a thin wall; walking there means a
        detour and still no line of attack. Only tiles that can see the target
        count; ``None`` means the target cannot be reached for an attack.
        """
        target = (int(point[0]) // 16, int(point[1]) // 16)
        if target in self.terrain.reachable:
            return target
        best = None
        for dx in range(-reach, reach + 1):
            for dy in range(-reach, reach + 1):
                node = (target[0] + dx, target[1] + dy)
                if node not in self.terrain.reachable or not sight_clear(self.terrain, node, target):
                    continue
                distance = math.dist((node[0] * 16 + 8, node[1] * 16 + 8), point)
                if best is None or distance < best[0]:
                    best = (distance, node)
        return best[1] if best else None

    def distances(self, start, goals, first=False, local_first=False):
        goals = set(goals)
        found = {}
        cost = {start: 0}
        parents = {}
        heap = [(0, start)]
        closed = set()
        while heap and goals:
            g, node = heapq.heappop(heap)
            if local_first and g * 1.6 > 128 and found:
                break
            if node in closed:
                continue
            closed.add(node)
            if node in goals:
                path = [node]
                cur = node
                while cur != start:
                    cur = parents[cur]
                    path.append(cur)
                found[node] = (g * 1.6, path[::-1])
                goals.remove(node)
                if g * 1.6 > 128:
                    local_first = False
                if first:
                    break
            for nxt in self.terrain.neighbors(node):
                if nxt not in self.terrain.reachable:
                    continue
                ng = g + (14 if node[0] != nxt[0] and node[1] != nxt[1] else 10)
                if ng < cost.get(nxt, 10**15):
                    cost[nxt] = ng
                    parents[nxt] = node
                    heapq.heappush(heap, (ng, nxt))
        self.visited += len(closed)
        return found

    def choose(self, position, mobs, blacklist, now, max_hp=0, prefer_weak=True, opening_radius=0):
        self.visited = 0
        self.route = []
        self.path = []
        start = self.snap(position)
        if start is None:
            return None
        candidates = []
        for mob in mobs:
            if not alive(mob) or blacklist.get(identity(mob), 0) > now:
                continue
            if max_hp and mob["max_hp"] > max_hp:
                continue
            node = self.stand(mob["position"])
            if node is not None:
                candidates.append((mob, node))
        paths = self.distances(start, [n for _, n in candidates], local_first=True)
        reachable = [(m, n) for m, n in candidates if n in paths]
        if not reachable:
            return None
        # Actual path length is dominant. A small lookahead prefers an approach
        # with another nearby target rather than a dead-end detour.
        nearby = [(m, n) for m, n in reachable if paths[n][0] <= 128]
        immediate = [(m, n) for m, n in nearby if math.dist(position, m["position"]) <= opening_radius]
        pool = immediate or nearby or reachable
        hp_weight = 0.004 if nearby else (0.04 if prefer_weak else 0.003)
        shortlist = sorted(pool, key=lambda mn: paths[mn[1]][0] + mn[0]["hp"] * hp_weight)[:3]
        scores = []
        for mob, node in shortlist:
            others = {n for other, n in reachable if identity(other) != identity(mob)}
            next_path = self.distances(node, others, first=True) if others else {}
            onward = min((p[0] for p in next_path.values()), default=0)
            score = (
                paths[node][0]
                + (min(onward, 80) * 0.08 if nearby else onward * 0.18)
                + min(mob["hp"] * hp_weight, 24 if nearby else float("inf"))
            )
            if opening_radius and not immediate:
                neighbors = sum(
                    math.dist(other["position"], mob["position"]) <= opening_radius for other, _ in pool
                )
                score /= min(3, neighbors)
            scores.append((score, mob["id"], mob, node))
        _, _, target, node = min(scores, key=lambda row: (row[0], row[1]))
        self.cost, self.path = paths[node]
        self.route = [target.copy()]
        remaining = [(m, n) for m, n in reachable if identity(m) != identity(target)]
        while remaining and len(self.route) < 6:
            nearest = self.distances(node, [n for _, n in remaining], first=True)
            if not nearest:
                break
            node = next(iter(nearest))
            mob = next(m for m, n in remaining if n == node)
            self.route.append(mob.copy())
            remaining = [(m, n) for m, n in remaining if identity(m) != identity(mob)]
        return target.copy()
