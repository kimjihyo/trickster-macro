"""Bug-report logging and the start / ESC-stop controls."""

import json
import logging
import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import test_drill_flow
import trickster_helper.engine as engine_module
from trickster_helper import logs, paths
from trickster_helper.engine import Engine


class LogLocationTests(unittest.TestCase):
    def test_logs_default_to_local_app_data(self):
        with patch.dict("os.environ", {"LOCALAPPDATA": r"C:\Users\x\AppData\Local"}, clear=False):
            with patch.dict("os.environ", {}, clear=False) as env:
                env.pop("TRICKSTER_HELPER_LOG_DIR", None)
                self.assertEqual(
                    paths.default_log_dir(), Path(r"C:\Users\x\AppData\Local") / "TricksterHelper" / "logs"
                )

    def test_override_and_tests_never_touch_the_real_folder(self):
        self.assertIn("trickster-helper-test-logs-", str(paths.LOG_DIR))
        with patch.dict("os.environ", {"TRICKSTER_HELPER_LOG_DIR": "D:/elsewhere"}):
            self.assertEqual(paths.default_log_dir(), Path("D:/elsewhere"))


class LogFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        patcher = patch.object(logs, "LOG_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_setup_writes_rotating_helper_log(self):
        path = logs.setup("unit")
        self.addCleanup(self.detach, path)
        logs.log.info("메시지 기록 확인")
        for handler in logs.log.handlers:
            handler.flush()
        text = path.read_text(encoding="utf-8")
        self.assertIn("==== unit", text)
        self.assertIn("메시지 기록 확인", text)
        self.assertEqual(logs.setup("unit"), path)  # idempotent: one handler per file
        self.assertEqual(sum(getattr(h, "baseFilename", None) == str(path) for h in logs.log.handlers), 1)

    def detach(self, path):
        import sys
        import threading

        for handler in list(logs.log.handlers):
            if getattr(handler, "baseFilename", None) == str(path):
                logs.log.removeHandler(handler)
                handler.close()
        sys.excepthook = sys.__excepthook__
        threading.excepthook = threading.__excepthook__

    def test_append_jsonl_rotates_one_backup(self):
        logs.append_jsonl("events.jsonl", {"n": 1}, limit=5)
        logs.append_jsonl("events.jsonl", {"n": 2}, limit=5)
        self.assertEqual(json.loads((self.dir / "events.jsonl").read_text(encoding="utf-8")), {"n": 2})
        self.assertEqual(json.loads((self.dir / "events.jsonl.1").read_text(encoding="utf-8")), {"n": 1})

    def test_write_status_survives_unwritable_path(self):
        target = self.dir / "status.json"
        logs.write_status(target, {"running": True, "when": object()})
        self.assertTrue(json.loads(target.read_text(encoding="utf-8"))["running"])
        with self.assertLogs("trickster_helper", level="WARNING"):
            logs.write_status(self.dir, {"running": False})  # a directory: OSError is logged, not raised


class ControlTests(unittest.TestCase):
    def make(self):
        case = test_drill_flow.DrillFlow()
        e = case.make()
        e.mouse.scaled_window = lambda: None
        return case, e

    def test_esc_stop_ends_running_drill_with_reason(self):
        case, e = self.make()
        with self.assertLogs("trickster_helper", level="WARNING") as captured:
            e.handle_command("stop", "ESC")
        self.assertFalse(e.running)
        self.assertEqual(e.last_stop["message"], "ESC — 자동 드릴을 종료했습니다.")
        self.assertTrue(any("정지: ESC" in line for line in captured.output))

    def test_esc_stop_while_idle_does_nothing(self):
        case, e = self.make()
        e.running = False
        e.handle_command("stop", "ESC")
        self.assertIsNone(e.last_stop)

    def test_status_messages_are_logged_once(self):
        case, e = self.make()
        with self.assertLogs("trickster_helper", level="INFO") as captured:
            e.notify("상태 A")
            e.notify("상태 A")
            e.notify("상태 B")
        self.assertEqual([line.split(":", 2)[2] for line in captured.output], ["상태 A", "상태 B"])

    def test_start_button_brings_game_to_front_before_starting(self):
        engine = Engine(queue.Queue())
        engine.hwnd = 77
        focused = []
        engine.mouse = SimpleNamespace(
            foreground=lambda: bool(focused), scaled_window=lambda: None, button=lambda down: None
        )
        engine.toggle = lambda trial=None: focused.append(("toggle", trial))
        engine.world = engine.map_index = None
        with (
            patch.object(engine_module, "bring_to_front", lambda hwnd: focused.append(hwnd)),
            patch.object(engine_module.time, "sleep"),
        ):
            engine.start_activity("drill", None)
        self.assertEqual(focused, [77, ("toggle", None)])
        self.assertEqual(engine.mode, "drill")

    def test_start_reports_when_game_cannot_be_focused(self):
        engine = Engine(queue.Queue())
        engine.hwnd = 77
        engine.mode = "drill"
        engine.mouse = SimpleNamespace(foreground=lambda: False, scaled_window=lambda: 99)
        calls = []
        engine.toggle = lambda trial=None: calls.append("toggle")
        with (
            patch.object(engine_module, "bring_to_front", calls.append),
            patch.object(engine_module.time, "sleep"),
        ):
            engine.start_activity("drill", None)
        # the Magpie scaled window is focused (retried), toggle never runs
        self.assertTrue(calls)
        self.assertEqual(set(calls), {99})
        self.assertIn("게임 창을 앞으로 가져오지 못했습니다", engine.text)

    def test_running_mode_button_pauses(self):
        case, e = self.make()
        e.start_activity("drill", None)
        self.assertFalse(e.running)
        self.assertEqual(e.last_stop["message"], "일시정지했습니다.")


class MapPreviewTests(unittest.TestCase):
    def engine(self):
        case = test_drill_flow.DrillFlow()
        e = case.make()
        e.running = False
        prepared = []

        def prepare(spacing, state=None):
            prepared.append((spacing, state["map_index"]))
            e.world, e.map_index = state["world"], state["map_index"]
            e.events.put(("terrain", ("terrain", [], state["position"])))

        e.prepare = prepare
        return case, e, prepared

    def test_idle_map_change_refreshes_the_preview_once(self):
        case, e, prepared = self.engine()
        state = dict(case.state, map_index=2)
        e.follow_map(state, 10)
        e.follow_map(state, 12)
        self.assertEqual(prepared, [(e.route_spacing, 2)])
        events = []
        while not e.events.empty():
            events.append(e.events.get()[0])
        self.assertIn("terrain", events)

    def test_same_map_does_nothing(self):
        case, e, prepared = self.engine()
        e.follow_map(dict(case.state), 10)
        self.assertEqual(prepared, [])

    def test_terrain_read_mid_map_change_is_read_again(self):
        # Live 2026-12-06: map 4 -> 27. The map number had switched but the
        # grid (118x110 tiles) was still map 4's; the player at y=2664 lies
        # outside it. The preview stayed on map 4 because the index matched.
        case, e, prepared = self.engine()
        e.terrain = SimpleNamespace(width=118, height=110, portals=())
        state = dict(case.state, position=(1224, 2664))
        e.follow_map(state, 10)
        self.assertEqual(prepared, [(e.route_spacing, case.state["map_index"])])
        e.terrain = SimpleNamespace(width=240, height=220, portals=())
        e.follow_map(state, 12)  # now it fits: nothing more
        self.assertEqual(len(prepared), 1)

    def test_unreadable_map_during_loading_is_retried_each_second(self):
        case, e, prepared = self.engine()
        attempts = []

        def loading(spacing, state=None):
            attempts.append(state["map_index"])
            raise ValueError("맵 전환 중입니다.")

        e.prepare = loading
        state = dict(case.state, map_index=3)
        for t in (10, 10.5, 11.1):
            e.follow_map(state, t)
        self.assertEqual(attempts, [3, 3])


class LootTraceTests(unittest.TestCase):
    def test_hunter_loot_events_go_to_the_log_folder(self):
        from trickster_helper.hunt.hunter import Hunter

        written = []
        engine = SimpleNamespace(last_state={"position": (1, 2)})
        with patch(
            "trickster_helper.hunt.hunter.append_jsonl", lambda name, entry: written.append((name, entry))
        ):
            hunter = Hunter.__new__(Hunter)
            hunter.e = engine
            hunter.trace = []
            hunter.session = 1
            hunter.record("loot_z", 5.0, items=[])
            hunter.record("move", 5.1, point=(9, 9))
            hunter.record("cast_confirm", 5.2)
        self.assertEqual(
            [(name, entry["event"], entry["position"]) for name, entry in written],
            [("hunt-events.jsonl", "loot_z", (1, 2)), ("hunt-events.jsonl", "move", (1, 2))],
        )


if __name__ == "__main__":
    logging.basicConfig()
    unittest.main()
