"""Smoke and characterization tests for the Win32/Tk glue around the engine.

Win32 calls are replaced by fakes; the GUI tests construct the real Tk windows
and are skipped when no display is available.
"""

import ctypes as c
import json
import queue
import tempfile
import unittest
from ctypes import wintypes as w
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import trickster_helper.engine as macro


def rect_writer(width, height):
    def write(hwnd, ptr):
        r = c.cast(ptr, c.POINTER(w.RECT)).contents
        r.left = 0
        r.top = 0
        r.right = width
        r.bottom = height
        return 1

    return write


def origin_writer(x, y):
    def write(hwnd, ptr):
        p = c.cast(ptr, c.POINTER(w.POINT)).contents
        p.x = x
        p.y = y
        return 1

    return write


MAGPIE = dict(
    SrcLeft=100,
    SrcTop=200,
    SrcRight=1636,
    SrcBottom=1352,
    DestLeft=500,
    DestTop=100,
    DestRight=2548,
    DestBottom=1636,
)
STATE = {
    "render": (1024, 768),
    "camera": (0, 100),
    "map_index": 1,
    "position": (600, 500),
    "drill_mode": False,
}


class MouseTests(unittest.TestCase):
    def mouse(self, scaled=None):
        m = macro.Mouse(7)
        m.foreground = lambda: True
        m.scaled_window = lambda: scaled
        self.top_window = 7  # the game is on top unless a test covers it
        self.cursor = []
        self.inputs = []

        def send(count, ptr, size):
            inp = ptr._obj
            self.inputs.append(
                (inp.type, inp.mi.dwFlags if inp.type == 0 else (inp.ki.wScan, inp.ki.dwFlags))
            )
            return 1

        self.patches = [
            patch("trickster_helper.engine.u.GetClientRect", side_effect=rect_writer(1536, 1152)),
            patch("trickster_helper.engine.u.ClientToScreen", side_effect=origin_writer(100, 200)),
            patch(
                "trickster_helper.engine.u.GetPropW",
                side_effect=lambda hwnd, name: MAGPIE[name.split(".")[1]],
            ),
            patch(
                "trickster_helper.engine.u.SetCursorPos",
                side_effect=lambda x, y: self.cursor.append((x, y)) or 1,
            ),
            patch("trickster_helper.engine.u.SendInput", side_effect=send),
            patch("trickster_helper.engine.time.sleep"),
            patch("trickster_helper.win32.input.u.WindowFromPoint", side_effect=lambda point: 100),
            patch(
                "trickster_helper.win32.input.u.GetAncestor", side_effect=lambda hwnd, flag: self.top_window
            ),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])
        return m

    def test_world_point_maps_to_client_screen_pixels(self):
        m = self.mouse()
        m.move_to((600, 500), STATE)
        self.assertEqual(self.cursor, [(1000, 800)])

    def test_world_point_maps_through_magpie_scaling(self):
        m = self.mouse(scaled=2)
        m.move_to((600, 500), STATE)
        self.assertEqual(self.cursor, [(1700, 900)])

    def test_hud_points_are_never_clicked(self):
        m = self.mouse()
        with self.assertRaises(RuntimeError):
            m.move_to((100, 150), STATE)
        self.assertEqual(self.cursor, [])

    def test_click_presses_and_releases_left_button(self):
        m = self.mouse()
        self.assertTrue(m.click((600, 500), STATE))
        self.assertEqual(self.inputs, [(0, 0x2), (0, 0x4)])
        self.assertFalse(m.held)

    def test_click_outside_drill_map_or_through_portal_is_refused(self):
        terrain = SimpleNamespace(drill_segment_clear=lambda start, end: False)
        m = self.mouse()
        m.drill_map = (1, terrain)
        self.assertFalse(m.click((600, 500), STATE))
        m.drill_map = (2, SimpleNamespace(drill_segment_clear=lambda s, e: True))
        self.assertFalse(m.click((600, 500), STATE))
        self.assertEqual(self.cursor, [])
        self.assertEqual(self.inputs, [])

    def test_click_covered_by_another_window_is_refused(self):
        m = self.mouse()
        self.top_window = 55  # e.g. the in-game overlay panel over the click point
        self.assertFalse(m.click((600, 500), STATE))
        self.assertEqual((self.cursor, self.inputs), ([], []))
        self.assertEqual(m.last_refusal["reason"], "다른 창(오버레이 등)에 가려진 지점")

    def test_click_guard_refusal_sends_no_input(self):
        m = self.mouse()
        m.click_guard = lambda world, state: "NPC·펫·캐릭터 위"
        self.assertFalse(m.click((600, 500), STATE))
        self.assertFalse(m.click_tracked(lambda: ((600, 500), STATE)))
        self.assertEqual((self.cursor, self.inputs), ([], []))
        self.assertEqual(m.last_refusal["reason"], "NPC·펫·캐릭터 위")

    def test_tap_key_sends_scancode_down_then_up(self):
        m = self.mouse()
        with patch("trickster_helper.engine.u.MapVirtualKeyW", return_value=0x20):
            m.tap_key(0x44)
        self.assertEqual(self.inputs, [(1, (0x20, 0x8)), (1, (0x20, 0xA))])

    def test_background_window_input_is_refused(self):
        m = self.mouse()
        m.foreground = lambda: False
        with self.assertRaises(PermissionError):
            m.tap_key(0x44)
        with self.assertRaises(PermissionError):
            m.button(True)
        with self.assertRaises(PermissionError):
            m.move_to((600, 500), STATE)

    def test_right_click_cancel_targets_safe_world_center(self):
        m = self.mouse()
        m.cancel_skill(STATE)
        self.assertEqual(
            self.cursor, [(round(100 + (245 + 684) / 2 * 1.5), round(200 + (155 + 518) / 2 * 1.5))]
        )
        self.assertEqual(self.inputs, [(0, 0x8), (0, 0x10)])


class FakeGame:
    def __init__(self, engine, state):
        self.engine = engine
        self.snapshot = state
        self.calls = 0
        self.closed = False

    def state(self):
        self.calls += 1
        if self.calls >= 2:
            self.engine.closed = True  # stop after one full loop iteration
        return dict(self.snapshot)

    def terrain(self, state):
        raise RuntimeError("terrain not ready")

    def close(self):
        self.closed = True


class FakeMouse:
    def __init__(self, hwnd):
        self.held = False
        self.released = 0
        self.flushed = 0

    def button(self, down):
        self.held = down
        self.released += not down

    def flush_releases(self):
        self.flushed += 1

    def foreground(self):
        return True


class EngineRunTests(unittest.TestCase):
    def run_engine(self, commands=()):
        snapshot = dict(
            STATE,
            world=1,
            root=1,
            actor=2,
            phase=0,
            pressure=0.0,
            progress=0.0,
            band=80,
            life=10,
            drill_equipped=True,
            crazy_active=False,
            crazy_remaining_ms=0,
            gauge_visible=False,
            actor_phase=0,
        )
        events = queue.Queue()
        engine = macro.Engine(events)
        engine.mode = "drill"
        for command in commands:
            engine.commands.put(command)
        fake_u = SimpleNamespace(IsWindow=lambda h: 1, SetForegroundWindow=lambda h: 1)
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "status.json"
            with (
                patch.object(macro, "find_game", return_value=(5, 6)),
                patch.object(macro, "Game", lambda pid: FakeGame(engine, snapshot)),
                patch.object(macro, "Mouse", FakeMouse),
                patch.object(macro, "u", fake_u),
                patch.object(macro, "STATUS_FILE", log),
            ):
                engine.run()
            report = json.loads(log.read_text(encoding="utf-8"))
        drained = []
        while not events.empty():
            drained.append(events.get())
        return engine, report, drained

    def test_one_loop_writes_status_report_and_cleans_up(self):
        engine, report, events = self.run_engine()
        self.assertTrue(engine.game.closed)
        self.assertGreaterEqual(engine.mouse.released, 1)
        self.assertNotIn("error", report)
        for key in (
            "running",
            "mode",
            "message",
            "attempts",
            "target_index",
            "manual_input_guard",
            "last_stop",
            "stop_history",
            "pickup_target",
            "completions_per_minute",
            "drill_portal_regions",
            "drill_health",
            "drill_health_events",
            "drill_wait_reason",
            "overlay",
            "target_count",
            "surveyed_sites",
            "skipped",
            "mouse_held",
            "pickups",
            "collecting",
            "loot_skipped",
            "mode_restores",
            "overlay_pid",
            "time",
            "position",
            "hunt_stage",
            "hunt_kills",
            "drill_defending",
            "drill_defense_stage",
            "drill_defense_last_return",
        ):
            self.assertIn(key, report)
        self.assertEqual(
            (report["running"], report["mode"], report["position"]), (False, "drill", [600, 500])
        )
        self.assertIn(("message", "지형 준비 대기 · 시작할 때 자동으로 다시 확인합니다."), events)
        self.assertTrue(any(kind == "state" for kind, _ in events))

    def test_queued_commands_are_processed_before_reading_state(self):
        engine, report, events = self.run_engine([("pause", None)])
        self.assertEqual(report["message"], "정지 — 마우스 버튼 해제됨")

    def test_unknown_legacy_commands_are_ignored(self):
        engine, report, events = self.run_engine([("keys", None)])
        self.assertNotIn("error", report)

    def test_fatal_error_is_written_to_status(self):
        engine = macro.Engine(queue.Queue())
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "status.json"
            with (
                patch.object(macro, "find_game", side_effect=RuntimeError("no window")),
                patch.object(macro, "STATUS_FILE", log),
            ):
                engine.run()
            report = json.loads(log.read_text(encoding="utf-8"))
        self.assertFalse(report["running"])
        self.assertIn("no window", report["error"])


class GuiSmokeTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"no display: {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def engine(self):
        return SimpleNamespace(
            commands=queue.Queue(),
            events=queue.Queue(),
            notify=lambda text: None,
            mode="drill",
            running=False,
            input_guard=None,
            overlay_info={},
            hunt_editor_open=False,
            hunt_editor_error="",
            hunter=SimpleNamespace(skill_catalog=[]),
        )

    def test_overlay_buttons_queue_engine_commands(self):
        import trickster_helper.ui.overlay

        e = self.engine()
        overlay = trickster_helper.ui.overlay.GameOverlay(self.root, e)
        self.assertTrue(e.overlay_hwnd)
        overlay.activity("drill")
        overlay.activity("hunt", 3)
        self.assertEqual(
            [e.commands.get(), e.commands.get()], [("activity", ("drill", None)), ("activity", ("hunt", 3))]
        )
        overlay.update({"pickups": 1})
        self.assertEqual(overlay.snapshot, {"pickups": 1})
        overlay.set_visible(False)
        self.assertFalse(overlay.visible)

    def test_hunt_editor_opens_once(self):
        import trickster_helper.ui.hunt_editor

        e = self.engine()
        trickster_helper.ui.hunt_editor.show_hunt_editor(self.root, e)
        self.assertEqual(e.hunt_editor_error, "")
        self.assertTrue(e.hunt_editor_open)
        first = e.hunt_editor
        trickster_helper.ui.hunt_editor.show_hunt_editor(self.root, e)
        self.assertIs(e.hunt_editor, first)

    def test_main_window_helpers(self):
        from trickster_helper.ui import app

        self.assertEqual(app.start_label("drill", {}), "자동 드릴 시작")
        self.assertEqual(app.start_label("drill", {"running": True, "mode": "drill"}), "자동 드릴 정지")
        self.assertEqual(app.start_label("hunt", {"running": True, "mode": "drill"}), "자동 사냥 시작")
        hunt = dict(
            mode="hunt", hunt_kills=3, pickups=2, hunt_visible_monsters=4, health=dict(hp=1, max_hp=2)
        )
        self.assertEqual(app.metrics_text(hunt), "사냥 3마리 · 수집 2 · 몬스터 4 · HP 1/2 · MP ?/?")
        drill = dict(
            mode="drill",
            crazy_active=False,
            pressure=12.0,
            surveyed_sites=5,
            target_count=1200,
            skipped=1,
            pickups=0,
        )
        self.assertEqual(
            app.metrics_text(drill), "순회 확인 5/1,200곳 · 보류 1곳 · 수집 0 · 일반 게이지 12.0/200"
        )


if __name__ == "__main__":
    unittest.main()
