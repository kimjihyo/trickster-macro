import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trickster_helper.keymap import KeyMapper, should_pause_mouse, validate


class KeymapTests(unittest.TestCase):
    def make(self):
        m = object.__new__(KeyMapper)
        m.rules = {49: 112}
        m.enabled = True
        m.error = ""
        m.held = {}
        m.toggle_held = False
        m.count = 0
        self.sent = []
        self.paused = []
        m.send = lambda vk, up=False: self.sent.append((vk, up))
        m.pause = lambda: self.paused.append(True)
        m.game_foreground = lambda: True
        m.u = SimpleNamespace(GetAsyncKeyState=lambda vk: 0)
        return m

    def test_map_press_release(self):
        m = self.make()
        self.assertTrue(m.event(49, True, False))
        self.assertTrue(m.event(49, False, False))
        self.assertEqual(self.sent, [(112, False), (112, True)])

    def test_other_app_passthrough(self):
        m = self.make()
        m.game_foreground = lambda: False
        self.assertFalse(m.event(49, True, False))
        self.assertEqual(self.sent, [])

    def test_injected_input_passthrough(self):
        m = self.make()
        self.assertFalse(m.event(49, True, True))
        self.assertEqual(self.sent, [])

    def test_chat_disables_and_pauses(self):
        m = self.make()
        m.event(49, True, False)
        self.assertFalse(m.event(13, True, False))
        self.assertFalse(m.enabled)
        self.assertTrue(self.paused)
        self.assertEqual(self.sent[-1], (112, True))

    def test_release_after_focus_change(self):
        m = self.make()
        m.event(49, True, False)
        m.game_foreground = lambda: False
        self.assertTrue(m.event(49, False, False))
        self.assertEqual(self.sent[-1], (112, True))

    def test_modifier_passthrough(self):
        m = self.make()
        m.u.GetAsyncKeyState = lambda vk: 0x8000 if vk == 0x11 else 0
        self.assertFalse(m.event(49, True, False))
        self.assertFalse(self.sent)
        m.u.GetAsyncKeyState = lambda vk: 0
        self.assertFalse(m.event(49, False, False))
        self.assertFalse(self.sent)

    def test_toggle_debounces(self):
        m = self.make()
        m.event(0x7B, True, False)
        self.assertFalse(m.enabled)
        m.event(0x7B, True, False)
        self.assertFalse(m.enabled)
        m.event(0x7B, False, False)
        m.event(0x7B, True, False)
        self.assertTrue(m.enabled)

    def test_conflicting_and_reserved_keys_rejected(self):
        for rows in [[(49, 112), (49, 113)], [(13, 112)], [(49, 121)]]:
            with self.assertRaises(ValueError):
                validate(rows)

    def test_bidirectional_swap_has_no_injection_loop(self):
        m = self.make()
        m.rules = validate(
            [(0x31 + i, 0x70 + i) for i in range(9)] + [(0x70 + i, 0x31 + i) for i in range(9)]
        )
        for src, dst in m.rules.items():
            self.sent.clear()
            self.assertTrue(m.event(src, True, False))
            self.assertFalse(m.event(dst, True, True))
            self.assertTrue(m.event(src, False, False))
            self.assertEqual(self.sent, [(dst, False), (dst, True)])

    def test_menu_key_pauses_macro(self):
        m = self.make()
        self.assertFalse(m.event(0x49, True, False))
        self.assertTrue(self.paused)

    def test_remapped_menu_key_does_not_pause(self):
        m = self.make()
        m.rules = {0x49: 0x70}
        self.assertTrue(m.event(0x49, True, False))
        self.assertFalse(self.paused)

    def test_world_and_overlay_clicks_do_not_trigger_hud_guard(self):
        self.assertFalse(should_pause_mouse(0, True, False, True))
        self.assertFalse(should_pause_mouse(0, True, True, False))
        self.assertFalse(should_pause_mouse(1, True, False, False))
        self.assertTrue(should_pause_mouse(0, True, False, False))


if __name__ == "__main__":
    unittest.main()
