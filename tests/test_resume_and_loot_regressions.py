"""Regressions from live logs: drill not resuming after defense, loot orbiting."""

import itertools
import math
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import test_drill_flow
from trickster_helper.drill.defense import DrillDefense
from trickster_helper.loot import LootApproach
from trickster_helper.navigation.terrain import Terrain


def DrillFlow():
    return test_drill_flow.DrillFlow()


def center(point):
    return (int(point[0]) // 16 * 16 + 8, int(point[1]) // 16 * 16 + 8)


class LootOrbitTests(unittest.TestCase):
    def run_approach(self, item, start, camera, arrive=center, limit=12):
        terrain = Terrain(256, 256, bytes(256 * 256), start)
        a = LootApproach(10)
        state = dict(position=start, camera=camera, render=(1024, 768), drill_mode=False, actor_phase=0)
        actions = []
        t = 10
        for _ in range(limit):
            action, point = a.step(t, state, item, terrain, [], close=True, drops=[item])
            actions.append(action)
            if action in ("ready", "blocked"):
                break
            if action == "move":
                state["position"] = arrive(point)
            t += 1.1
        return actions, state["position"]

    def test_snapped_tile_center_counts_as_arrival(self):
        # 2026-12 hunt log: (1330,2710) <-> (1306,2690) for 17 s around this drop.
        item = dict(actor=1, id=63755, position=(1330, 2690), bounds=(-12, -15, 12, 6))
        actions, position = self.run_approach(item, (1304, 2736), (880, 2370))
        self.assertEqual(actions[-1], "ready", actions)
        self.assertLessEqual(actions.count("move"), 2, actions)
        self.assertLessEqual(math.dist(position, item["position"]), 32)

    def test_ping_pong_between_two_stand_tiles_is_bounded(self):
        # The client keeps stopping one tile short, alternating sides.
        item = dict(actor=1, id=1, position=(1528, 2152), bounds=(-12, -15, 12, 6))
        stops = [(1497, 2184), (1544, 2184)]

        alternating = itertools.cycle([stops[1], stops[0]])

        def arrive(point):
            return next(alternating)

        actions, _ = self.run_approach(item, (1544, 2184), (1080, 1830), arrive)
        self.assertIn(actions[-1], ("ready", "blocked"), actions)
        self.assertLessEqual(actions.count("move"), 6, actions)


class OrphanRequestTests(unittest.TestCase):
    def test_stale_request_after_defense_reenables_drill_mode_and_drills(self):
        case = DrillFlow()
        e = case.make()
        s = case.state
        e.pending = None
        s.update(phase=1, drill_mode=False, actor_phase=0)
        case.tick(e, 10)
        case.tick(e, 10.1)
        self.assertEqual(e.mouse.keys, [0x44])
        s["drill_mode"] = True
        case.tick(e, 10.8)
        self.assertFalse(e.mouse.clicks)
        case.tick(e, 11.9)
        self.assertTrue(e.mouse.clicks)
        self.assertIsNotNone(e.pending)

    def test_live_request_while_walking_is_not_interrupted(self):
        case = DrillFlow()
        e = case.make()
        s = case.state
        e.pending = None
        s.update(phase=1, drill_mode=True, actor_phase=1)
        for t in (10, 11, 12, 13):
            case.tick(e, t)
        self.assertFalse(e.mouse.clicks)
        self.assertFalse(e.mouse.keys)


class DefenseBlacklistTests(unittest.TestCase):
    def test_abandoned_monster_does_not_restart_defense_after_resume(self):
        e = SimpleNamespace(
            terrain=Terrain(64, 64, bytes(4096), (500, 500)), game=None, hunter=SimpleNamespace(settings={})
        )
        d = DrillDefense(e)
        mob = dict(actor=7, id=9, position=(540, 500), hp=100, max_hp=100, phase=0)
        s = dict(position=(500, 500))
        d.hunter = SimpleNamespace(target=mob, blacklist=d.blacklist)
        d.hunter.blacklist[(7, 9)] = 10 + 20  # Hunter.abandon during the episode.
        d.hunter = None  # resume_drilling drops the hunter.
        with patch("trickster_helper.drill.defense.monsters", return_value=[mob]):
            self.assertEqual(d.nearby_threat(s, 10.5), (None, []))
            d.next_scan = 0
            target, _ = d.nearby_threat(s, 31)
        self.assertEqual((target["actor"], target["id"]), (7, 9))


if __name__ == "__main__":
    unittest.main()


class StaleGaugeAfterHitTests(unittest.TestCase):
    """Live log 2026-12-06 03:41: a hit during a gauge (phase 5, actor_phase 11)
    left the client reporting phase 6 with drill mode off and no gauge. The
    engine kept pressing the mouse as if gauging, so the character walked
    toward the cursor (or stood and took hits) and never drilled again."""

    def make(self):
        case = DrillFlow()
        e = case.make()
        e.pending = None
        e.was_active = False
        case.state.update(
            phase=6,
            drill_mode=False,
            gauge_visible=False,
            crazy_active=False,
            actor_phase=0,
            pressure=113.07,
            band=80,
            position=(692, 1560),
            camera=(692 - 512, 1560 - 384),
        )
        return case, e

    def test_stale_gauge_phase_never_holds_the_mouse_and_restores_drill_mode(self):
        case, e = self.make()
        presses = []
        e.mouse.button = lambda down: presses.append(down)
        for t in (10, 10.2, 10.4, 10.6, 10.8):
            case.tick(e, t)
        self.assertNotIn(True, presses)
        self.assertIn(0x44, e.mouse.keys)  # D: drill mode back on

    def test_stale_gauge_is_idle_in_workflow(self):
        from trickster_helper.drill.workflow import workflow_phase

        state = dict(phase=6, drill_mode=False, gauge_visible=False, crazy_active=False, actor_phase=0)
        self.assertEqual(workflow_phase(state, None, False), 0)
        # a real gauge keeps drill mode on; the crazy bonus hides the gauge
        self.assertEqual(workflow_phase(dict(state, drill_mode=True), None, False), 6)
        self.assertEqual(workflow_phase(dict(state, crazy_active=True), None, False), 6)
        self.assertEqual(workflow_phase(dict(state, gauge_visible=True), None, False), 6)
