"""Walkable collision grid, sweep routes and A* paths."""

import heapq
import math
from collections import deque

from trickster_helper.navigation.geometry import line_clear
from trickster_helper.navigation.portal_escape import exit_waypoint

DIRECTIONS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


class Terrain:
    def __init__(self, width, height, cells, position):
        self.width = width
        self.height = height
        self.cells = cells
        self.portals = ()
        origin = (position[0] // 16, position[1] // 16)
        if not self.walkable(origin):
            if 0 <= origin[0] < width and 0 <= origin[1] < height:
                adjacent = next(self.neighbors(origin), None)
                if adjacent is None:
                    floor = ((i % width, i // width) for i, flag in enumerate(cells) if flag == 0)
                    adjacent = min(
                        floor, key=lambda p: (p[0] - origin[0]) ** 2 + (p[1] - origin[1]) ** 2, default=None
                    )
                origin = adjacent
            if origin is None or not self.walkable(origin):
                raise RuntimeError("현재 위치 주변의 이동 가능한 지형을 기다리는 중")
        self.reachable = {origin}
        todo = deque([origin])
        while todo:
            node = todo.popleft()
            for nxt in self.neighbors(node):
                if nxt not in self.reachable:
                    self.reachable.add(nxt)
                    todo.append(nxt)

    def walkable(self, node):
        x, y = node
        return 0 <= x < self.width and 0 <= y < self.height and self.cells[y * self.width + x] == 0

    def avoiding_portals(self, regions, position):
        if not regions:
            return self
        cells = bytearray(self.cells)
        # Include each tile touched by the trigger and two approach tiles.
        for left, top, right, bottom, _ in regions:
            x0 = max(0, (left - 32) // 16)
            x1 = min(self.width, (right + 32) // 16 + 1)
            if x1 <= x0:
                continue
            for y in range(max(0, (top - 32) // 16), min(self.height, (bottom + 32) // 16 + 1)):
                cells[y * self.width + x0 : y * self.width + x1] = bytes([1]) * (x1 - x0)
        start = tuple(v // 16 for v in position)
        if cells[start[1] * self.width + start[0]]:
            if self.walkable(start):
                seed = exit_waypoint(self, regions, position, lambda p: not cells[p[1] * self.width + p[0]])
            else:
                options = (p for p in self.reachable if not cells[p[1] * self.width + p[0]])
                seed = min(options, key=lambda p: math.dist(start, p), default=None)
            if seed is None:
                raise ValueError("이 맵에는 포탈을 피해 드릴할 지점이 없습니다.")
            position = (seed[0] * 16 + 8, seed[1] * 16 + 8)
        result = Terrain(self.width, self.height, cells, position)
        result.portals = regions
        result.raw = self
        return result

    def in_portal_margin(self, position):
        tile = tuple(v // 16 for v in position)
        return bool(self.portals and self.raw.walkable(tile) and not self.walkable(tile))

    def drill_segment_clear(self, start, point):
        return not self.portals or line_clear(
            self, tuple(v // 16 for v in start), tuple(v // 16 for v in point)
        )

    def neighbors(self, node):
        x, y = node
        for dx, dy in [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]:
            nxt = (x + dx, y + dy)
            if self.walkable(nxt) and (
                not dx or not dy or (self.walkable((x + dx, y)) and self.walkable((x, y + dy)))
            ):
                yield nxt

    def route(self, spacing, position):
        stride = max(1, round(spacing / 16))
        points = []
        for y in range(0, self.height, stride):
            xs = (
                range(0, self.width, stride)
                if (y // stride) % 2 == 0
                else range((self.width - 1) // stride * stride, -1, -stride)
            )
            for x in xs:
                if (x, y) in self.reachable:
                    points.append((x, y))
        if not points:
            points = [min(self.reachable, key=lambda p: math.dist((p[0] * 16 + 8, p[1] * 16 + 8), position))]
        nearest = min(
            range(len(points)),
            key=lambda i: (
                (points[i][0] * 16 + 8 - position[0]) ** 2 + (points[i][1] * 16 + 8 - position[1]) ** 2
            ),
        )
        return points[nearest:] + points[:nearest]

    def snap(self, position, radius=2):
        """The reachable tile under ``position``, else the nearest within ``radius`` tiles."""
        tile = (position[0] // 16, position[1] // 16)
        if tile in self.reachable:
            return tile
        near = [
            (tile[0] + dx, tile[1] + dy)
            for dx in range(-radius, radius + 1)
            for dy in range(-radius, radius + 1)
            if (tile[0] + dx, tile[1] + dy) in self.reachable
        ]
        return min(near, key=lambda t: math.dist((t[0] * 16 + 8, t[1] * 16 + 8), position), default=None)

    def distances(self, start, limit=None):
        """Walking steps from ``start`` to every reachable tile (up to ``limit`` steps).

        Same moves as ``neighbors`` (no diagonal corner cutting), written over
        the raw cells because a whole large map is searched at once.
        """
        if start not in self.reachable:
            return {}
        width, height, cells = self.width, self.height, self.cells
        steps = {start: 0}
        frontier = [start]
        n = 0
        while frontier and (limit is None or n < limit):
            n += 1
            ahead = []
            for x, y in frontier:
                for dx, dy in DIRECTIONS:
                    nx, ny = x + dx, y + dy
                    if not (0 <= nx < width and 0 <= ny < height) or cells[ny * width + nx]:
                        continue
                    if dx and dy and (cells[y * width + nx] or cells[ny * width + x]):
                        continue
                    if (nx, ny) not in steps:
                        steps[nx, ny] = n
                        ahead.append((nx, ny))
            frontier = ahead
        return steps

    def path(self, start, goal):
        if start not in self.reachable or goal not in self.reachable:
            return []
        frontier = [(0, 0, start)]
        cost = {start: 0}
        parent = {}
        closed = set()
        while frontier:
            _, g, node = heapq.heappop(frontier)
            if node in closed:
                continue
            closed.add(node)
            if node == goal:
                out = [node]
                while node != start:
                    node = parent[node]
                    out.append(node)
                return out[::-1]
            for nxt in self.neighbors(node):
                ng = g + (14 if nxt[0] != node[0] and nxt[1] != node[1] else 10)
                if ng < cost.get(nxt, 10**12):
                    cost[nxt] = ng
                    parent[nxt] = node
                    dx, dy = abs(nxt[0] - goal[0]), abs(nxt[1] - goal[1])
                    heapq.heappush(frontier, (ng + 10 * max(dx, dy) + 4 * min(dx, dy), ng, nxt))
        return []
