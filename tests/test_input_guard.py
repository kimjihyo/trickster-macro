"""InputGuard: ESC stops, chat/menu keys and HUD clicks pause, nothing is swallowed."""

import unittest
from types import SimpleNamespace

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
from trickster_helper.input_guard import ESC, InputGuard, should_pause_mouse


class KeyboardTests(unittest.TestCase):
    def make(self, owner="game", modifiers=()):
        self.stops = []
        self.pauses = []
        guard = InputGuard(stop=self.stops.append, pause=self.pauses.append, start=False)
        guard.foreground_owner = lambda: owner
        guard.u = SimpleNamespace(GetAsyncKeyState=lambda vk: 0x8000 if vk in modifiers else 0)
        return guard

    def test_esc_in_game_stops_without_swallowing_the_key(self):
        guard = self.make()
        self.assertFalse(guard.event(ESC, True, False))
        self.assertEqual(self.stops, ["ESC"])
        self.assertEqual(self.pauses, [])

    def test_esc_in_helper_window_also_stops(self):
        guard = self.make(owner="helper")
        guard.event(ESC, True, False)
        self.assertEqual(self.stops, ["ESC"])

    def test_esc_in_other_apps_is_ignored(self):
        guard = self.make(owner=None)
        guard.event(ESC, True, False)
        self.assertEqual(self.stops, [])

    def test_key_release_and_injected_input_are_ignored(self):
        guard = self.make()
        guard.event(ESC, False, False)
        guard.event(ESC, True, True)  # the helper's own SendInput
        guard.event(0x0D, True, True)
        self.assertEqual((self.stops, self.pauses), ([], []))

    def test_chat_enter_pauses(self):
        guard = self.make()
        self.assertFalse(guard.event(0x0D, True, False))
        self.assertEqual(self.pauses, ["채팅 입력"])
        self.assertEqual(guard.last_input_reason, "채팅 입력")

    def test_menu_keys_pause_unless_modified(self):
        guard = self.make()
        guard.event(0x49, True, False)
        self.assertEqual(self.pauses, ["메뉴 키 I"])
        modified = self.make(modifiers=(0x11,))
        modified.event(0x49, True, False)
        self.assertEqual(self.pauses, [])

    def test_ordinary_keys_and_other_apps_do_nothing(self):
        guard = self.make()
        guard.event(0x31, True, False)  # skill slot 1
        self.assertEqual(self.pauses, [])
        self.assertGreater(guard.last_physical_input, 0)
        elsewhere = self.make(owner=None)
        elsewhere.event(0x0D, True, False)
        self.assertEqual(self.pauses, [])


class MouseTests(unittest.TestCase):
    def test_world_and_overlay_clicks_do_not_trigger_hud_guard(self):
        self.assertFalse(should_pause_mouse(0, True, False, True))
        self.assertFalse(should_pause_mouse(0, True, True, False))
        self.assertFalse(should_pause_mouse(1, True, False, False))
        self.assertFalse(should_pause_mouse(0, False, False, False))
        self.assertTrue(should_pause_mouse(0, True, False, False))

    def test_hud_click_requests_pause(self):
        pauses = []
        guard = InputGuard(stop=lambda r: None, pause=pauses.append, start=False)
        guard.game_foreground = lambda: True
        guard.u = SimpleNamespace(
            GetAncestor=lambda hwnd, flag: 5,
            WindowFromPoint=lambda point: 5,
            IsWindowVisible=lambda hwnd: False,
        )
        guard.mouse_event(SimpleNamespace(x=10, y=10), 0)
        self.assertEqual(pauses, ["HUD 직접 클릭"])
        self.assertTrue(guard.last_mouse_event["pause_requested"])


if __name__ == "__main__":
    unittest.main()
