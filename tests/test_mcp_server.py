"""MCP server: JSON-RPC over stdio, tools mapped onto the daemon's HTTP API."""

import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
from test_daemon import FakeEngine, FakeGuard
from trickster_helper import daemon as d
from trickster_helper import mcp_server as m


class FakeDaemon:
    def __init__(self, states=None, jobs=None):
        self.calls = []
        self.states = list(states or [dict(connected=True, running=False, mode="hunt", message="대기")])
        self.jobs = list(jobs or [])
        self.map = {}
        self.npc_maps = [
            dict(map=43, map_name="고스트블루 타운 - 아쿠아리스", npcs=["돈 주반니", "파치"]),
            dict(map=44, map_name="아쿠아리스 여관", npcs=["소피아", "스탠 선장님", "새로 온 상인"]),
            dict(map=1, map_name="메갈로폴리스 광장", npcs=["파치"]),
        ]
        self.hunt = dict(
            basic_attack=True, monster_filter=None, item_filter=["500 겔더 쿠폰"], drill_item_filter=[]
        )

    def request(self, method, path, body=None, timeout=5):
        self.calls.append((method, path, body))
        if path == "/state":
            return self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if path.startswith("/items/") or path == "/travel":
            return {"job": "j1"}
        if path.startswith("/jobs/"):
            return self.jobs.pop(0) if len(self.jobs) > 1 else self.jobs[0]
        if path == "/map":
            return self.map
        if path == "/npcs":
            if self.npc_maps is None:
                raise m.DaemonError("게임이 실행 중이 아닙니다.")
            return {"maps": self.npc_maps}
        if path == "/hunt":
            if method == "PUT":
                self.hunt.update(body)
            return {"settings": dict(self.hunt), "skills": []}
        return {"ok": True}


def server(daemon):
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds

    return m.Server(daemon, sleep=sleep, clock=lambda: clock[0])


def rpc(srv, *messages):
    out = io.BytesIO()
    srv.serve(io.BytesIO(b"".join(json.dumps(x).encode() + b"\n" for x in messages)), out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def call(srv, name, arguments=None):
    reply = rpc(
        srv,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        },
    )[0]
    result = reply["result"]
    return json.loads(result["content"][0]["text"]) if not result["isError"] else result["content"][0][
        "text"
    ], result["isError"]


class ProtocolTests(unittest.TestCase):
    def test_initialize_list_and_notifications(self):
        replies = rpc(
            server(FakeDaemon()),
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "ping"},
            {"jsonrpc": "2.0", "id": 4, "method": "resources/list"},
        )
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4])  # no reply to the notification
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertIn("tools", replies[0]["result"]["capabilities"])
        names = [t["name"] for t in replies[1]["result"]["tools"]]
        self.assertEqual(
            names,
            [
                "status",
                "map_info",
                "go_to_map",
                "go_to_npc",
                "find_monster",
                "find_npc",
                "filters",
                "set_filters",
                "start_hunt",
                "start_drill",
                "stop",
                "list_items",
                "use_item",
            ],
        )
        self.assertEqual(replies[3]["error"]["code"], -32601)

    def test_unknown_protocol_version_gets_the_newest_known(self):
        reply = rpc(
            server(FakeDaemon()),
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}},
        )[0]
        self.assertEqual(reply["result"]["protocolVersion"], m.PROTOCOLS[0])

    def test_bad_json_is_a_parse_error_and_the_server_keeps_going(self):
        out = io.BytesIO()
        server(FakeDaemon()).serve(
            io.BytesIO(
                b"{oops\n" + json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}).encode() + b"\n"
            ),
            out,
        )
        lines = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual(lines[0]["error"]["code"], -32700)
        self.assertEqual(lines[1]["id"], 9)

    def test_korean_text_is_sent_as_utf8(self):
        out = io.BytesIO()
        server(FakeDaemon()).serve(
            io.BytesIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode() + b"\n"), out
        )
        self.assertIn("자동사냥".encode(), out.getvalue())


class ToolTests(unittest.TestCase):
    def test_start_hunt_sends_a_non_toggling_start_and_waits_until_running(self):
        daemon = FakeDaemon(
            states=[dict(running=False, mode="hunt"), dict(running=True, mode="hunt", message="사냥 중")]
        )
        result, error = call(server(daemon), "start_hunt")
        self.assertFalse(error)
        self.assertEqual(result, {"started": True, "mode": "hunt", "message": "사냥 중"})
        self.assertEqual(daemon.calls[0], ("POST", "/command", {"cmd": "start", "value": "hunt"}))

    def test_start_that_never_runs_reports_the_daemon_message(self):
        daemon = FakeDaemon(
            states=[dict(running=False, mode="drill", message="게임 창을 앞으로 가져오지 못했습니다.")]
        )
        result, _ = call(server(daemon), "start_drill")
        self.assertFalse(result["started"])
        self.assertIn("게임 창", result["message"])

    def test_stop_pauses(self):
        daemon = FakeDaemon()
        call(server(daemon), "stop")
        self.assertEqual(daemon.calls, [("POST", "/command", {"cmd": "pause"})])

    def test_use_item_waits_for_the_job_and_returns_what_was_used(self):
        daemon = FakeDaemon(
            jobs=[
                dict(state="queued"),
                dict(state="running", used=1),
                dict(state="done", name="500 겔더 쿠폰", requested=3, used=3, remaining=78),
            ]
        )
        result, error = call(server(daemon), "use_item", {"name": "500 겔더 쿠폰", "count": 3})
        self.assertFalse(error)
        self.assertEqual(result, dict(state="done", name="500 겔더 쿠폰", requested=3, used=3, remaining=78))
        self.assertEqual(
            daemon.calls[0], ("POST", "/items/use", {"name": "500 겔더 쿠폰", "count": 3, "tab": "use"})
        )

    def test_failed_use_is_an_error_result_with_candidates(self):
        daemon = FakeDaemon(
            jobs=[dict(state="failed", used=0, reason="없습니다", candidates=["500 겔더 쿠폰"])]
        )
        result, error = call(server(daemon), "use_item", {"name": "겔더 쿠폰"})
        self.assertTrue(error)
        self.assertIn("500 겔더 쿠폰", result)

    def test_status_drops_the_route(self):
        daemon = FakeDaemon(
            states=[
                dict(
                    connected=True,
                    running=True,
                    mode="hunt",
                    hunt=dict(kills=3, route=[[1, 2]]),
                    position=[1, 2],
                )
            ]
        )
        result, _ = call(server(daemon), "status")
        self.assertEqual(result["hunt"], {"kills": 3})
        self.assertNotIn("position", result)

    def test_map_info_lists_npcs_and_portals(self):
        daemon = FakeDaemon()
        daemon.map = dict(
            version=3,
            map=43,
            map_name="고스트블루 타운 - 아쿠아리스",
            npcs=[
                dict(spot=9, name="돈 주반니", template=1001, position=[631, 1130], source="map"),
                dict(spot=22, name=None, template=None, position=[1339, 970], source=None),
            ],
            portals=[
                dict(destination=27, destination_name="북부", area=[1, 2, 3, 4], position=[2, 3]),
            ],
        )
        result, error = call(server(daemon), "map_info")
        self.assertFalse(error)
        self.assertEqual(daemon.calls, [("GET", "/map", None)])
        self.assertEqual(result["map_name"], "고스트블루 타운 - 아쿠아리스")
        self.assertEqual(
            result["npcs"],
            [dict(name="돈 주반니", position=[631, 1130]), dict(name=None, position=[1339, 970])],
        )
        self.assertEqual(result["portals"], [dict(destination="북부", map=27, position=[2, 3])])

    def test_go_to_map_waits_for_arrival(self):
        daemon = FakeDaemon(
            jobs=[
                dict(state="running", stage="포탈로 이동 중"),
                dict(
                    state="done",
                    target="메갈로폴리스 광장",
                    route=["수중무덤", "메갈로폴리스 광장"],
                    map_name="메갈로폴리스 광장",
                ),
            ]
        )
        result, error = call(server(daemon), "go_to_map", {"name": "메갈로폴리스 광장"})
        self.assertFalse(error)
        self.assertEqual(daemon.calls[0], ("POST", "/travel", {"map": "메갈로폴리스 광장"}))
        self.assertEqual(result["state"], "done")
        self.assertEqual(result["route"], ["수중무덤", "메갈로폴리스 광장"])

    def test_a_long_walk_answers_running_without_an_error(self):
        daemon = FakeDaemon(jobs=[dict(state="running", stage="수중무덤 포탈로 이동 중 (2/9)")])
        result, error = call(server(daemon), "go_to_map", {"name": "메갈로폴리스 광장"})
        self.assertFalse(error)
        self.assertEqual((result["state"], result["job"]), ("running", "j1"))
        self.assertIn("2/9", result["stage"])

    def test_go_to_npc_failure_is_an_error_with_candidates(self):
        daemon = FakeDaemon(
            jobs=[dict(state="failed", reason="NPC를 찾지 못했습니다", candidates=["돈 주반니"])]
        )
        result, error = call(server(daemon), "go_to_npc", {"name": "주반"})
        self.assertTrue(error)
        self.assertIn("돈 주반니", result)
        self.assertEqual(daemon.calls[0], ("POST", "/travel", {"npc": "주반"}))

    def test_find_monster_answers_from_the_bundled_spawn_list(self):
        daemon = FakeDaemon()
        result, error = call(server(daemon), "find_monster", {"name": "바다 전갈"})
        self.assertFalse(error, result)
        self.assertTrue(result["exact"])
        scorpion = result["monsters"][0]
        self.assertEqual(scorpion["name"], "바다전갈")
        self.assertIn(
            {"map": 13, "map_name": "데저트해안 필드3 - 아누비스 사상", "source": "일반"}, scorpion["maps"]
        )
        self.assertEqual(daemon.calls, [])  # no game needed

    def test_find_monster_without_a_match_is_an_error(self):
        self.assertTrue(call(server(FakeDaemon()), "find_monster", {"name": "없는몬스터이름"})[1])

    def test_find_npc_answers_from_the_client_data_with_spots(self):
        result, error = call(server(FakeDaemon()), "find_npc", {"name": "파치"})
        self.assertFalse(error, result)
        self.assertTrue(result["exact"])
        self.assertTrue(result["live"])
        (pachi,) = result["npcs"]
        self.assertEqual(pachi["name"], "파치")
        self.assertIn(
            dict(map=43, map_name="고스트블루 타운 - 아쿠아리스", positions=[[2345, 237]]), pachi["maps"]
        )
        self.assertIn(dict(map=1, map_name="메갈로폴리스 광장", positions=[[3134, 3210]]), pachi["maps"])
        self.assertGreater(len(pachi["maps"]), 2)  # towns the game has not listed yet

    def test_find_npc_works_with_the_game_closed(self):
        daemon = FakeDaemon()
        daemon.npc_maps = None  # GET /npcs fails: no game
        result, error = call(server(daemon), "find_npc", {"name": "소피아"})
        self.assertFalse(error, result)
        self.assertFalse(result["live"])
        self.assertIn(
            dict(map=44, map_name="아쿠아리스 여관", positions=[[319, 456]]), result["npcs"][0]["maps"]
        )

    def test_find_npc_adds_npcs_only_the_game_lists(self):
        result, error = call(server(FakeDaemon()), "find_npc", {"name": "새로 온 상인"})
        self.assertFalse(error, result)
        self.assertEqual(
            result["npcs"],
            [dict(name="새로 온 상인", maps=[dict(map=44, map_name="아쿠아리스 여관", positions=[])])],
        )

    def test_find_npc_partial_names_and_misses(self):
        result, error = call(server(FakeDaemon()), "find_npc", {"name": "선장"})
        self.assertFalse(error)
        self.assertFalse(result["exact"])
        self.assertEqual(
            [n["name"] for n in result["npcs"]], ["스탠 선장님", "음령의 부선장", "듬직한 스탠 선장님"]
        )
        self.assertTrue(call(server(FakeDaemon()), "find_npc", {"name": "없는 사람"})[1])

    def test_filters_reads_the_hunt_and_drill_filters(self):
        result, error = call(server(FakeDaemon()), "filters")
        self.assertFalse(error)
        self.assertEqual(result, {"hunt_monsters": None, "hunt_items": ["500 겔더 쿠폰"], "drill_items": []})

    def test_set_filters_saves_game_names_and_leaves_omitted_filters(self):
        daemon = FakeDaemon()
        result, error = call(
            server(daemon), "set_filters", {"hunt_monsters": ["코라퓨퓨", " 코라 퓨퓨 "], "drill_items": None}
        )
        self.assertFalse(error, result)
        self.assertEqual(
            daemon.calls[-1], ("PUT", "/hunt", {"monster_filter": ["코라퓨퓨"], "drill_item_filter": None})
        )
        self.assertEqual(result["hunt_monsters"], ["코라퓨퓨"])
        self.assertEqual(result["hunt_items"], ["500 겔더 쿠폰"])  # untouched
        self.assertIsNone(result["drill_items"])
        self.assertEqual(result["corrected"], {" 코라 퓨퓨 ": "코라퓨퓨"})

    def test_set_filters_refuses_unknown_names_with_candidates(self):
        daemon = FakeDaemon()
        result, error = call(server(daemon), "set_filters", {"hunt_items": ["500 겔더 쿠폰", "500 겔더"]})
        self.assertTrue(error)
        self.assertIn("500 겔더 쿠폰", result)  # a candidate for "500 겔더"
        self.assertNotIn("PUT", [c[0] for c in daemon.calls])

    def test_set_filters_can_force_names_missing_from_the_db(self):
        daemon = FakeDaemon()
        result, error = call(
            server(daemon), "set_filters", {"hunt_items": ["새 이벤트 상자"], "allow_unknown": True}
        )
        self.assertFalse(error, result)
        self.assertEqual(daemon.hunt["item_filter"], ["새 이벤트 상자"])
        self.assertEqual(result["unknown"], ["새 이벤트 상자"])

    def test_set_filters_needs_a_filter_and_lists_of_names(self):
        self.assertTrue(call(server(FakeDaemon()), "set_filters", {})[1])
        self.assertTrue(call(server(FakeDaemon()), "set_filters", {"hunt_items": "500 겔더 쿠폰"})[1])

    def test_unknown_tool_and_bad_arguments_are_errors(self):
        srv = server(FakeDaemon())
        self.assertTrue(call(srv, "click", {"x": 1})[1])
        self.assertTrue(call(srv, "use_item", {"name": "a", "colour": "red"})[1])

    def test_daemon_not_running_says_so(self):
        srv = m.Server(m.Daemon(Path(tempfile.mkdtemp()) / "daemon.json"))
        text, error = call(srv, "status")
        self.assertTrue(error)
        self.assertIn("실행 중이 아닙니다", text)


class AgainstTheRealDaemonTests(unittest.TestCase):
    """The MCP client speaks the daemon's actual HTTP API (fake engine)."""

    def setUp(self):
        self.d = d.Daemon(port=0, engine_factory=FakeEngine, guard_factory=FakeGuard)
        threading.Thread(target=self.d.server.serve_forever, daemon=True).start()
        self.addCleanup(self.d.server.shutdown)
        info = Path(tempfile.mkdtemp()) / "daemon.json"
        info.write_text(json.dumps({"port": self.d.port, "token": self.d.token}), encoding="utf-8")
        self.client = m.Daemon(info)

    def test_use_item_round_trip(self):
        self.d.connected = True
        engine = self.d.engine

        def finish(_seconds):
            cmd, spec = engine.commands.get_nowait()
            engine.jobs[spec["id"]] = dict(
                id=spec["id"], state="done", name=spec["name"], requested=spec["count"], used=spec["count"]
            )

        srv = m.Server(self.client, sleep=finish)
        result, error = call(srv, "use_item", {"name": "500 겔더 쿠폰", "count": 2})
        self.assertFalse(error)
        self.assertEqual((result["state"], result["used"]), ("done", 2))

    def test_map_info_round_trip(self):
        self.d.connected = True
        self.d.handle_event(
            "map_info",
            dict(
                map=43,
                map_name="아쿠아리스",
                npcs=[dict(spot=7, name="라비다", position=(142, 715))],
                portals=[],
            ),
        )
        result, error = call(m.Server(self.client), "map_info")
        self.assertFalse(error)
        self.assertEqual(result["npcs"], [dict(name="라비다", position=[142, 715])])

    def test_map_info_before_the_map_is_read_says_so(self):
        self.d.connected = True
        text, error = call(m.Server(self.client), "map_info")
        self.assertTrue(error)
        self.assertIn("맵 정보", text)

    def test_errors_from_the_daemon_reach_the_caller(self):
        text, error = call(m.Server(self.client), "use_item", {"name": "500 겔더 쿠폰"})
        self.assertTrue(error)
        self.assertIn("게임이 실행 중이 아닙니다", text)


if __name__ == "__main__":
    unittest.main()
