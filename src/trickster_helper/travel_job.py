"""Travel requests from the app or MCP: walk to another map, or to an NPC.

Runs inside the engine loop like the inventory job, one step per tick, and
stops hunting/drilling first. The route comes from the portal graph
(navigation/world.py). Each map is crossed by A* over the collision grid with
every other portal blocked, then the character walks into the next portal.
The map number in memory tells whether the portal led where the graph said,
and the route is planned again from wherever the character landed.

An NPC target is looked up on the current map first (``map_info``), then
in every map's NPC list (``npc_maps``). On the NPC's map the character stops
next to its minimap dot, never on it (a click on an NPC opens its dialog).

Only ordinary ground clicks are sent, through the engine's click guard:
never on an NPC/pet/player, never into a portal other than the next one.
Clicks stay off the fixed HUD (``travel_point``). At a map edge the camera
stops, so part of a portal can sit under the chat window: the part that can
be clicked is preferred, and a portal that stays hidden ends the trip with
that reason instead of a vague "blocked".
``status`` is served as ``GET /jobs/<id>``.
"""

import math
import struct
import time

from trickster_helper.hunt.control import MovementLatch
from trickster_helper.logs import log
from trickster_helper.navigation.geometry import clear_of_actors, line_clear, travel_point
from trickster_helper.navigation.terrain import Terrain
from trickster_helper.navigation.world import matches, world_graph

READ_ERRORS = (OSError, ValueError, RuntimeError, struct.error)


__all__ = ["TravelJob", "travel_point"]


def tiles_of(rect, width, height):
    left, top, right, bottom = rect[:4]
    for y in range(max(0, top // 16), min(height, bottom // 16 + 1)):
        for x in range(max(0, left // 16), min(width, right // 16 + 1)):
            yield x, y


def center(tile):
    return (tile[0] * 16 + 8, tile[1] * 16 + 8)


def overlaps(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def travel_terrain(raw, others, position):
    """The collision grid with every tile touched by another portal made solid."""
    cells = bytearray(raw.cells)
    for region in others:
        for x, y in tiles_of(region, raw.width, raw.height):
            cells[y * raw.width + x] = 1
    return Terrain(raw.width, raw.height, bytes(cells), position)


class TravelJob:
    ARRIVE = 56  # px from an NPC that counts as arrived (when the floor reaches that close)
    NPC_FLOOR = 160  # px: an NPC farther than this from any walkable tile cannot be approached
    REACH = 260  # px: farthest waypoint of one click
    REPLAN = 1.5  # s between path refreshes
    STUCK = 2.5  # s without moving 8 px before the path is planned again
    MAX_STUCK = 4
    LOAD_TIMEOUT = 20  # s for a new map to become readable
    MAP_TIMEOUT = 150  # s to cross one map
    NAMES_TIMEOUT = 20  # s to wait for the background NPC name scan
    BLOCKERS_EVERY = 0.5
    WINDOWS_EVERY = 0.5  # s between inventory window reads
    WINDOW_PAD = 12  # px kept clear around an open window

    def __init__(self, engine, job_id, *, map_query=None, npc_query=None, graph=None):
        self.engine = engine
        self.graph = graph or world_graph()
        self.map_query = map_query
        self.npc_query = npc_query
        self.resolved = False
        self.goal_map = None
        self.npc = None
        self.npc_point = None
        self.arrive = self.ARRIVE
        self.route = []
        self.map_now = None
        self.terrain = None
        self.portal = None
        self.goals = set()
        self.failed_goals = set()  # goal tiles where the character got stuck on this map
        self.hidden = False  # the path continues but every tile ahead is under the HUD
        self.load_since = 0
        self.map_deadline = 0
        self.names_since = 0
        self.path = []
        self.path_at = 0
        self.latch = MovementLatch()
        self.moved = (None, 0)
        self.stuck = 0
        self.blockers_at = 0
        self.windows = []  # open game windows (screen rects) clicks must avoid
        self.windows_at = 0
        self.saved_drill_map = None
        self.began = time.monotonic()  # physical game input after this cancels the trip
        self.status = dict(
            id=job_id,
            kind="travel",
            state="running",
            stage="경로 계산 중",
            target=map_query or npc_query,
            route=[],
            hops=0,
            started=time.time(),
        )

    @property
    def active(self):
        return self.status["state"] == "running"

    # -- lifecycle ------------------------------------------------------------

    def start(self, state, now):
        e = self.engine
        e.mouse.button(False)
        # Travel walks into portals on purpose: the drill map's portal margin
        # check is off, and the click guard avoids every portal but the next one.
        self.saved_drill_map = e.mouse.drill_map
        e.mouse.drill_map = None
        e.travel_portals = ()
        self.names_since = now
        e.trace("travel_job", stage="start", target_map=self.map_query, target_npc=self.npc_query)
        self.resolve(state, now)

    def cancel(self, reason):
        self.finish(reason)

    def finish(self, reason=None, *, done=False, candidates=None):
        if not self.active:
            return
        e = self.engine
        e.mouse.drill_map = self.saved_drill_map
        e.travel_portals = None
        self.status.update(state="done" if done else "failed", stage="도착" if done else "중단")
        if reason:
            self.status["reason"] = reason
        if candidates is not None:
            self.status["candidates"] = candidates
        if self.map_now is not None:
            try:
                self.status["map_name"] = e.game.map_name(self.map_now)
            except READ_ERRORS:
                pass
        self.status["finished"] = time.time()
        log.info("이동 %s: %s · %s", self.status["state"], self.status.get("target"), reason or "")

    # -- target -----------------------------------------------------------------

    def resolve(self, state, now):
        """Choose the goal map (and NPC). False while still waiting or failed."""
        index = state["map_index"]
        if self.map_query:
            goal, candidates = self.graph.find_map(self.map_query)
            if goal is None:
                reason = "이름이 비슷한 맵이 여러 개입니다" if candidates else "맵을 찾지 못했습니다"
                self.finish(f"{reason}: {self.map_query}", candidates=candidates)
                return False
            self.goal_map = goal
            self.status["target"] = self.graph.names[goal]
        else:
            names = self.engine.character_names
            if names is None:
                if now - self.names_since > self.NAMES_TIMEOUT:
                    self.finish("NPC 이름 목록을 아직 읽지 못했습니다. 잠시 후 다시 요청하세요.")
                else:
                    self.status["stage"] = "NPC 이름 목록 읽는 중"
                return False
            if not self.find_npc(index, self.npc_dots(state, names), names):
                return False
        route = self.graph.route(index, self.goal_map)
        if route is None:
            self.finish(f"{self.status['target']}까지 걸어서 가는 길을 찾지 못했습니다")
            return False
        self.set_route(route)
        self.resolved = True
        return True

    def npc_dots(self, state, names):
        try:
            return self.engine.game.map_info(state, names)["npcs"]
        except READ_ERRORS:
            return []

    def find_npc(self, index, here, names):
        query = self.npc_query
        local = matches(query, sorted({n["name"] for n in here if n.get("name")}))
        if len(local) == 1:
            self.goal_map, self.npc = index, local[0]
        elif local:
            self.finish(f"이름이 비슷한 NPC가 여러 명입니다: {query}", candidates=local[:10])
            return False
        else:
            try:
                maps = self.engine.game.npc_maps(names)
            except READ_ERRORS as exc:
                self.finish(f"NPC 목록을 읽지 못했습니다 · {exc}")
                return False
            found = matches(query, sorted({n for listed in maps.values() for n in listed}))
            if not found:
                self.finish(f"NPC를 찾지 못했습니다: {query}", candidates=[])
                return False
            if len(found) > 1:
                self.finish(f"이름이 비슷한 NPC가 여러 명입니다: {query}", candidates=found[:10])
                return False
            options = []
            for m, listed in maps.items():
                route = self.graph.route(index, m) if found[0] in listed else None
                if route is not None:
                    options.append((len(route), m))
            if not options:
                places = ", ".join(
                    self.graph.names.get(m, str(m)) for m, ls in maps.items() if found[0] in ls
                )
                self.finish(f"{found[0]}이(가) 있는 맵({places})으로 가는 길을 찾지 못했습니다")
                return False
            self.goal_map, self.npc = min(options)[1], found[0]
        self.status["target"] = self.npc
        self.status["destination"] = self.graph.names.get(self.goal_map)
        return True

    def set_route(self, route):
        self.route = list(route)
        self.status["route"] = [self.graph.names.get(link["to"], str(link["to"])) for link in route]
        self.status["hops"] = 0

    # -- per tick ---------------------------------------------------------------

    def tick(self, state, now):
        if not self.active:
            return
        if not self.resolved and not self.resolve(state, now):
            return
        index = state["map_index"]
        if index != self.map_now:
            if not self.enter_map(index, now):
                return
        if index == self.goal_map and self.npc is None:
            self.finish(done=True)
            return
        if now > self.map_deadline:
            self.finish("시간 안에 이 맵을 지나가지 못했습니다")
            return
        if self.terrain is None:
            self.load(state, now)
            return
        if index == self.goal_map:
            if math.dist(state["position"], self.npc_point) <= self.arrive:
                self.finish(done=True)
                return
        self.walk(state, now)

    def enter_map(self, index, now):
        if self.map_now is not None:
            expected = self.route[0]["to"] if self.route else None
            if index == expected:
                self.route.pop(0)
                self.status["hops"] += 1
            elif index == self.goal_map:
                self.route = []
            else:
                route = self.graph.route(index, self.goal_map)
                if route is None:
                    self.finish(
                        f"예상과 다른 맵({self.engine.game.map_name(index)})에 왔고, 여기서 가는 길이 없습니다"
                    )
                    return False
                log.info("이동: 예상과 다른 맵 %s · 경로 다시 계산", index)
                self.set_route(route)
        self.map_now = index
        self.terrain = None
        self.path = []
        self.failed_goals = set()
        self.stuck = 0
        self.load_since = now
        self.map_deadline = now + self.MAP_TIMEOUT
        self.status["stage"] = "맵 불러오는 중"
        return True

    def load(self, state, now):
        game = self.engine.game
        try:
            raw = game.terrain(state)
            regions = tuple(game.portal_regions(state))
        except READ_ERRORS as exc:
            if now - self.load_since > self.LOAD_TIMEOUT:
                self.finish(f"맵을 읽지 못했습니다 · {exc}")
            return
        target = None
        if self.route:
            link = self.route[0]
            if link["kind"] == "region":
                wanted = tuple(link["bounds"])
                live = [r for r in regions if r[4] == link["to"]]
                target = next(
                    (r for r in live if overlaps(r, wanted)), live[0] if live else (*wanted, link["to"])
                )
            else:
                x, y = link["position"]
                target = (x - 16, y - 16, x + 16, y + 16, link["to"])
        others = tuple(r for r in regions if target is None or not overlaps(r, target))
        try:
            terrain = travel_terrain(raw, others, state["position"])
        except READ_ERRORS as exc:
            self.finish(f"이 맵에서 걸을 수 있는 곳을 찾지 못했습니다 · {exc}")
            return
        self.engine.travel_portals = others
        self.portal = target
        if target is not None:
            # Tiles whose centre lies inside the trigger: walking onto them
            # puts the character's feet inside the region.
            touched = [t for t in tiles_of(target, terrain.width, terrain.height) if t in terrain.reachable]
            goals = {t for t in touched if self.near_rect(center(t), target, 0)} or set(touched)
            if not goals:
                goals = {t for t in terrain.reachable if self.near_rect(center(t), target, 48)}
            if not goals:
                self.finish("다음 포탈까지 걸어서 가는 길이 없습니다")
                return
            name = self.graph.names.get(target[4], str(target[4]))
            total = self.status["hops"] + len(self.route)
            self.status["stage"] = f"{name} 포탈로 이동 중 ({self.status['hops'] + 1}/{total})"
        else:
            goals = self.npc_goals(state, terrain)
            if goals is None:
                return
            self.status["stage"] = f"{self.npc}에게 이동 중"
        self.goals = goals
        self.terrain = terrain

    @staticmethod
    def near_rect(point, rect, margin):
        return (
            rect[0] - margin <= point[0] <= rect[2] + margin
            and rect[1] - margin <= point[1] <= rect[3] + margin
        )

    def npc_goals(self, state, terrain):
        dots = [
            n for n in self.npc_dots(state, self.engine.character_names or {}) if n.get("name") == self.npc
        ]
        if not dots:
            self.finish(f"이 맵에서 {self.npc}의 위치를 찾지 못했습니다")
            return None
        self.npc_point = min(
            (tuple(n["position"]) for n in dots), key=lambda p: math.dist(p, state["position"])
        )
        # Stand beside the NPC, never on it. An NPC behind a counter (소피아 in
        # 아쿠아리스 여관) is approached as close as the floor allows.
        distance = {t: math.dist(center(t), self.npc_point) for t in terrain.reachable}
        nearest = min((d for d in distance.values() if d >= 16), default=None)
        if nearest is None or nearest > self.NPC_FLOOR:
            self.finish(f"{self.npc} 옆으로 걸어갈 수 있는 자리가 없습니다")
            return None
        limit = max(self.ARRIVE - 8, nearest + 16)
        self.arrive = limit + 8
        return {t for t, d in distance.items() if 16 <= d <= limit}

    # -- walking ----------------------------------------------------------------

    def snap(self, position):
        tile = (position[0] // 16, position[1] // 16)
        if tile in self.terrain.reachable:
            return tile
        near = [
            (tile[0] + dx, tile[1] + dy)
            for dx in range(-2, 3)
            for dy in range(-2, 3)
            if (tile[0] + dx, tile[1] + dy) in self.terrain.reachable
        ]
        return min(near, key=lambda t: math.dist(center(t), position), default=None)

    def plan(self, start, state):
        """A path to the nearest goal tile, preferring tiles that can be clicked now
        and skipping tiles where the character already got stuck."""
        goals = [g for g in self.goals if g not in self.failed_goals] or list(self.goals)
        order = sorted(goals, key=lambda t: (not self.on_screen(center(t), state), math.dist(t, start)))
        for goal in order[:6]:
            path = self.terrain.path(start, goal)
            if path:
                return path
        return []

    def read_windows(self, state):
        """Screen rects of open game windows: a ground click there would hit the window
        (an open inventory would pick up an item). Unreadable counts as covering all."""
        try:
            inv = self.engine.game.inventory(state["root"])
        except READ_ERRORS:
            rw, rh = state["render"]
            return [(0, 0, rw, rh)]
        if not inv["open"]:
            return []
        x, y, w, h = inv["rect"]
        pad = self.WINDOW_PAD
        return [(x - pad, y - pad, x + w + pad, y + h + pad)]

    def on_screen(self, point, state):
        cx, cy = state["camera"]
        x, y = point[0] - cx, point[1] - cy
        return travel_point(x, y, *state["render"]) and not any(
            left <= x <= right and top <= y <= bottom for left, top, right, bottom in self.windows
        )

    def waypoint(self, state, start):
        px, py = state["position"]
        best = None
        for tile in self.path:
            point = center(tile)
            if (
                math.dist(point, (px, py)) <= self.REACH
                and self.on_screen(point, state)
                and clear_of_actors(point, self.engine.blockers)
                and line_clear(self.terrain, start, tile)
            ):
                best = point
        return best

    def walk(self, state, now):
        position = state["position"]
        if now >= self.blockers_at:
            try:
                self.engine.refresh_blockers(state)
            except READ_ERRORS:
                pass
            self.blockers_at = now + self.BLOCKERS_EVERY
        if now >= self.windows_at:
            self.windows = self.read_windows(state)
            self.windows_at = now + self.WINDOWS_EVERY
        last, since = self.moved
        if last is None or math.dist(last, position) > 8:
            self.moved = (position, now)
        elif now - since > self.STUCK:
            self.stuck += 1
            if self.path:
                # Try another part of the portal (or another spot beside the NPC).
                end = self.path[-1]
                self.failed_goals |= {g for g in self.goals if math.dist(g, end) <= 3}
            self.engine.trace(
                "travel_job",
                stage="stuck",
                camera=state.get("camera"),
                path_end=center(self.path[-1]) if self.path else None,
                hidden=self.hidden,
                stuck=self.stuck,
            )
            self.path = []
            self.moved = (position, now)
            if self.stuck > self.MAX_STUCK:
                if self.hidden:
                    self.finish(
                        "가야 할 곳이 게임 HUD(채팅창·퀵슬롯 등)에 가려져 클릭할 수 없습니다. "
                        "캐릭터를 조금 옮기거나 창을 치운 뒤 다시 요청하세요"
                    )
                else:
                    self.finish("길이 막혀 더 갈 수 없습니다")
                return
        start = self.snap(position)
        if start is None:
            return
        if not self.path or now >= self.path_at:
            self.path = self.plan(start, state)
            self.path_at = now + self.REPLAN
        point = self.waypoint(state, start)
        # Hidden: the path goes on, but nothing past the character's own spot can be clicked.
        self.hidden = bool(
            len(self.path) > 1
            and not self.on_screen(center(self.path[-1]), state)
            and (point is None or math.dist(point, position) <= 24)
        )
        if point is not None and self.latch.should_send(point, position, now):
            self.engine.mouse.click(point, state, travel=True)
