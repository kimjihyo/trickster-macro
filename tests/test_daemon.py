"""The daemon's HTTP API: auth, commands, status view, hunt settings, events."""

import http.client
import json
import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
from trickster_helper import daemon as d


class FakeEngine:
    def __init__(self, events):
        self.events = events
        self.commands = queue.Queue()
        self.running = False
        self.route_spacing = 32
        self.last_state = {}
        self.input_guard = None
        self.closed = False
        self.jobs = {}
        self.hunter = SimpleNamespace(
            skill_catalog=[
                dict(id=2111, name="바람의 칼날", slot=3, level=5, kind="attack", target_mode=0),
                dict(id=900, name="패시브", slot=4, level=1, kind="passive", target_mode=0),
            ]
        )


class FakeGuard:
    def __init__(self, **kw):
        self.closed = False

    def close(self):
        self.closed = True


class DaemonApiTests(unittest.TestCase):
    def setUp(self):
        self.d = d.Daemon(port=0, engine_factory=FakeEngine, guard_factory=FakeGuard)
        self.thread = threading.Thread(target=self.d.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.d.server.shutdown)

    def request(self, method, path, body=None, token=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.d.port, timeout=5)
        headers = {"X-Token": self.d.token} if token else {}
        data = json.dumps(body).encode() if body is not None else None
        if data:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, data, headers)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res.status, (
            json.loads(raw) if res.getheader("Content-Type", "").startswith("application/json") else raw
        )

    def test_health_is_open_but_everything_else_needs_the_token(self):
        self.assertEqual(self.request("GET", "/health", token=False)[0], 200)
        self.assertEqual(self.request("GET", "/state", token=False)[0], 401)
        self.assertEqual(self.request("POST", "/command", {"cmd": "pause"}, token=False)[0], 401)
        self.assertTrue(self.d.engine.commands.empty())

    def test_activity_needs_a_connected_game_and_a_known_mode(self):
        self.assertEqual(self.request("POST", "/command", {"cmd": "activity", "value": "drill"})[0], 409)
        self.d.connected = True
        self.assertEqual(self.request("POST", "/command", {"cmd": "activity", "value": "fish"})[0], 400)
        self.assertEqual(self.request("POST", "/command", {"cmd": "activity", "value": "drill"})[0], 200)
        self.assertEqual(self.d.engine.commands.get_nowait(), ("activity", ("drill", None)))

    def test_prepare_clamps_spacing_and_is_refused_while_running(self):
        self.d.connected = True
        self.request("POST", "/command", {"cmd": "prepare", "value": 999})
        self.assertEqual(self.d.engine.commands.get_nowait(), ("prepare", 128))
        self.d.engine.running = True
        self.assertEqual(self.request("POST", "/command", {"cmd": "prepare", "value": 32})[0], 409)

    def test_state_view_is_compact(self):
        self.d.handle_event(
            "state",
            dict(
                running=True,
                mode="drill",
                surveyed_sites=5,
                target_count=100,
                life=395,
                drill_swap=dict(swaps=1),
                pickups=2,
                position=(1, 2),
                map_index=4,
                map_name="고스트블루 입구",
                health=dict(hp=10, max_hp=20, mp=5, max_mp=9),
                hunt_route=[dict(position=(3, 4))],
                stop_history=[1, 2, 3],
            ),
        )
        status, body = self.request("GET", "/state")
        self.assertEqual(status, 200)
        self.assertEqual(body["drill"]["surveyed"], 5)
        self.assertEqual(body["map_name"], "고스트블루 입구")
        self.assertEqual(body["drill"]["life"], 395)
        self.assertEqual(body["drill"]["swaps"], 1)
        self.assertEqual(body["drill"]["spacing"], 32)
        self.assertEqual(body["health"]["max_mp"], 9)
        self.assertEqual(body["hunt"]["route"], [[3, 4]])
        self.assertNotIn("stop_history", json.dumps(body))

    def test_hunt_lists_slotted_active_skills_and_saves_toggles(self):
        with (
            patch.object(d, "load_settings", return_value=d.load_settings()),
            patch.object(d, "save_settings", side_effect=lambda s: s) as save,
        ):
            status, body = self.request("GET", "/hunt")
            self.assertEqual(status, 200)
            self.assertEqual([s["id"] for s in body["skills"]], [2111])
            status, body = self.request(
                "PUT", "/hunt", {"hp_percent": 50, "skills": [{"id": 2111, "enabled": False}]}
            )
            self.assertEqual(status, 200)
            saved = save.call_args[0][0]
        self.assertEqual(saved["hp_percent"], 50)
        self.assertFalse(saved["skills"]["2111"]["enabled"])
        cmd, value = self.d.engine.commands.get_nowait()
        self.assertEqual(cmd, "hunt_settings")

    def test_defense_toggle_is_saved_shown_and_sent_without_a_game(self):
        self.assertTrue(self.request("GET", "/state")[1]["drill"]["defense"])
        with (
            patch.object(d, "load_settings", return_value=d.load_settings()),
            patch.object(d, "save_settings", side_effect=lambda s: s) as save,
        ):
            status, body = self.request("POST", "/command", {"cmd": "defense", "value": False})
        self.assertEqual(status, 200)
        self.assertFalse(save.call_args[0][0]["drill_defense"])
        self.assertEqual(self.d.engine.commands.get_nowait(), ("drill_defense", False))
        self.assertFalse(self.request("GET", "/state")[1]["drill"]["defense"])

    def test_events_stream_starts_with_state_and_forwards_broadcasts(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.d.port, timeout=5)
        conn.request("GET", "/events", headers={"X-Token": self.d.token})
        res = conn.getresponse()
        self.assertEqual(res.status, 200)
        first = [res.fp.readline() for _ in range(3)]
        self.assertEqual(first[0], b"event: state\n")
        self.d.handle_event("message", "드릴 순회 중")
        lines = [res.fp.readline() for _ in range(3)]
        self.assertEqual(lines[0], b"event: state\n")
        self.assertIn("드릴 순회 중", lines[1].decode())
        conn.close()

    def test_terrain_payload_is_served_after_a_terrain_event(self):
        terrain = SimpleNamespace(width=2, height=2, cells=bytes([0, 1, 1, 0]))
        self.assertEqual(self.request("GET", "/terrain")[0], 404)
        self.d.handle_event("terrain", (terrain, [(0, 0), (1, 1)], (8, 8)))
        status, body = self.request("GET", "/terrain")
        self.assertEqual(status, 200)
        self.assertEqual((body["width"], body["height"], body["targets"]), (2, 2, [[0, 0], [1, 1]]))

    def test_map_info_is_served_after_a_map_event_and_cleared_on_disconnect(self):
        info = dict(
            map=43,
            map_name="고스트블루 타운 - 아쿠아리스",
            npcs=[dict(spot=9, name="돈 주반니", template=1001, position=(631, 1130), source="map")],
            portals=[dict(destination=27, destination_name="북부", area=(1, 2, 3, 4), position=(2, 3))],
        )
        self.assertEqual(self.request("GET", "/map")[0], 409)  # no game
        self.d.connected = True
        self.assertEqual(self.request("GET", "/map")[0], 404)  # not read yet
        stream = self.d.subscribe()
        self.d.handle_event("map_info", info)
        self.assertEqual(stream.get_nowait(), ("map", {"version": 1}))
        status, body = self.request("GET", "/map")
        self.assertEqual(status, 200)
        self.assertEqual(body["npcs"][0]["name"], "돈 주반니")
        self.assertEqual(body["npcs"][0]["position"], [631, 1130])
        self.assertEqual(body["version"], 1)
        self.d.handle_event("map_info", None)  # map change: old dots are gone
        self.assertEqual(self.request("GET", "/map")[0], 404)
        self.d.handle_event("map_info", info)
        self.d.set_connected(False, "게임 연결이 끊어졌습니다")
        self.d.connected = True
        self.assertEqual(self.request("GET", "/map")[0], 404)

    def test_npc_maps_are_served_with_map_names_and_cleared_on_disconnect(self):
        self.assertEqual(self.request("GET", "/npcs")[0], 409)  # no game
        self.d.connected = True
        self.assertEqual(self.request("GET", "/npcs")[0], 404)  # names still loading
        self.d.handle_event("npc_maps", {43: ["돈 주반니", "파치"], 44: ["소피아"]})
        status, body = self.request("GET", "/npcs")
        self.assertEqual(status, 200)
        self.assertEqual(
            body["maps"],
            [
                dict(map=43, map_name="고스트블루 타운 - 아쿠아리스", npcs=["돈 주반니", "파치"]),
                dict(map=44, map_name="아쿠아리스 여관", npcs=["소피아"]),
            ],
        )
        self.d.set_connected(False, "게임 연결이 끊어졌습니다")
        self.d.connected = True
        self.assertEqual(self.request("GET", "/npcs")[0], 404)

    def test_hunt_filters_are_saved(self):
        with (
            patch.object(d, "load_settings", return_value=d.load_settings()),
            patch.object(d, "save_settings", side_effect=lambda s: s) as save,
        ):
            self.request(
                "PUT",
                "/hunt",
                {
                    "monster_filter": [" 코라퓨퓨 "],
                    "item_filter": ["카오스 드릴"],
                    "drill_item_filter": ["강철조각"],
                },
            )
            saved = save.call_args[0][0]
            self.assertEqual(saved["drill_item_filter"], ["강철조각"])
            self.assertEqual(saved["monster_filter"], [" 코라퓨퓨 "])  # cleaned by validate_settings
            self.assertEqual(saved["item_filter"], ["카오스 드릴"])
            self.request("PUT", "/hunt", {"monster_filter": None, "item_filter": None})
            saved = save.call_args[0][0]
            self.assertIsNone(saved["monster_filter"])
            self.assertIsNone(saved["item_filter"])
            body = self.request("GET", "/hunt")[1]
        self.assertIn("monster_filter", body["settings"])
        self.assertIn("item_filter", body["settings"])
        self.assertIn("drill_item_filter", body["settings"])

    def test_start_is_queued_as_a_non_toggling_start(self):
        self.d.connected = True
        self.assertEqual(self.request("POST", "/command", {"cmd": "start", "value": "hunt"})[0], 200)
        self.assertEqual(self.d.engine.commands.get_nowait(), ("start", "hunt"))
        self.assertEqual(self.request("POST", "/command", {"cmd": "start", "value": "fish"})[0], 400)

    def test_use_item_queues_a_job_that_can_be_polled(self):
        self.assertEqual(self.request("POST", "/items/use", {"name": "500 겔더 쿠폰", "count": 3})[0], 409)
        self.d.connected = True
        status, body = self.request("POST", "/items/use", {"name": " 500 겔더 쿠폰 ", "count": 3})
        self.assertEqual(status, 202)
        cmd, spec = self.d.engine.commands.get_nowait()
        self.assertEqual(cmd, "inventory_job")
        self.assertEqual(
            {k: spec[k] for k in ("kind", "tab", "name", "count")},
            dict(kind="use", tab="use", name="500 겔더 쿠폰", count=3),
        )
        self.assertEqual(spec["id"], body["job"])
        status, job = self.request("GET", f"/jobs/{body['job']}")
        self.assertEqual((status, job["state"]), (200, "queued"))
        self.d.engine.jobs[body["job"]] = dict(id=body["job"], state="done", used=3)
        self.assertEqual(self.request("GET", f"/jobs/{body['job']}")[1]["used"], 3)
        self.assertEqual(self.request("GET", "/jobs/nope")[0], 404)

    def test_use_item_rejects_bad_requests(self):
        self.d.connected = True
        for body in (
            {"name": "", "count": 1},
            {"name": "쿠폰", "count": 0},
            {"name": "쿠폰", "count": 101},
            {"name": "쿠폰", "count": "many"},
            {"name": "쿠폰", "tab": "bank"},
        ):
            self.assertEqual(self.request("POST", "/items/use", body)[0], 400, body)
        self.assertTrue(self.d.engine.commands.empty())

    def test_travel_queues_a_map_or_npc_job(self):
        self.assertEqual(self.request("POST", "/travel", {"map": "북부"})[0], 409)
        self.d.connected = True
        status, body = self.request("POST", "/travel", {"map": " 고스트블루 필드1 - 북부 "})
        self.assertEqual(status, 202)
        cmd, spec = self.d.engine.commands.get_nowait()
        self.assertEqual(
            (cmd, spec["kind"], spec["map"], spec["id"]),
            ("inventory_job", "travel", "고스트블루 필드1 - 북부", body["job"]),
        )
        self.assertEqual(self.request("POST", "/travel", {"npc": "돈 주반니"})[0], 202)
        self.assertEqual(self.d.engine.commands.get_nowait()[1]["npc"], "돈 주반니")
        for bad in ({}, {"map": "a", "npc": "b"}, {"map": " "}):
            self.assertEqual(self.request("POST", "/travel", bad)[0], 400, bad)

    def test_state_shows_the_running_job(self):
        self.d.report = dict(inventory_job=dict(id="t1", kind="travel", state="running", stage="이동 중"))
        self.assertEqual(self.request("GET", "/state")[1]["job"]["stage"], "이동 중")

    def test_list_items_queues_a_list_job(self):
        self.d.connected = True
        status, body = self.request("POST", "/items/list", {"tab": "etc"})
        self.assertEqual(status, 202)
        cmd, spec = self.d.engine.commands.get_nowait()
        self.assertEqual((cmd, spec["kind"], spec["tab"]), ("inventory_job", "list", "etc"))

    def test_shutdown_closes_guard_and_engine(self):
        self.assertEqual(self.request("POST", "/command", {"cmd": "shutdown"})[0], 200)
        for _ in range(50):
            if self.d.closed:
                break
            threading.Event().wait(0.02)
        self.assertTrue(self.d.closed)
        self.assertTrue(self.d.guard.closed)
        self.assertTrue(self.d.engine.closed)


if __name__ == "__main__":
    unittest.main()
