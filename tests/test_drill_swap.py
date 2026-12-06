"""Automatic drill replacement from the inventory when durability reaches 0."""

import unittest
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import test_drill_flow
from test_memory_parsers import BASE, FakeMemory, make_game
from trickster_helper.game.inventory import (
    DRILL_TAB,
    best_drill,
    read_inventory,
    rows_to_show,
    slot_center,
)
from trickster_helper.win32.input import Mouse

ROOT, MANAGER, HOLDER, WINDOW, TABS, GRID, LIST = (
    0x100000,
    0x200000,
    0x300000,
    0x310000,
    0x320000,
    0x330000,
    0x340000,
)


ITEM_NAMES = {8000: "증정용 기본드릴", 8008: "카오스 드릴", 8220: "그랜드 드릴"}


def lay_out_inventory(
    m,
    items,
    *,
    visible=True,
    origin=(147, 255),
    list_ptr=LIST,
    path=(0x17C, 0x10C),
    size=(280, 358),
    shape=(7, 8),
    scroll=0,
):
    """Inventory window as measured on the analyzed build (2026-12-06)."""
    m.u32(ROOT + 0x570, MANAGER)
    m.u32(MANAGER + 0x1BFC, HOLDER)
    m.u32(HOLDER, BASE + 0xA0A86C)
    m.u32(HOLDER + 0x4C8, WINDOW)
    m.u32(WINDOW, BASE + 0xA61BA4, 0x36389 if visible else 0x3418A)
    m.h16(WINDOW + 0x58, *origin, *size)
    m.u32(WINDOW + path[0], TABS)
    m.u32(TABS, BASE + 0xA00000)  # some UI object
    m.u32(TABS + path[1], GRID)
    m.u32(GRID, BASE + 0xA3178C)
    m.h16(GRID + 0x58, 6, 42, 266, 288)
    m.h16(GRID + 0x1E8, *shape, 36, 36)
    m.h16(GRID + 0x1F6, scroll)
    m.u32(GRID + 0x1FC, list_ptr, 0, len(items))
    for i, (index, item_id, category, level, life) in enumerate(items):
        item = 0x400000 + i * 0x100
        param = 0x500000 + i * 0x100
        m.u32(list_ptr + 20 * i, item)
        m.i32(list_ptr + 20 * i + 4, index, i - 1, i + 1, index)
        m.u32(item, BASE + (0x9CB56C if category in (6, 49) else 0x9CB494))
        m.u32(item + 0x24, param)
        m.i32(item + 0x28, life)
        m.i32(param, item_id, 0, 0, category)
        m.u32(param + 0x14, param + 0x80)
        m.put(param + 0x80, ITEM_NAMES.get(item_id, "").encode("cp949") + bytes(0x80))
        m.i32(param + 0x50, level)


class InventoryParserTests(unittest.TestCase):
    def test_scrolled_grid_shifts_visible_cells_and_click_points(self):
        # Live 2026-12-06 (기타, 79 items, 12 rows): +0x1F6 is the first row
        # shown; cell numbers stay absolute while scrolling.
        m = FakeMemory()
        lay_out_inventory(m, [(10, 8008, 6, 80, 400), (60, 8220, 6, 100, 9)], shape=(7, 12), scroll=2)
        inv = read_inventory(make_game(m), ROOT)
        self.assertEqual(inv["scroll"], 2)
        self.assertEqual([s["visible"] for s in inv["slots"]], [False, True])
        # cell 60 = row 8, column 4; with two rows scrolled away it shows on row 6
        self.assertEqual(slot_center(inv, 60), (147 + 6 + 4 * 36 + 18, 255 + 42 + 6 * 36 + 18))
        self.assertEqual(rows_to_show(inv, 10), -1)
        self.assertEqual(rows_to_show(inv, 60), 0)
        self.assertEqual(rows_to_show(inv, 78), 2)  # row 11; rows 2-9 show

    def test_impossible_scroll_value_is_rejected(self):
        m = FakeMemory()
        lay_out_inventory(m, [], shape=(7, 12), scroll=5)  # at most 12 - 8 = 4
        with self.assertRaises(RuntimeError):
            read_inventory(make_game(m), ROOT)

    def test_visible_rows_come_from_the_grid_height_not_the_row_count(self):
        # Live 2026-12-06: 기타 held 79 items and +0x1EA said 12 rows, but
        # the grid shows 8 (288 px / 36). Cells 56+ are below the fold.
        m = FakeMemory()
        lay_out_inventory(m, [(10, 8008, 6, 80, 400), (60, 8220, 6, 100, 9)], shape=(7, 12))
        inv = read_inventory(make_game(m), ROOT)
        self.assertEqual(inv["grid"][3], 8)
        self.assertEqual(inv["total_rows"], 12)
        self.assertEqual([s["visible"] for s in inv["slots"]], [True, False])

    def test_reads_window_rect_and_drill_slots(self):
        m = FakeMemory()
        lay_out_inventory(m, [(0, 8000, 6, 1, 50), (1, 8220, 6, 100, 800), (9, 8008, 6, 80, 400)])
        inv = read_inventory(make_game(m), ROOT)
        self.assertTrue(inv["open"])
        self.assertEqual(inv["rect"], (147, 255, 280, 358))
        self.assertEqual(
            [(s["index"], s["id"], s["category"], s["level"], s["life"]) for s in inv["slots"]],
            [(0, 8000, 6, 1, 50), (1, 8220, 6, 100, 800), (9, 8008, 6, 80, 400)],
        )
        self.assertEqual([s["name"] for s in inv["slots"]], ["증정용 기본드릴", "그랜드 드릴", "카오스 드릴"])
        # cell 9 = row 1, column 2 of the 7-wide grid
        self.assertEqual(slot_center(inv, 9), (147 + 6 + 2 * 36 + 18, 255 + 42 + 36 + 18))

    def test_closed_window_is_reported_closed(self):
        m = FakeMemory()
        lay_out_inventory(m, [], visible=False)
        self.assertFalse(read_inventory(make_game(m), ROOT)["open"])

    def test_closed_window_with_stale_size_and_grid_still_reads_as_closed(self):
        # Live 2026-12-06: while closed, the size can be off and the grid
        # pointer holds garbage; only the open bit matters until it opens.
        m = FakeMemory()
        lay_out_inventory(m, [], visible=False)
        m.h16(WINDOW + 0x58, 0, 0, 0, 0)
        m.u32(GRID, BASE + 0x123456)
        inv = read_inventory(make_game(m), ROOT)
        self.assertFalse(inv["open"])
        self.assertEqual(inv["slots"], [])

    def test_open_window_with_unreadable_size_is_rejected(self):
        m = FakeMemory()
        lay_out_inventory(m, [])
        m.h16(WINDOW + 0x58, 147, 255, 0, 358)
        with self.assertRaises(RuntimeError):
            read_inventory(make_game(m), ROOT)

    def test_grid_found_where_it_hung_live_later(self):
        # Live 2026-12-06 (second session): window +0x17C held 0x779a7fff and
        # the grid hung at +0x110 -> +0x4E4. The fixed path failed every swap.
        m = FakeMemory()
        lay_out_inventory(m, [(3, 8008, 6, 80, 400)], path=(0x110, 0x4E4))
        m.u32(WINDOW + 0x17C, 0x779A7FFF)
        inv = read_inventory(make_game(m), ROOT)
        self.assertEqual([s["id"] for s in inv["slots"]], [8008])

    def test_grid_at_an_unknown_place_is_found_by_its_vtable(self):
        m = FakeMemory()
        m.put(WINDOW, bytes(0x600))  # whole objects are readable, as on the heap
        m.put(TABS, bytes(0x600))
        lay_out_inventory(m, [(3, 8008, 6, 80, 400)], path=(0x48, 0x2A0))
        inv = read_inventory(make_game(m), ROOT)
        self.assertEqual([s["id"] for s in inv["slots"]], [8008])

    def test_window_size_and_grid_shape_are_read_not_assumed(self):
        # Players' inventory windows differ: use the size and shape in memory.
        m = FakeMemory()
        lay_out_inventory(m, [(9, 8008, 6, 80, 400), (85, 8220, 6, 100, 9)], size=(320, 430), shape=(8, 10))
        inv = read_inventory(make_game(m), ROOT)
        self.assertEqual(inv["rect"], (147, 255, 320, 430))
        self.assertEqual(slot_center(inv, 9), (147 + 6 + 1 * 36 + 18, 255 + 42 + 36 + 18))
        self.assertEqual([s["visible"] for s in inv["slots"]], [True, False])
        self.assertEqual(best_drill(inv["slots"])["id"], 8220)  # off-screen, but the swap scrolls

    def test_wrong_vtable_or_grid_shape_is_rejected(self):
        m = FakeMemory()
        lay_out_inventory(m, [])
        m.u32(GRID, BASE + 0x123456)
        with self.assertRaises(RuntimeError):
            read_inventory(make_game(m), ROOT)
        m = FakeMemory()
        lay_out_inventory(m, [])
        m.h16(GRID + 0x1E8, 0, 8, 36, 36)
        with self.assertRaises(RuntimeError):
            read_inventory(make_game(m), ROOT)

    def test_implausible_slot_count_is_rejected(self):
        m = FakeMemory()
        lay_out_inventory(m, [])
        m.u32(GRID + 0x204, 5000)
        with self.assertRaises(RuntimeError):
            read_inventory(make_game(m), ROOT)

    def test_best_drill_prefers_level_then_durability_and_skips_worn_out(self):
        slots = [
            dict(index=0, category=6, level=100, life=0, kind="drill"),
            dict(index=1, category=6, level=80, life=10, kind="drill"),
            dict(index=2, category=6, level=80, life=300, kind="drill"),
            dict(index=3, category=10, level=120, life=5, kind="use"),
            dict(index=60, category=6, level=200, life=5, kind="drill", visible=False),
        ]
        # an off-screen drill is still the best: the swap scrolls to it
        self.assertEqual(best_drill(slots)["index"], 60)
        self.assertEqual(best_drill(slots[:4])["index"], 2)
        self.assertIsNone(best_drill(slots[:1]))


class FakeInventory:
    """Inventory the swap reads; clicks and keys drive it like the client."""

    def __init__(self, drills):
        self.open = False
        self.tab = "use"
        self.drills = drills  # (index, level, life)
        self.rect = (147, 255, 280, 358)
        self.scroll = 0

    def snapshot(self):
        first, last = self.scroll * 7, (self.scroll + 8) * 7
        slots = (
            [
                dict(
                    index=i,
                    id=8000 + i,
                    name=f"드릴{i}호",
                    category=6,
                    level=lv,
                    life=life,
                    kind="drill",
                    visible=first <= i < last,
                )
                for i, lv, life in self.drills
            ]
            if self.tab == "drill"
            else [dict(index=0, id=2002, category=10, level=1, life=40, kind="use", visible=True)]
        )
        return dict(open=self.open, rect=self.rect, grid=(6, 42, 7, 8, 36), scroll=self.scroll, slots=slots)


class SwapMouse(test_drill_flow.Mouse):
    def __init__(self, inventory, state):
        super().__init__()
        self.inventory = inventory
        self.state = state
        self.ui_clicks = []

    def tap_key(self, key):
        super().tap_key(key)
        if key == 0x49:
            self.inventory.open = not self.inventory.open

    def wheel_ui(self, point, bounds, state, notches):
        self.wheels = getattr(self, "wheels", []) + [notches]
        top = max((i for i, _, _ in self.inventory.drills), default=0) // 7
        self.inventory.scroll = max(0, min(max(0, top - 7), self.inventory.scroll + notches))
        return True

    def click_ui(self, point, bounds, state, *, double=False):
        self.ui_clicks.append((point, double))
        inv = self.inventory
        x, y, _, _ = inv.rect
        if point == (x + DRILL_TAB[0], y + DRILL_TAB[1]):
            inv.tab = "drill"
        elif double:
            for index, _, life in inv.drills:
                snap = inv.snapshot()
                shown = any(s["index"] == index and s["visible"] for s in snap["slots"])
                if shown and point == slot_center(snap, index):
                    self.state.update(equipped_drill=0x9000 + index, life=life, drill_swap_pending=True)
        return True


class SwapFlow(unittest.TestCase):
    def make(self, drills):
        self.case = test_drill_flow.DrillFlow()
        e = self.case.make()
        s = self.case.state
        e.pending = None
        e.drill_seen = 0x9999
        s.update(life=0, equipped_drill=0x9999, drill_swap_pending=False)
        self.inv = FakeInventory(drills)
        e.mouse = SwapMouse(self.inv, s)
        e.game.inventory = lambda root: self.inv.snapshot()
        return e, s

    def run_until(self, e, start, stop, step=0.1):
        t = start
        while t <= stop:
            self.case.tick(e, round(t, 3))
            t += step

    def test_empty_drill_is_replaced_with_highest_level_and_inventory_closed(self):
        e, s = self.make([(0, 1, 50), (3, 100, 800), (5, 80, 400)])
        with self.assertLogs("trickster_helper", "INFO") as captured:
            self.run_until(e, 10, 14)
        done = [line for line in captured.output if "드릴 교체 완료" in line]
        self.assertEqual(len(done), 1)
        self.assertIn("드릴3호", done[0])  # the drill's name, not its id
        self.assertNotIn("8003", done[0])
        self.assertEqual(e.drill_swap.last["name"], "드릴3호")
        self.assertEqual(e.mouse.keys[:2], [0x49, 0x49])  # open, then close
        x, y = 147, 255
        self.assertEqual(e.mouse.ui_clicks[0], ((x + 130, y + 32), False))
        self.assertEqual(e.mouse.ui_clicks[1], ((x + 6 + 3 * 36 + 18, y + 42 + 18), True))
        self.assertFalse(self.inv.open)
        self.assertEqual(s["equipped_drill"], 0x9003)
        self.assertTrue(e.running)
        self.assertNotIn("교체 대기", e.wait_reason)
        self.assertEqual(e.drill_swaps, 1)

    def test_best_drill_below_the_visible_rows_is_scrolled_into_view(self):
        e, s = self.make([(2, 1, 50), (64, 100, 800)])  # row 9 of 10
        self.run_until(e, 10, 14)
        self.assertEqual(e.mouse.wheels, [2])
        self.assertEqual(s["equipped_drill"], 0x9000 + 64)
        self.assertFalse(self.inv.open)

    def test_inventory_already_open_is_not_toggled_shut_first(self):
        e, s = self.make([(2, 100, 800)])
        self.inv.open = True
        self.run_until(e, 10, 14)
        self.assertEqual(e.mouse.keys.count(0x49), 1)
        self.assertFalse(self.inv.open)
        self.assertEqual(s["equipped_drill"], 0x9002)

    def test_no_usable_drill_closes_inventory_and_falls_back_to_waiting(self):
        e, s = self.make([(0, 100, 0)])
        self.run_until(e, 10, 14)
        self.assertFalse(self.inv.open)
        self.assertEqual(e.mouse.keys.count(0x49), 2)
        self.assertFalse(any(double for _, double in e.mouse.ui_clicks))
        self.assertIn("교체할 드릴", e.text)
        self.assertTrue(e.running)
        # no second attempt (no inventory flapping) while nothing changed
        self.run_until(e, 14.1, 30)
        self.assertEqual(e.mouse.keys.count(0x49), 2)

    def test_equip_that_never_lands_times_out_and_closes(self):
        e, s = self.make([(1, 100, 800)])
        e.mouse.click_ui = lambda point, bounds, state, double=False: (
            self.inv.__setattr__("tab", "drill") or True
        )
        self.run_until(e, 10, 16)
        self.assertFalse(self.inv.open)
        self.assertEqual(s["equipped_drill"], 0x9999)
        self.assertTrue(e.running)
        self.assertIn("드릴", e.text)

    def test_repeated_failures_wait_between_attempts(self):
        # Log 2026-12-06 16:01: after the first 30 s wait, every later attempt
        # retried at once (every 0.6 s) and flooded the log.
        e, s = self.make([(1, 100, 800)])
        reads = []

        def broken(root):
            reads.append(root)
            raise RuntimeError("인벤토리 창 크기가 예상과 다릅니다.")

        e.game.inventory = broken
        self.run_until(e, 10, 100, step=0.5)
        self.assertLessEqual(len(reads), 4)  # t=10, ~40, ~70, ~100
        self.assertTrue(e.running)

    def test_inventory_closed_mid_swap_aborts_without_clicking(self):
        e, s = self.make([(1, 100, 800)])
        mouse = e.mouse
        original = mouse.click_ui

        def click(point, bounds, state, double=False):
            ok = original(point, bounds, state, double=double)
            self.inv.open = False  # player closed it right after the tab click
            return ok

        mouse.click_ui = click
        self.run_until(e, 10, 14)
        self.assertFalse(any(double for _, double in mouse.ui_clicks))
        self.assertEqual(s["equipped_drill"], 0x9999)
        self.assertTrue(e.running)

    def test_inventory_read_error_aborts_without_stopping(self):
        e, s = self.make([(1, 100, 800)])

        def broken(root):
            raise RuntimeError("인벤토리 구조 검증 실패")

        e.game.inventory = broken
        self.run_until(e, 10, 12)
        self.assertTrue(e.running)
        self.assertFalse(e.mouse.ui_clicks)


class UiClickGuardTests(unittest.TestCase):
    def mouse(self):
        m = Mouse(7)
        m.foreground = lambda: True
        m.covered = lambda screen: False
        m.screen_point = lambda world, state: (int(world[0]), int(world[1]))
        return m

    def test_point_outside_window_is_refused_without_input(self):
        m = self.mouse()
        state = dict(camera=(0, 0), render=(1024, 768))
        with patch("trickster_helper.win32.input.u") as user32:
            self.assertFalse(m.click_ui((100, 100), (147, 255, 280, 358), state))
            user32.SendInput.assert_not_called()
            user32.SetCursorPos.assert_not_called()

    def test_covered_point_is_refused(self):
        m = self.mouse()
        m.covered = lambda screen: True
        state = dict(camera=(0, 0), render=(1024, 768))
        with patch("trickster_helper.win32.input.u") as user32:
            self.assertFalse(m.click_ui((200, 300), (147, 255, 280, 358), state))
            user32.SendInput.assert_not_called()

    def test_double_click_sends_two_presses_inside_window(self):
        m = self.mouse()
        state = dict(camera=(10, 20), render=(1024, 768))
        presses = []
        m.button = lambda down: presses.append(down)
        with (
            patch("trickster_helper.win32.input.u") as user32,
            patch("trickster_helper.win32.input.time.sleep"),
        ):
            user32.SetCursorPos.return_value = 1
            self.assertTrue(m.click_ui((200, 300), (147, 255, 280, 358), state, double=True))
            user32.SetCursorPos.assert_called_once_with(210, 320)
        self.assertEqual(presses, [False, True, False, True, False])


if __name__ == "__main__":
    unittest.main()
