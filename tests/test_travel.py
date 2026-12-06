"""Travel: map-to-map routes (portal graph) and the travel job that walks them."""

import math
import queue
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import trickster_helper.engine as macro
from trickster_helper.navigation.geometry import safe_point
from trickster_helper.navigation.terrain import Terrain
from trickster_helper.navigation.world import WorldGraph, world_graph
from trickster_helper.travel_job import TravelJob, travel_point
from trickster_helper.win32 import input as win_input

TOWN, FIELD, SHOP = 1, 2, 3
TO_FIELD = (400, 32, 448, 80)  # town -> field
TO_SHOP = (400, 250, 440, 290)  # town -> shop (must not be entered on the way)
GRAPH_DATA = dict(
    maps={"1": "고스트블루 타운 - 아쿠아리스", "2": "고스트블루 필드1 - 북부", "3": "아쿠아리스 상점"},
)
GRAPH = WorldGraph(
    dict(
        maps=GRAPH_DATA["maps"],
        links={
            "1": [
                dict(to=2, kind="region", bounds=list(TO_FIELD), layer=0),
                dict(to=3, kind="region", bounds=list(TO_SHOP), layer=0),
            ],
            "2": [dict(to=1, kind="region", bounds=[0, 0, 16, 16], layer=0)],
            "3": [dict(to=2, kind="region", bounds=[200, 200, 240, 240], layer=0)],
        },
    )
)


def town_cells():
    """30x20 tiles, open except a wall at x=10 for y 0..14 (the path goes around it)."""
    cells = bytearray(30 * 20)
    for y in range(15):
        cells[y * 30 + 10] = 1
    return bytes(cells)


class FakeWorld:
    """The game as the travel job sees it: maps, portals, NPC dots, instant walking."""

    def __init__(self, map_index=TOWN, position=(80, 120)):
        self.map_index = map_index
        self.position = position
        self.frozen = False  # clicks do nothing (a stuck character)
        self.clicks = []
        self.maps = {
            TOWN: dict(cells=town_cells(), size=(30, 20), portals=[(*TO_FIELD, FIELD), (*TO_SHOP, SHOP)]),
            FIELD: dict(cells=bytes(20 * 20), size=(20, 20), portals=[(0, 0, 16, 16, TOWN)]),
            SHOP: dict(cells=bytes(20 * 20), size=(20, 20), portals=[(200, 200, 240, 240, FIELD)]),
        }
        self.arrivals = {FIELD: (100, 100), SHOP: (60, 60), TOWN: (80, 120)}
        self.camera = None  # fixed camera (a small map clamps it at the edge); None: centred
        self.inventory_rect = None  # an open inventory window (render px), or None
        self.npcs = {
            FIELD: [dict(spot=9, name="돈 주반니", template=1001, position=(250, 150), source="map")]
        }

    # -- the game ------------------------------------------------------------

    def state(self):
        x, y = self.position
        return dict(
            world=self.map_index * 100,
            map_index=self.map_index,
            root=1,
            position=self.position,
            camera=self.camera or (x - 512, y - 384),
            render=(1024, 768),
        )

    def terrain(self, state):
        m = self.maps[state["map_index"]]
        return Terrain(*m["size"], m["cells"], state["position"])

    def portal_regions(self, state):
        return tuple(sorted(self.maps[state["map_index"]]["portals"]))

    def map_info(self, state, names, previous=None):
        return dict(map=state["map_index"], npcs=list(self.npcs.get(state["map_index"], [])), portals=[])

    def npc_maps(self, names):
        return {m: [n["name"] for n in npcs] for m, npcs in self.npcs.items()}

    def map_name(self, index):
        return GRAPH.names.get(index)

    def other_actors(self, state):
        return []

    def inventory(self, root):
        rect = self.inventory_rect
        return dict(open=rect is not None, rect=rect or (0, 0, 0, 0), grid=None, slots=[])

    # -- the mouse -----------------------------------------------------------

    def click(self, point, state, *, travel=False):
        assert travel, "travel clicks go through the travel click area"
        x, y = point[0] - state["camera"][0], point[1] - state["camera"][1]
        assert travel_point(x, y, *state["render"]), (point, state["camera"])
        self.clicks.append((self.map_index, tuple(point)))
        if self.frozen:
            return True
        self.position = tuple(int(v) for v in point)
        for left, top, right, bottom, dest in self.maps[self.map_index]["portals"]:
            if left <= point[0] <= right and top <= point[1] <= bottom:
                self.map_index = dest
                self.position = self.arrivals[dest]
        return True


def engine_for(world):
    engine = SimpleNamespace(
        game=world,
        mouse=SimpleNamespace(
            click=world.click, foreground=lambda: True, drill_map="drill map", button=lambda d: None
        ),
        blockers=[],
        players=[],
        character_names={1001: "돈 주반니"},
        map_info=None,
        travel_portals=None,
        notes=[],
    )
    engine.refresh_blockers = lambda state: None
    engine.trace = lambda *a, **k: None
    engine.notify = engine.notes.append
    return engine


def run(job, world, seconds=120, step=0.25):
    now = 0.0
    job.start(world.state(), now)
    while job.active and now < seconds:
        now += step
        job.tick(world.state(), now)
    return job.status


class WorldGraphTests(unittest.TestCase):
    def test_find_map_by_exact_or_partial_name(self):
        self.assertEqual(GRAPH.find_map("고스트블루필드1-북부")[0], FIELD)
        self.assertEqual(GRAPH.find_map("상점")[0], SHOP)
        index, candidates = GRAPH.find_map("고스트블루")
        self.assertIsNone(index)
        self.assertEqual(len(candidates), 2)
        self.assertEqual(GRAPH.find_map("없는 맵"), (None, []))

    def test_route_takes_the_fewest_portals_and_none_when_unreachable(self):
        self.assertEqual([link["to"] for link in GRAPH.route(SHOP, TOWN)], [FIELD, TOWN])
        self.assertEqual(GRAPH.route(TOWN, TOWN), [])
        self.assertIsNone(GRAPH.route(TOWN, 99))

    def test_the_bundled_graph_routes_from_aquaris_to_megalopolis(self):
        graph = world_graph()
        self.assertEqual(graph.names[43], "고스트블루 타운 - 아쿠아리스")
        route = graph.route(43, graph.find_map("메갈로폴리스 광장")[0])
        self.assertEqual(route[0]["to"], 32)  # 수중무덤, through the portal at (2523, 189)
        self.assertEqual(route[0]["bounds"], [2523, 189, 2675, 300])
        self.assertEqual(route[-1]["to"], 1)


class TravelJobTests(unittest.TestCase):
    def job(self, world, **target):
        return TravelJob(engine_for(world), "t1", graph=GRAPH, **target)

    def test_go_to_map_walks_around_the_wall_into_the_right_portal(self):
        world = FakeWorld()
        status = run(self.job(world, map_query="북부"), world)
        self.assertEqual(status["state"], "done", status)
        self.assertEqual(world.map_index, FIELD)
        self.assertEqual(status["route"], ["고스트블루 필드1 - 북부"])
        town_clicks = [p for m, p in world.clicks if m == TOWN]
        self.assertGreater(len(town_clicks), 1)  # around the wall, not one straight click
        for x, y in town_clicks:
            self.assertFalse(TO_SHOP[0] <= x <= TO_SHOP[2] and TO_SHOP[1] <= y <= TO_SHOP[3])

    def test_go_to_npc_on_another_map_stands_next_to_it(self):
        world = FakeWorld()
        status = run(self.job(world, npc_query="주반니"), world)
        self.assertEqual(status["state"], "done", status)
        self.assertEqual(world.map_index, FIELD)
        distance = math.dist(world.position, (250, 150))
        self.assertLessEqual(distance, TravelJob.ARRIVE)
        self.assertEqual(status["target"], "돈 주반니")

    def test_an_npc_behind_a_counter_is_approached_as_close_as_the_floor_allows(self):
        # Live 2026-12-06: 소피아 (아쿠아리스 여관) stands behind the bar; the
        # nearest walkable tile is farther than the usual arrival distance.
        world = FakeWorld()
        cells = bytearray(20 * 20)
        for y in range(20):
            for x in range(13, 20):
                cells[y * 20 + x] = 1  # the counter: everything right of x=208
        world.maps[FIELD]["cells"] = bytes(cells)
        world.npcs[FIELD][0]["position"] = (280, 150)  # 72 px past the counter edge
        status = run(self.job(world, npc_query="주반니"), world)
        self.assertEqual(status["state"], "done", status)
        self.assertLessEqual(math.dist(world.position, (280, 150)), 100)

    def test_an_npc_far_from_any_floor_fails(self):
        world = FakeWorld()
        cells = bytearray(20 * 20)
        for y in range(20):
            for x in range(4, 20):
                cells[y * 20 + x] = 1
        world.maps[FIELD]["cells"] = bytes(cells)
        world.npcs[FIELD][0]["position"] = (300, 150)
        world.arrivals[FIELD] = (30, 100)
        status = run(self.job(world, npc_query="주반니"), world)
        self.assertEqual(status["state"], "failed")
        self.assertIn("옆으로", status["reason"])

    def test_unknown_or_ambiguous_names_fail_with_candidates(self):
        world = FakeWorld()
        status = run(self.job(world, map_query="고스트블루"), world)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(len(status["candidates"]), 2)
        status = run(self.job(world, npc_query="없는 사람"), world)
        self.assertEqual(status["state"], "failed")
        self.assertIn("찾지 못", status["reason"])

    def test_a_wrong_portal_replans_from_where_the_character_landed(self):
        world = FakeWorld()
        job = self.job(world, map_query="북부")
        job.start(world.state(), 0)
        world.map_index, world.position = SHOP, (60, 60)  # e.g. pushed into the shop
        now = 0.0
        while job.active and now < 120:
            now += 0.25
            job.tick(world.state(), now)
        self.assertEqual(job.status["state"], "done", job.status)
        self.assertEqual(world.map_index, FIELD)

    def test_a_character_that_does_not_move_gives_up(self):
        world = FakeWorld()
        world.frozen = True
        status = run(self.job(world, map_query="북부"), world, seconds=300)
        self.assertEqual(status["state"], "failed")
        self.assertIn("막혀", status["reason"])

    def test_cancel_stops_and_restores_the_click_guards(self):
        world = FakeWorld()
        engine = engine_for(world)
        job = TravelJob(engine, "t1", graph=GRAPH, map_query="북부")
        job.start(world.state(), 0)
        self.assertIsNone(engine.mouse.drill_map)
        self.assertIsNotNone(engine.travel_portals)
        job.cancel("사용자 입력으로 중단")
        self.assertEqual(job.status["state"], "failed")
        self.assertEqual(engine.mouse.drill_map, "drill map")
        self.assertIsNone(engine.travel_portals)

    def test_a_portal_near_the_screen_edge_of_a_small_map_is_reached(self):
        # Live 2026-12-06, 아쿠아리스 여관: the camera stops at x=0, the exit portal
        # is at screen x 824..924, outside safe_point (x <= 684) but on open floor.
        world = FakeWorld()
        world.camera = (0, 0)
        world.maps[TOWN] = dict(cells=bytes(64 * 40), size=(64, 40), portals=[(824, 330, 924, 414, FIELD)])
        world.position = (700, 380)
        graph = WorldGraph(
            dict(
                maps=GRAPH_DATA["maps"],
                links={"1": [dict(to=2, kind="region", bounds=[824, 330, 924, 414], layer=0)]},
            )
        )
        status = run(TravelJob(engine_for(world), "t1", graph=graph, map_query="북부"), world)
        self.assertEqual(status["state"], "done", status)

    def edge_map(self, portal, position, camera=(0, 832)):
        """A 64x100-tile map whose camera stops at the bottom edge (1600 px tall)."""
        world = FakeWorld()
        world.camera = camera
        world.maps[TOWN] = dict(cells=bytes(64 * 100), size=(64, 100), portals=[(*portal, FIELD)])
        world.position = position
        graph = WorldGraph(
            dict(
                maps=GRAPH_DATA["maps"],
                links={"1": [dict(to=2, kind="region", bounds=list(portal), layer=0)]},
            )
        )
        return world, TravelJob(engine_for(world), "t1", graph=graph, map_query="북부")

    def test_a_portal_at_the_bottom_right_of_a_map_is_reached(self):
        # The camera stops at the map bottom; right of the quick slots only the
        # menu bar covers the screen bottom, so the portal at screen y ~700 is clickable.
        world, job = self.edge_map((880, 1510, 960, 1560), (900, 1300))
        status = run(job, world)
        self.assertEqual(status["state"], "done", status)

    def test_the_visible_part_of_a_portal_is_chosen_over_a_nearer_hidden_part(self):
        # Live 2026-12-06, 신기루섬 필드4: the return portal lies at the map bottom.
        # Its left part is under the chat window; walk into the part beside it.
        world, job = self.edge_map((200, 1500, 900, 1560), (250, 1300))
        status = run(job, world)
        self.assertEqual(status["state"], "done", status)
        x, y = world.clicks[-1][1]
        self.assertGreater(x - world.camera[0], 552)

    def test_a_portal_hidden_under_the_hud_fails_with_the_reason(self):
        world, job = self.edge_map((200, 1500, 320, 1560), (250, 1300))
        status = run(job, world, seconds=300)
        self.assertEqual(status["state"], "failed")
        self.assertIn("HUD", status["reason"])

    def test_clicks_never_land_on_an_open_inventory(self):
        world = FakeWorld()
        world.camera = (0, -150)  # the whole town on screen, below the top HUD
        world.inventory_rect = (250, 150, 100, 300)  # x, y, width, height on screen
        status = run(self.job(world, map_query="북부"), world)
        self.assertEqual(status["state"], "done", status)
        self.assertGreater(len(world.clicks), 1)
        for _, (x, y) in world.clicks:
            self.assertFalse(250 <= x <= 350 and 150 <= y + 150 <= 450, (x, y))


class TravelClickAreaTests(unittest.TestCase):
    def test_travel_area_skips_only_the_fixed_hud(self):
        self.assertTrue(travel_point(840, 330, 1024, 768))  # the inn exit, refused by safe_point
        self.assertFalse(safe_point(840, 330, 1024, 768))
        for point in [(500, 60), (100, 110), (500, 700), (5, 400), (1020, 400), (900, 520)]:
            self.assertFalse(travel_point(*point, 1024, 768), point)

    def test_travel_area_follows_the_hud_pieces(self):
        # Measured on a 1024x768 screenshot: chat window bottom-left, quick slots,
        # menu bar along the bottom right, minimap and quest view top-right.
        for point in [(900, 700), (720, 730), (700, 40), (300, 620)]:
            self.assertTrue(travel_point(*point, 1024, 768), point)
        for point in [(300, 660), (620, 700), (900, 752), (950, 100), (900, 220)]:
            self.assertFalse(travel_point(*point, 1024, 768), point)

    def test_mouse_move_to_uses_the_travel_area_only_when_asked(self):
        mouse = win_input.Mouse.__new__(win_input.Mouse)
        mouse.foreground = lambda: True
        mouse.screen_point = lambda world, state: (
            world[0] - state["camera"][0],
            world[1] - state["camera"][1],
        )
        mouse.button = lambda down: None
        state = dict(render=(1024, 768), camera=(0, 57))
        with patch.object(win_input.u, "SetCursorPos", return_value=1) as cursor:
            with self.assertRaises(RuntimeError):
                mouse.move_to((840, 400), state)
            mouse.move_to((840, 400), state, travel=True)
            cursor.assert_called_once_with(840, 343)
            with self.assertRaises(RuntimeError):
                mouse.move_to((500, 100), state, travel=True)


class EngineTravelTests(unittest.TestCase):
    def test_click_guard_uses_the_travel_portal_list(self):
        engine = macro.Engine(queue.Queue())
        engine.terrain = None
        engine.blockers = []
        state = dict(position=(100, 100))
        self.assertIsNone(engine.click_blocked((5, 5), state))
        engine.travel_portals = ((0, 0, 10, 10, 3),)
        self.assertEqual(engine.click_blocked((5, 5), state), "포탈 영역")

    def test_a_travel_request_stops_the_activity_and_starts_the_job(self):
        world = FakeWorld()
        engine = macro.Engine(queue.Queue())
        engine.game = world
        engine.mouse = SimpleNamespace(
            click=world.click, foreground=lambda: True, drill_map=None, button=lambda d: None
        )
        engine.focus_game = lambda: True
        engine.running = True
        engine.character_names = {1001: "돈 주반니"}
        engine.world_graph = GRAPH
        engine.begin_job(dict(id="t1", kind="travel", map="북부"))
        self.assertFalse(engine.running)
        self.assertIsInstance(engine.job, TravelJob)
        self.assertEqual(engine.jobs["t1"]["state"], "running")

    def test_physical_input_in_the_game_stops_travel(self):
        world = FakeWorld()
        engine = macro.Engine(queue.Queue())
        engine.game = world
        engine.mouse = SimpleNamespace(
            click=world.click, foreground=lambda: True, drill_map=None, button=lambda d: None
        )
        engine.focus_game = lambda: True
        engine.world_graph = GRAPH
        engine.input_guard = SimpleNamespace(last_physical_input=0)
        engine.begin_job(dict(id="t1", kind="travel", map="북부"))
        engine.tick_job(world.state(), 0.25)
        self.assertIsNotNone(engine.job)
        engine.input_guard.last_physical_input = time.monotonic() + 1
        engine.tick_job(world.state(), 0.5)
        self.assertIsNone(engine.job)
        self.assertEqual(engine.jobs["t1"]["state"], "failed")
        self.assertIn("직접 조작", engine.jobs["t1"]["reason"])


if __name__ == "__main__":
    unittest.main()
