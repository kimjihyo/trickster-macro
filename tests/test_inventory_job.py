"""Inventory requests from the app / MCP: list a tab, use an item N times."""

import queue
import unittest
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import test_drill_flow
from trickster_helper.game.inventory import TABS, slot_center
from trickster_helper.inventory_job import InventoryJob

RECT = (147, 255, 280, 358)


class Bag:
    """The client's inventory window: tabs, 7x8 visible cells, wheel scroll."""

    def __init__(self, tabs, *, tab="equip"):
        self.tabs = tabs  # name -> [dict(index, name, kind, life)]
        self.tab = tab
        self.open = False
        self.scroll = 0
        self.refuse = False  # double-clicks do nothing (cooldown)
        self.faults = {}  # nth double-click -> "hold" | "other" | "two"
        self.doubles = 0
        self.held = None  # item picked up onto the cursor
        self.glitch_reads = set()  # snapshot numbers that miss the target (mid-update)
        self.reads = 0
        self.now = 0

    def total_rows(self):
        top = max((s["index"] for s in self.tabs[self.tab]), default=0)
        return max(8, top // 7 + 1)

    def snapshot(self):
        self.reads += 1
        first, last = self.scroll * 7, (self.scroll + 8) * 7
        slots = [
            dict(s, id=1000 + s["index"], category=10, level=1, visible=first <= s["index"] < last)
            for s in self.tabs[self.tab]
            if not (self.reads in self.glitch_reads and s["name"] == "500 겔더 쿠폰")
        ]
        return dict(
            open=self.open,
            rect=RECT,
            grid=(6, 42, 7, 8, 36),
            total_rows=self.total_rows(),
            scroll=self.scroll,
            slots=slots,
        )


class BagMouse(test_drill_flow.Mouse):
    def __init__(self, bag):
        super().__init__()
        self.bag = bag
        self.ui = []
        self.wheels = []

    def tap_key(self, key):
        super().tap_key(key)
        if key == 0x49:
            self.bag.open = not self.bag.open
            self.bag.scroll = 0

    def wheel_ui(self, point, bounds, state, notches):
        self.wheels.append(notches)
        bag = self.bag
        bag.scroll = max(0, min(bag.total_rows() - 8, bag.scroll + notches))
        return True

    def click_ui(self, point, bounds, state, *, double=False):
        self.ui.append((point, double))
        bag = self.bag
        self.times = getattr(self, "times", []) + [(bag.now, double)]
        if not double and bag.held:
            snap = bag.snapshot()
            item = bag.held
            if point == slot_center(snap, item["index"]):
                bag.tabs[bag.tab].append(item)
                bag.held = None
            return True
        for name, tab in TABS.items():
            if point == (RECT[0] + tab[0], RECT[1] + tab[1]):
                bag.tab, bag.scroll = name, 0
                return True
        if double:
            bag.doubles += 1
            fault = bag.faults.get(bag.doubles)
            items = bag.tabs[bag.tab]
            target = next((s for s in items if point == slot_center(bag.snapshot(), s["index"])), None)
            if fault == "hold" and target:
                items.remove(target)
                bag.held = target
                return True
            if fault == "other":
                wing = next(s for s in items if s is not target)
                wing["life"] -= 1
                return True
            if fault == "two" and target:
                target["life"] -= 2
                return True
        if double and not bag.refuse:
            snap = bag.snapshot()
            for slot in snap["slots"]:
                if slot["visible"] and point == slot_center(snap, slot["index"]):
                    item = next(s for s in bag.tabs[bag.tab] if s["index"] == slot["index"])
                    item["life"] -= 1
                    if item["life"] <= 0:
                        bag.tabs[bag.tab].remove(item)
        return True


def coupons(**extra):
    use = [
        dict(index=0, name="핑크포션C", kind="use", life=58),
        dict(index=37, name="100 겔더 쿠폰", kind="use", life=4),
        dict(index=38, name="500 겔더 쿠폰", kind="use", life=86),
    ]
    tabs = dict(use=use, equip=[], drill=[], pet=[], etc=[])
    tabs.update(extra)
    return tabs


class JobCase(unittest.TestCase):
    def make(self, tabs, **bag):
        self.case = test_drill_flow.DrillFlow()
        e = self.case.make()
        self.bag = Bag(tabs, **bag)
        e.mouse = BagMouse(self.bag)
        e.game.inventory = lambda root: self.bag.snapshot()
        e.game.state = lambda: self.case.state
        e.focus_game = lambda timeout=1.5: True
        return e

    def run_job(self, e, spec, start=10.0, stop=60.0, step=0.05):
        e.begin_job(spec)
        t = start
        while e.job is not None and t <= stop:
            self.bag.now = round(t, 3)
            e.tick_job(self.case.state, round(t, 3))
            t += step
        return e.jobs[spec["id"]]


class UseItemTests(JobCase):
    def test_uses_the_named_item_n_times_and_closes_the_inventory(self):
        e = self.make(coupons())
        status = self.run_job(e, dict(id="a", kind="use", name="500 겔더 쿠폰", count=3))
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["used"], 3)
        self.assertEqual(self.bag.tabs["use"][2]["life"], 83)
        self.assertEqual(e.mouse.keys, [0x49, 0x49])  # opened, then closed
        self.assertFalse(self.bag.open)
        self.assertEqual(e.mouse.ui[0], ((147 + 62, 255 + 32), False))  # the 사용 tab
        self.assertEqual(sum(double for _, double in e.mouse.ui), 3)

    def test_spaces_in_the_name_do_not_matter(self):
        e = self.make(coupons())
        status = self.run_job(e, dict(id="a", kind="use", name="500겔더쿠폰", count=1))
        self.assertEqual((status["state"], status["used"]), ("done", 1))

    def test_item_below_the_visible_rows_is_scrolled_into_view(self):
        tabs = coupons()
        tabs["use"].append(dict(index=75, name="귀환날개(고스트블루)", kind="use", life=2))  # row 10
        e = self.make(tabs)
        status = self.run_job(e, dict(id="a", kind="use", name="귀환날개(고스트블루)", count=1))
        self.assertEqual((status["state"], status["used"]), ("done", 1))
        self.assertEqual(e.mouse.wheels, [3])  # rows 0-7 show; row 10 needs three

    def test_unknown_name_fails_with_similar_names(self):
        e = self.make(coupons())
        status = self.run_job(e, dict(id="a", kind="use", name="겔더 쿠폰", count=1))
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["used"], 0)
        self.assertIn("500 겔더 쿠폰", status["candidates"])
        self.assertIn("100 겔더 쿠폰", status["candidates"])
        self.assertFalse(any(double for _, double in e.mouse.ui))
        self.assertFalse(self.bag.open)

    def test_running_out_part_way_reports_what_was_used(self):
        e = self.make(coupons())
        status = self.run_job(e, dict(id="a", kind="use", name="100 겔더 쿠폰", count=9))
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["used"], 4)
        self.assertIn("더 없습니다", status["reason"])

    def test_use_that_never_lands_gives_up_and_closes(self):
        e = self.make(coupons())
        self.bag.refuse = True
        status = self.run_job(e, dict(id="a", kind="use", name="500 겔더 쿠폰", count=2))
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["used"], 0)
        self.assertEqual(sum(double for _, double in e.mouse.ui), InventoryJob.USE_TRIES)
        self.assertFalse(self.bag.open)

    def test_inventory_the_player_left_open_stays_open(self):
        e = self.make(coupons())
        self.bag.open = True
        status = self.run_job(e, dict(id="a", kind="use", name="500 겔더 쿠폰", count=1))
        self.assertEqual(status["state"], "done")
        self.assertEqual(e.mouse.keys, [])
        self.assertTrue(self.bag.open)

    def test_player_closing_the_inventory_ends_the_job(self):
        e = self.make(coupons())
        e.begin_job(dict(id="a", kind="use", name="500 겔더 쿠폰", count=5))
        for t in (10, 10.2, 10.4, 10.9):
            e.tick_job(self.case.state, t)
        self.bag.open = False
        e.tick_job(self.case.state, 11.0)
        self.assertIsNone(e.job)
        self.assertIn("닫혔습니다", e.jobs["a"]["reason"])


class UseSafetyTests(JobCase):
    """Live 2026-12-06: "500 겔더 쿠폰 모두 사용" used another item (a return
    wing teleported the character) and reported 63/63 after 20 real uses."""

    def coupons(self):
        return next(s for s in self.bag.tabs["use"] if s["name"] == "500 겔더 쿠폰")

    def test_double_clicks_are_spaced_beyond_the_double_click_time(self):
        e = self.make(coupons())
        self.run_job(e, dict(id="a", kind="use", name="500 겔더 쿠폰", count=4))
        times = [t for t, double in e.mouse.times if double]
        self.assertEqual(len(times), 4)
        self.assertTrue(
            all(b - a >= InventoryJob.USE_GAP - 1e-9 for a, b in zip(times, times[1:], strict=False))
        )
        self.assertGreater(InventoryJob.USE_GAP, 0.5)

    def test_stack_picked_up_onto_the_cursor_is_put_back_and_not_counted(self):
        e = self.make(coupons())
        self.bag.faults = {3: "hold"}
        status = self.run_job(e, dict(id="a", kind="use", name="500 겔더 쿠폰", count=10))
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["used"], 2)  # not 2 + the 84 that "vanished"
        self.assertIn("커서", status["reason"])
        self.assertIsNone(self.bag.held)  # dropped back into its cell
        self.assertEqual(self.coupons()["life"], 84)
        self.assertEqual(sum(double for _, double in e.mouse.ui), 3)  # no clicking on

    def test_another_item_changing_stops_at_once(self):
        e = self.make(coupons())
        self.bag.faults = {2: "other"}
        status = self.run_job(e, dict(id="a", kind="use", name="500 겔더 쿠폰", count=10))
        self.assertEqual((status["state"], status["used"]), ("failed", 1))
        self.assertIn("다른 칸", status["reason"])
        self.assertEqual(sum(double for _, double in e.mouse.ui), 2)

    def test_stack_dropping_by_more_than_one_is_not_counted(self):
        e = self.make(coupons())
        self.bag.faults = {1: "two"}
        status = self.run_job(e, dict(id="a", kind="use", name="500 겔더 쿠폰", count=5))
        self.assertEqual((status["state"], status["used"]), ("failed", 0))

    def test_map_change_mid_job_stops_it(self):
        e = self.make(coupons())
        e.begin_job(dict(id="a", kind="use", name="500 겔더 쿠폰", count=10))
        for t in (10, 10.2, 10.4, 10.6, 10.8):
            e.tick_job(self.case.state, t)
        self.case.state["map_index"] = 6  # a return wing went off
        e.tick_job(self.case.state, 11)
        self.assertIsNone(e.job)
        self.assertEqual(e.jobs["a"]["state"], "failed")
        self.assertIn("맵이 바뀌어", e.jobs["a"]["reason"])

    def test_a_momentary_read_without_the_stack_is_not_a_use(self):
        e = self.make(coupons())
        self.bag.glitch_reads = {12, 13}  # the list is mid-update for one tick or two
        status = self.run_job(e, dict(id="a", kind="use", name="500 겔더 쿠폰", count=3))
        self.assertEqual((status["state"], status["used"]), ("done", 3))
        self.assertEqual(self.coupons()["life"], 83)

    def test_cancelled_or_broken_jobs_never_report_done(self):
        e = self.make(coupons())
        e.begin_job(dict(id="a", kind="use", name="500 겔더 쿠폰", count=10))
        for t in (10, 10.2, 10.4, 10.6, 10.8, 11.0):
            e.tick_job(self.case.state, t)
        e.game.inventory = lambda root: (_ for _ in ()).throw(
            RuntimeError("인벤토리 칸 목록이 변경 중입니다.")
        )
        e.tick_job(self.case.state, 11.2)
        self.assertEqual(e.jobs["a"]["state"], "failed")


class ListItemTests(JobCase):
    def test_lists_names_and_quantities_of_a_tab(self):
        e = self.make(coupons(etc=[dict(index=i, name="강철조각", kind="other", life=1) for i in range(3)]))
        status = self.run_job(e, dict(id="b", kind="list", tab="etc"))
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["items"], [dict(name="강철조각", quantity=3, slots=3)])
        self.assertFalse(self.bag.open)

    def test_use_tab_quantities_are_stack_sizes(self):
        e = self.make(coupons())
        status = self.run_job(e, dict(id="b", kind="list", tab="use"))
        self.assertIn(dict(name="500 겔더 쿠폰", quantity=86, slots=1), status["items"])


class EngineJobTests(JobCase):
    def test_job_pauses_the_hunt_and_the_hunt_resumes_after(self):
        e = self.make(coupons())
        e.mode = "hunt"
        e.running = True
        status = self.run_job(e, dict(id="a", kind="use", name="500 겔더 쿠폰", count=1))
        self.assertEqual(status["state"], "done")
        self.assertTrue(e.running)
        self.assertIsNone(e.job)

    def test_second_job_is_refused_while_one_runs(self):
        e = self.make(coupons())
        e.begin_job(dict(id="a", kind="use", name="500 겔더 쿠폰", count=5))
        e.begin_job(dict(id="b", kind="list", tab="use"))
        self.assertEqual(e.jobs["b"]["state"], "failed")
        self.assertIs(e.job.status, e.jobs["a"])

    def test_player_input_cancels_the_job(self):
        e = self.make(coupons())
        e.begin_job(dict(id="a", kind="use", name="500 겔더 쿠폰", count=5))
        e.tick_job(self.case.state, 10)
        e.handle_command("manual_pause", "HUD 직접 클릭")
        for t in (10.2, 10.4, 10.6, 10.8, 11):
            if e.job is not None:
                e.tick_job(self.case.state, t)
        self.assertIsNone(e.job)
        self.assertIn("사용자 입력", e.jobs["a"]["reason"])
        self.assertFalse(self.bag.open)

    def test_game_not_in_front_fails_without_input(self):
        e = self.make(coupons())
        e.focus_game = lambda timeout=1.5: False
        e.begin_job(dict(id="a", kind="use", name="500 겔더 쿠폰", count=1))
        self.assertIsNone(e.job)
        self.assertEqual(e.jobs["a"]["state"], "failed")
        self.assertEqual(e.mouse.keys, [])

    def test_start_does_not_toggle_a_running_mode_off(self):
        from trickster_helper.engine import Engine

        e = Engine(queue.Queue())
        e.running, e.mode = True, "hunt"
        with patch.object(Engine, "start_activity") as start:
            e.handle_command("start", "hunt")
            start.assert_not_called()
            e.handle_command("start", "drill")
            start.assert_called_once_with("drill", None)
        self.assertTrue(e.running)


if __name__ == "__main__":
    unittest.main()
