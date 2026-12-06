import queue
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
from trickster_helper.drill.defense import DefenseEngine, DrillDefense
from trickster_helper.hunt.hunter import Hunter
from trickster_helper.hunt.planner import HuntPlanner
from trickster_helper.navigation.terrain import Terrain


class DummyHunter:
    def __init__(self, e):
        self.trace = []
        self.e = e
        self.kills = 0
        self.target = None
        self.collector = None
        self.defense_done = False
        self.next_input = 0
        self.settings = {"basic_attack": True}
        self.skills = []
        self.scheduler = SimpleNamespace(stats={})
        self.blacklist = {}
        self.next_players = 100

    def ready_for_action(self, s, n):
        return n >= self.next_input

    def use_needed_potion(self, n):
        return False

    def inspect_skills(self, s):
        pass

    def reset(self):
        pass

    def tick(self, s, n):
        self.kills = 1
        self.e.attempts = 1
        self.defense_done = True

    def approach(self, p, s, n):
        self.e.mouse.click(p, s)
        self.next_input = n + 0.2
        return True


class DefenseTests(unittest.TestCase):
    def make(self):
        self.keys = []
        self.clicks = []
        self.stops = []
        e = SimpleNamespace(
            running=True,
            attempts=17,
            index=44,
            trial=3,
            trial_start=15,
            pending={"point": (500, 500)},
            terrain=Terrain(64, 64, bytes(4096), (512, 512)),
            game=None,
            controller=SimpleNamespace(held=True),
            events=queue.Queue(),
            mouse=SimpleNamespace(
                button=lambda v: None, tap_key=self.keys.append, click=lambda p, s: self.clicks.append(p)
            ),
            notify=lambda t: None,
            mode_guard=SimpleNamespace(reset=lambda: None),
            pickups=0,
        )

        def pause(t):
            self.stops.append(t)
            e.running = False

        e.pause = pause
        s = dict(position=(500, 500), drill_mode=True, actor_phase=0)
        return e, s, DrillDefense(e)

    def test_proxy_preserves_drill_trial_and_shares_pickups(self):
        e, s, d = self.make()
        p = DefenseEngine(e)
        p.attempts = 2
        p.pickups += 1
        self.assertEqual(e.attempts, 17)
        self.assertIsNone(p.trial)
        self.assertEqual(e.trial, 3)
        self.assertEqual(e.pickups, 1)

    def test_no_monsters_keeps_drilling(self):
        e, s, d = self.make()
        with patch("trickster_helper.drill.defense.monsters", return_value=[]):
            self.assertFalse(d.tick(s, 10, True))
        self.assertFalse(self.keys)
        self.assertEqual(e.index, 44)

    def test_full_defense_return_preserves_route_and_drill_count(self):
        e, s, d = self.make()
        mob = dict(actor=1, id=1, position=(540, 500), hp=100, max_hp=100, phase=0)
        with (
            patch("trickster_helper.drill.defense.monsters", side_effect=[[mob], [], []]),
            patch("trickster_helper.drill.defense.Hunter", DummyHunter),
            patch("trickster_helper.drill.defense.vitals", return_value={}),
        ):
            self.assertTrue(d.tick(s, 10, True))
            self.assertEqual(self.keys, [0x44])
            d.tick(s, 10.1)
            self.assertEqual(self.keys, [0x44])
            s.update(drill_mode=False, position=(560, 500))
            d.tick(s, 10.7)
            self.assertEqual(d.stage, "returning")
            d.tick(s, 11)
            self.assertEqual(self.clicks, [(500, 500)])
            s["position"] = (500, 500)
            self.assertFalse(d.tick(s, 11.5))
        self.assertEqual(d.stage, "idle")
        self.assertEqual(d.kills, 1)
        self.assertEqual(e.attempts, 17)
        self.assertEqual(e.index, 44)
        self.assertFalse(self.stops)

    def returning(self):
        e, s, d = self.make()
        s.update(position=(2104, 840), drill_mode=False)
        e.terrain = Terrain(160, 80, bytes(160 * 80), s["position"])
        e.index = 1
        e.targets = [(100, 52), (145, 52), (131, 52), (132, 52)]
        d.anchor = (2168, 856)
        d.stage = "returning"
        d.hunter = DummyHunter(e)
        d.hunter.kills = 2
        d.return_position = s["position"]
        d.return_at = d.progress_at = 10
        return e, s, d

    def test_return_stall_rebases_without_stopping_or_losing_route(self):
        e, s, d = self.returning()
        with patch("trickster_helper.drill.defense.monsters", return_value=[]):
            self.assertTrue(d.tick(s, 10.1))
            self.assertFalse(d.tick(s, 13.2))
        self.assertTrue(e.running)
        self.assertFalse(self.stops)
        self.assertEqual((e.attempts, e.index, d.kills), (17, 1, 2))
        self.assertEqual(e.targets, [(100, 52), (131, 52), (132, 52), (145, 52)])
        self.assertEqual(d.last_return["reason"], "return_stalled")

    def test_no_return_path_continues_drilling(self):
        e, s, d = self.returning()
        d.hunter.approach = Mock(return_value=False)
        with patch("trickster_helper.drill.defense.monsters", return_value=[]):
            self.assertFalse(d.tick(s, 10.1))
        self.assertTrue(e.running)
        self.assertEqual(d.stage, "idle")
        self.assertEqual(d.last_return["reason"], "no_return_path")

    def test_return_heals_then_reengages_before_moving(self):
        e, s, d = self.returning()
        hunter = d.hunter
        hunter.use_needed_potion = Mock(side_effect=[True, False])
        hunter.adopt_target = Mock()
        mob = dict(actor=1, id=1, position=(2120, 840), hp=100, max_hp=100, phase=0)
        with patch("trickster_helper.drill.defense.monsters", return_value=[mob]):
            self.assertTrue(d.tick(s, 10.1))
            self.assertEqual(d.stage, "returning")
            self.assertTrue(d.tick(s, 10.4))
        self.assertEqual(d.stage, "fighting")
        hunter.adopt_target.assert_called_once()
        self.assertEqual(hunter.defense_anchor, s["position"])
        self.assertEqual(d.anchor, (2168, 856))
        self.assertFalse(self.clicks)

    def test_low_hp_during_return_uses_equipped_potion_before_movement(self):
        from test_drill_flow import DrillFlow

        case = DrillFlow()
        e = case.make()
        e.defense.stage = "returning"
        with (
            patch("trickster_helper.drill.defense.vitals", return_value=dict(hp=20, max_hp=100)),
            patch(
                "trickster_helper.drill.defense.hotbar",
                return_value=(0, [dict(category=10, count=2, key=0x70)]),
            ),
        ):
            case.tick(e, 10.1)
        self.assertEqual(e.mouse.keys, [0x70])
        self.assertFalse(e.mouse.clicks)
        self.assertEqual(e.defense.stage, "returning")
        self.assertTrue(e.running)

    def test_monster_during_gauge_starts_defense_then_attacks_when_mode_changes(self):
        from test_drill_flow import DrillFlow

        case = DrillFlow()
        e = case.make()
        s = case.state
        e.terrain = Terrain(64, 64, bytes(4096), s["position"])
        s.update(phase=4, actor_phase=11, pressure=50, band=80, gauge_visible=True)
        mob = dict(actor=1, id=1, position=(540, 500), hp=100, max_hp=100, phase=0)
        with (
            patch("trickster_helper.drill.defense.monsters", return_value=[mob]),
            patch("trickster_helper.drill.defense.Hunter", DummyHunter),
        ):
            e.tick(s)
            self.assertEqual(e.defense.stage, "fighting")
            self.assertTrue(e.controller.held)
            s.update(gauge_visible=False, phase=0, actor_phase=1)
            e.tick(s)
            self.assertEqual(e.mouse.keys, [0x44])
            self.assertFalse(e.controller.held)
            s["drill_mode"] = False
            e.tick(s)
        self.assertEqual(e.defense.stage, "returning")
        self.assertFalse(e.pending)
        self.assertEqual((e.index, e.attempts), (0, 0))

    def test_defense_off_keeps_drilling_next_to_a_monster(self):
        from test_drill_flow import DrillFlow

        case = DrillFlow()
        e = case.make()
        s = case.state
        e.terrain = Terrain(64, 64, bytes(4096), s["position"])
        e.handle_command("drill_defense", False)
        s.update(phase=4, actor_phase=11, pressure=50, band=80, gauge_visible=True)
        mob = dict(actor=1, id=1, position=(540, 500), hp=100, max_hp=100, phase=0)
        with (
            patch("trickster_helper.drill.defense.monsters", return_value=[mob]),
            patch("trickster_helper.drill.defense.Hunter", DummyHunter),
        ):
            e.tick(s)
            s.update(gauge_visible=False, phase=0, actor_phase=1)
            e.tick(s)
        self.assertEqual(e.defense.stage, "idle")
        self.assertFalse(e.status_report(s)["drill_defense_enabled"])

    def test_no_defense_target_never_patrols_far_monsters(self):
        e, s, d = self.make()
        terrain = Terrain(64, 64, bytes(4096), (512, 512))
        e.terrain = terrain
        e.game = SimpleNamespace(other_characters=lambda s: [], ground_items=lambda s, radius=None: [])
        e.trial = None
        h = Hunter(e)
        h.defense_radius = 144
        h.defense_anchor = (512, 512)
        h.planner = HuntPlanner(terrain)
        h.page = (0, 0)
        h.slots = []
        h.bar_signature = []
        h.next_bar = 100
        h.next_players = 100
        h.next_scan = 100
        h.mobs = [dict(actor=1, id=1, position=(900, 900), hp=100, max_hp=100, phase=0)]
        s.update(position=(512, 512), drill_mode=False, phase=0)
        with patch(
            "trickster_helper.hunt.hunter.vitals", return_value=dict(hp=100, mp=100, max_hp=100, max_mp=100)
        ):
            h.tick(s, 10)
        self.assertTrue(h.defense_done)
        self.assertFalse(self.clicks)
        self.assertIsNone(h.target)


if __name__ == "__main__":
    unittest.main()
