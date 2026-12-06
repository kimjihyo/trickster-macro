"""Engine.tick paths not covered by test_drill_flow: crazy bonus and re-routing."""

import math
import unittest

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import test_drill_flow
from trickster_helper.navigation.terrain import Terrain


class CrazyBonusTests(unittest.TestCase):
    def setUp(self):
        self.case = test_drill_flow.DrillFlow()
        self.e = self.case.make()
        self.s = self.case.state
        self.e.pending = dict(
            point=(512, 512),
            time=9.0,
            life=100,
            seen_request=True,
            items_before=set(),
            distance=0,
            moved=9,
            retry=0,
            crazy=True,
        )

    def test_hidden_gauge_during_bonus_sends_one_click_pulse(self):
        self.s.update(phase=3, crazy_active=True, gauge_visible=False, pressure=50, band=80)
        self.case.tick(self.e, 10)
        self.case.tick(self.e, 10.05)
        self.assertEqual(self.e.mouse.clicks, [(512, 512)])
        self.assertFalse(self.e.mouse.held)
        self.assertEqual(self.e.crazy_events, 1)
        self.s.update(phase=0, life=99)
        self.case.tick(self.e, 10.3)
        self.assertEqual((self.e.attempts, self.e.instant_attempts), (1, 1))

    def test_visible_gauge_takes_priority_over_bonus(self):
        self.s.update(phase=3, crazy_active=True, gauge_visible=True, pressure=50, band=80)
        self.case.tick(self.e, 10)
        self.assertEqual(self.e.mouse.clicks, [])
        self.assertTrue(self.e.mouse.held)
        self.assertFalse(self.e.cycle_instant)


class RouteChoiceTests(unittest.TestCase):
    def test_long_detour_visits_nearby_remaining_point_first(self):
        width = height = 32
        cells = bytearray(width * height)
        for x in range(0, 31):
            cells[12 * width + x] = 1  # wall with a gap at the far right
        position = (8 * 16 + 8, 8 * 16 + 8)
        case = test_drill_flow.DrillFlow()
        e = case.make()
        s = case.state
        e.terrain = Terrain(width, height, bytes(cells), position)
        e.pending = None
        e.targets = [(8, 20), (10, 8), (20, 8)]
        e.index = 0
        s.update(position=position, camera=(position[0] - 450, position[1] - 330))
        case.tick(e, 10)
        self.assertEqual(e.targets[:2], [(10, 8), (8, 20)])
        self.assertEqual(len(e.mouse.clicks), 1)
        self.assertEqual(e.pending["point"], e.mouse.clicks[0])
        self.assertLessEqual(abs(e.mouse.clicks[0][0] - (10 * 16 + 8)), 32)

    def test_unreachable_target_is_deferred_without_clicking(self):
        width = height = 32
        cells = bytearray(width * height)
        for x in range(width):
            cells[12 * width + x] = 1
        position = (8 * 16 + 8, 8 * 16 + 8)
        case = test_drill_flow.DrillFlow()
        e = case.make()
        s = case.state
        e.terrain = Terrain(width, height, bytes(cells), position)
        e.pending = None
        e.targets = [(8, 20), (9, 8)]
        e.index = 0
        s.update(position=position, camera=(position[0] - 450, position[1] - 330))
        case.tick(e, 10)
        self.assertEqual((e.index, e.skipped), (1, 1))
        self.assertEqual(e.mouse.clicks, [])

    def setup_open(self, targets, position, width=64, height=32):
        cells = bytearray(width * height)
        case = test_drill_flow.DrillFlow()
        e = case.make()
        e.terrain = Terrain(width, height, bytes(cells), (24, 24))
        e.pending = None
        e.targets = list(targets)
        e.index = 0
        case.state.update(position=position, camera=(position[0] - 450, position[1] - 330))
        return case, e

    def test_after_a_detour_the_nearest_remaining_point_comes_first(self):
        # drill-events 2026-12-06 (신기루섬 필드4): after loot and fights the sweep
        # sent the character back and forth across the map for far sweep points.
        position = (11 * 16 + 8, 8 * 16 + 8)
        far = [(x, 8) for x in range(36, 60, 2)]  # the rest of the row, further along the sweep
        near = [(10, 8), (12, 8)]
        case, e = self.setup_open(far + near, position)
        case.tick(e, 10)
        self.assertIn(e.targets[0], near)
        self.assertEqual(sorted(e.targets), sorted(far + near))
        self.assertEqual(len(e.mouse.clicks), 1)
        self.assertLess(math.dist(e.mouse.clicks[0], position), 48)

    def test_a_drill_counts_for_every_remaining_point_on_that_spot(self):
        case, e = self.setup_open([(4, 4), (20, 8), (21, 8), (30, 8)], (0, 0))
        e.index = 1
        e.mark_drilled((20 * 16 + 12, 8 * 16 + 8))
        self.assertEqual(e.index, 3)
        self.assertEqual(e.targets[:1], [(4, 4)])
        self.assertEqual(set(e.targets[1:3]), {(20, 8), (21, 8)})
        self.assertEqual(e.targets[3], (30, 8))


if __name__ == "__main__":
    unittest.main()
