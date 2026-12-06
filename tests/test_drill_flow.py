import queue
import unittest
from pathlib import Path
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
from trickster_helper.drill.workflow import request_completed, workflow_phase
from trickster_helper.engine import Engine
from trickster_helper.game.client import Game as RealGame
from trickster_helper.loot import DropTracker, LootApproach, LootCollector
from trickster_helper.navigation.geometry import clear_of_players, safe_point
from trickster_helper.win32.input import Mouse as RealMouse


class Mouse:
    def __init__(self):
        self.clicks = []
        self.keys = []
        self.held = False

    def foreground(self):
        return True

    def button(self, value):
        self.held = value

    def tap_key(self, key):
        self.keys.append(key)

    def click(self, point, state, *, portal_exit=False, route_return=False):
        self.clicks.append(point)
        return True


class Terrain:
    portals = ()

    def path(self, start, goal):
        return [start, goal]

    def distances(self, start, limit=None):
        return {}


class Game:
    def __init__(self):
        self.items = []
        self.players = []

    def read(self, address, size):
        import struct

        if (address, size) != (2 + 0x1C4, 0x30):
            raise AssertionError("unexpected fixture read")
        return struct.pack("<12i", 100, 100, 0, 0, 0, 100, 0, 0, 0, 0, 0, 100)

    def ground_items(self, state, radius=64):
        return self.items

    def other_characters(self, state):
        return self.players

    def other_actors(self, state):
        return [dict(kind=1, position=p, bounds=(-20, -66, 22, 6)) for p in self.players]

    def portal_regions(self, state):
        return ()

    def inventory(self, root):
        raise RuntimeError("테스트용 게임에는 인벤토리가 없습니다")


class DrillFlow(unittest.TestCase):
    def make(self):
        e = Engine(queue.Queue())
        e.mouse = Mouse()
        e.game = Game()
        e.world = 1
        e.map_index = 1
        e.mode = "drill"
        e.running = True
        e.terrain = Terrain()
        e.targets = [(32, 32), (34, 32), (36, 32)]
        e.index = 0
        e.trial_start = 0
        self.state = dict(
            world=1,
            map_index=1,
            root=1,
            actor=2,
            life=100,
            drill_equipped=True,
            phase=0,
            crazy_active=False,
            drill_mode=True,
            actor_phase=0,
            position=(512, 512),
            camera=(0, 100),
            render=(1024, 768),
        )
        e.pending = dict(
            point=(512, 512),
            time=9.0,
            life=101,
            seen_request=True,
            items_before=set(),
            distance=0,
            moved=9,
            retry=0,
        )
        return e

    def tick(self, e, now):
        with (
            patch("trickster_helper.engine.time.monotonic", return_value=now),
            patch("trickster_helper.drill.defense.monsters", return_value=[]),
        ):
            e.tick(self.state)

    def test_empty_result_starts_next_after_drop_window(self):
        e = self.make()
        self.tick(e, 10)
        self.assertEqual(e.attempts, 1)
        self.assertFalse(e.mouse.clicks)
        self.tick(e, 10.21)
        self.assertFalse(e.mouse.clicks)
        self.tick(e, 10.27)
        self.assertTrue(e.mouse.clicks)
        self.assertTrue(e.running)

    def test_potion_during_mode_lock_uses_one_cooldown_and_does_not_stop_defense(self):
        e = self.make()
        e.defense.stage = "fighting"
        self.state.update(phase=1, actor_phase=11)
        with (
            patch("trickster_helper.drill.defense.vitals", return_value=dict(hp=20, max_hp=100)),
            patch(
                "trickster_helper.drill.defense.hotbar",
                return_value=(0, [dict(key=0x72, count=3, category=10)]),
            ),
        ):
            for t in (10, 10.2, 10.4, 11, 11.3):
                self.tick(e, t)
            self.assertEqual(e.mouse.keys, [0x72, 0x72])
            self.state["actor_phase"] = 0
            for t in (11.5, 12.2, 12.9, 13.6, 14.4, 15.1):
                self.tick(e, t)
        self.assertTrue(e.running)
        self.assertGreaterEqual(e.mouse.keys.count(0x44), 4)

    def test_empty_hp_slot_allows_defense_and_records_death_only_once(self):
        import json
        import tempfile

        e = self.make()
        e.defense.stage = "fighting"
        self.state["actor_phase"] = 1
        health = dict(hp=35, max_hp=100)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("trickster_helper.drill.defense.vitals", side_effect=lambda *_: health.copy()),
            patch("trickster_helper.drill.defense.hotbar", return_value=(0, [])),
        ):
            e.drill_health.death_log = Path(tmp) / "deaths.jsonl"
            self.tick(e, 10)
            self.assertEqual(e.mouse.keys, [0x44])
            self.assertTrue(e.running)
            health["hp"] = 0
            for t in (10.2, 10.4, 10.8):
                self.tick(e, t)
            records = e.drill_health.death_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(records), 1)
            events = json.loads(records[0])
            self.assertIn("no_hp_potion", [row["event"] for row in events])
            self.assertEqual(
                (events[-1]["event"], events[-1]["hp"], events[-1]["defense"]),
                ("death_observed", 0, "fighting"),
            )
            self.assertEqual(e.mouse.keys, [0x44])

    def test_overlapping_drill_drops_have_independent_retry_budgets(self):
        e = self.make()
        a = dict(actor=8, id=2, position=(512, 512))
        b = dict(actor=9, id=3, position=(513, 512))
        e.game.items = [a, b]
        for t in (10, 10.4, 10.8, 11.2, 11.3):
            self.tick(e, t)
        self.assertEqual(e.loot_skipped, 1)
        self.assertEqual(e.mouse.keys, [0x5A] * 4)
        self.assertNotIn((9, 3), e.drop_tracker.ignored)

    def test_rate_counts_active_minute_including_time_spent_looting(self):
        from trickster_helper.drill.workflow import CompletionRate

        rate = CompletionRate()
        rate.start(0, 20)
        self.assertEqual(rate.sample(10, 22), 12)
        self.assertEqual(rate.sample(65, 23), 3)
        self.assertEqual(rate.sample(75, 23), 1)
        rate.start(100, 44)
        self.assertEqual(rate.sample(130, 45), 2)

    def test_long_drill_detour_visits_nearby_remaining_point_without_skipping_coverage(self):
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        e = self.make()
        e.pending = None
        cells = bytearray(64 * 64)
        for y in range(15, 43):
            cells[y * 64 + 33] = 1
        e.terrain = MapTerrain(64, 64, cells, (512, 512))
        e.targets = [(35, 32), (32, 35)]
        self.tick(e, 10)
        self.assertEqual(e.targets, [(32, 35), (35, 32)])
        self.assertEqual(e.mouse.clicks, [(520, 568)])

    def test_existing_other_players_item_does_not_stop_or_get_picked(self):
        e = self.make()
        item = dict(actor=7, id=1, position=(512, 512))
        e.game.items = [item]
        e.pending["items_before"] = {(7, 1)}
        self.tick(e, 10)
        self.tick(e, 10.46)
        self.assertTrue(e.running)
        self.assertFalse(e.mouse.keys)
        self.assertTrue(e.mouse.clicks)

    def test_new_item_is_picked_and_continues_on_ack(self):
        e = self.make()
        e.game.items = [dict(actor=8, id=2, position=(512, 512))]
        self.tick(e, 10)
        self.assertEqual(e.mouse.keys, [0x5A])
        e.game.items = []
        self.tick(e, 10.05)
        self.assertEqual(e.pickups, 0)
        self.assertFalse(e.mouse.clicks)
        self.tick(e, 10.16)
        self.assertEqual(e.pickups, 1)
        self.assertTrue(e.mouse.clicks)

    def test_occupied_goal_is_skipped_without_stopping(self):
        e = self.make()
        e.pending = None
        e.index = 1
        e.game.players = [(552, 520)]
        self.tick(e, 10)
        self.assertEqual(e.index, 2)
        self.assertTrue(e.running)
        self.assertFalse(e.mouse.clicks)

    def test_rejected_click_is_skipped_instead_of_fatal_pause(self):
        e = self.make()
        e.pending.update(life=100, seen_request=False, retry=1)
        self.tick(e, 10)
        self.assertTrue(e.running)
        self.assertIsNone(e.pending)
        self.assertEqual(e.index, 1)

    def test_drill_item_filter_leaves_unchosen_drops(self):
        e = self.make()
        e.hunter.settings["drill_item_filter"] = ["카오스 드릴"]
        self.tick(e, 10)
        e.game.items = [dict(actor=8, id=2, name="강철조각", position=(512, 512))]
        for t in (10.32, 10.46, 10.6, 10.8, 11.0):
            self.tick(e, t)
        self.assertNotIn(0x5A, e.mouse.keys)  # no pickup key
        self.assertIsNone(e.loot)  # and no pickup loop restarted by the late check
        self.assertTrue(e.mouse.clicks)  # drilling carried on
        self.assertEqual(e.loot_skipped, 0)

    def test_drill_item_filter_still_collects_chosen_drops(self):
        e = self.make()
        e.hunter.settings["drill_item_filter"] = ["카오스 드릴"]
        self.tick(e, 10)
        e.game.items = [
            dict(actor=8, id=2, name="강철조각", position=(512, 512)),
            dict(actor=9, id=3, name="카오스 드릴", position=(512, 512)),
        ]
        self.tick(e, 10.32)
        self.assertEqual(e.mouse.keys, [0x5A])

    def test_empty_drill_item_filter_collects_nothing(self):
        e = self.make()
        e.hunter.settings["drill_item_filter"] = []
        self.tick(e, 10)
        e.game.items = [dict(actor=8, id=2, name="카오스 드릴", position=(512, 512))]
        for t in (10.32, 10.46, 10.6):
            self.tick(e, t)
        self.assertNotIn(0x5A, e.mouse.keys)

    def test_uncollectable_drop_skips_without_movement_or_pause(self):
        e = self.make()
        e.game.items = [dict(actor=8, id=2, position=(512, 512))]
        self.tick(e, 10)
        self.tick(e, 10.4)
        self.tick(e, 10.8)
        self.tick(e, 11.2)
        self.assertTrue(e.running)
        self.assertEqual(e.mouse.keys, [0x5A] * 3)
        self.assertEqual(e.loot_skipped, 1)

    def test_late_drop_is_detected_after_empty_window(self):
        e = self.make()
        self.tick(e, 10)
        self.tick(e, 10.46)
        self.assertTrue(e.mouse.clicks)
        e.game.items = [dict(actor=8, id=2, position=(512, 512))]
        self.tick(e, 10.58)
        self.assertIsNotNone(e.loot)
        self.tick(e, 10.64)
        self.assertIn(0x5A, e.mouse.keys)

    def test_delayed_drill_drop_is_collected_before_next_click(self):
        e = self.make()
        self.tick(e, 10)
        e.game.items = [dict(actor=8, id=2, position=(512, 512))]
        self.tick(e, 10.32)
        self.assertEqual(e.mouse.keys, [0x5A])
        self.assertFalse(e.mouse.clicks)

    def test_drill_approaches_distant_drop_then_collects_with_z(self):
        e = self.make()
        item = dict(actor=8, id=2, position=(568, 520))
        e.game.items = [item]
        self.tick(e, 10)
        self.assertEqual(e.mouse.keys, [0x44])
        self.assertFalse(e.mouse.clicks)
        self.state["drill_mode"] = False
        self.tick(e, 10.2)
        self.assertTrue(e.mouse.clicks)
        self.assertNotIn(item["position"], e.mouse.clicks)
        self.state.update(position=(545, 520), actor_phase=2)
        self.tick(e, 10.4)
        self.assertEqual(e.mouse.keys, [0x44])
        self.state["actor_phase"] = 0
        self.tick(e, 10.5)
        self.assertEqual(e.mouse.keys, [0x44, 0x5A])
        e.game.items = []
        self.tick(e, 10.56)
        self.tick(e, 10.68)
        self.assertEqual(e.pickups, 1)
        self.assertIsNone(e.loot)
        self.tick(e, 10.77)
        self.assertEqual(e.mouse.keys, [0x44, 0x5A, 0x44])

    def test_drop_leaving_z_radius_is_not_counted_as_picked(self):
        e = self.make()
        e.game.items = [dict(actor=8, id=2, position=(540, 512))]
        self.tick(e, 10)
        self.assertEqual(e.mouse.keys, [0x5A])
        self.state["position"] = (500, 512)
        self.tick(e, 10.16)
        self.tick(e, 10.3)
        self.assertEqual(e.pickups, 0)
        self.assertIsNotNone(e.loot)

    def test_tracker_rejects_old_and_distant_items(self):
        t = DropTracker()
        t.add((100, 100), {(1, 1)}, 0)
        items = [
            dict(actor=1, id=1, position=(100, 100)),
            dict(actor=2, id=2, position=(102, 100)),
            dict(actor=3, id=3, position=(200, 200)),
        ]
        self.assertEqual([i["id"] for i in t.eligible(items, 0.3)], [2])

    def test_player_body_and_feet_are_avoided(self):
        self.assertFalse(clear_of_players((100, 60), [(100, 100)]))
        self.assertFalse(clear_of_players((100, 105), [(100, 100)]))
        self.assertTrue(clear_of_players((150, 100), [(100, 100)]))

    def test_empty_request_ack_completes_without_crazy(self):
        e = self.make()
        self.assertTrue(request_completed(e.pending, self.state, 10))
        self.state["position"] = (800, 800)
        self.assertFalse(request_completed(e.pending, self.state, 10))

    def test_long_gauge_does_not_expire_new_server_wait(self):
        e = self.make()
        self.state["phase"] = 7
        e.was_active = True
        self.tick(e, 30)
        self.assertTrue(e.running)
        self.tick(e, 37)
        self.assertTrue(e.running)
        self.tick(e, 39)
        self.assertTrue(e.running)
        self.assertTrue(e.reset_drill_mode)
        self.tick(e, 40)
        self.assertEqual(e.mouse.keys, [0x44])

    def test_last_durability_still_collects_drop(self):
        e = self.make()
        self.state["life"] = 0
        e.game.items = [dict(actor=8, id=2, position=(512, 512))]
        self.tick(e, 10)
        self.assertEqual(e.mouse.keys, [0x5A])
        self.assertTrue(e.running)
        e.game.items = []
        self.tick(e, 10.05)
        self.tick(e, 10.16)
        self.assertEqual(e.pickups, 1)
        self.assertTrue(e.running)
        self.assertIn("교체", e.wait_reason)
        self.state["life"] = 200
        self.tick(e, 11)
        self.assertTrue(e.mouse.clicks)

    def test_last_durability_with_lingering_phase_seven_collects_and_reports_empty_drill(self):
        e = self.make()
        self.state.update(life=0, phase=7, gauge_visible=False)
        e.game.items = [dict(actor=8, id=2, position=(512, 512))]
        self.tick(e, 10)
        self.assertEqual(e.mouse.keys, [0x5A])
        self.assertEqual(e.attempts, 1)
        e.game.items = []
        self.tick(e, 10.06)
        self.tick(e, 10.18)
        self.assertTrue(e.running)
        self.assertIn("수명이 없어", e.wait_reason)

    def test_portal_regions_read_occupied_records_and_detect_map_change(self):
        import struct
        from types import SimpleNamespace

        state = dict(root=100, world=400, map_index=18)
        memory = {
            400 + 0x18D8: struct.pack("<5I", 0x9CB164, 500, 2, 2, 16),
            500: struct.pack("<12I", 0, 0, 0, 0, 600, 0, 0, 1, 700, 0, 0, 1),
            600: struct.pack("<8i", 0, 1, 19, 40, 80, 60, 120, 0),
            700: struct.pack("<8i", 3, 2, 0, 10, 20, 80, 90, 0),
        }
        g = SimpleNamespace(base=0, read=lambda ptr, size: memory[ptr], pointer=lambda ptr: 18)
        self.assertEqual(RealGame.portal_regions(g, state), ((40, 80, 60, 120, 19),))
        memory[600] = struct.pack("<8i", 0, 1, 22, 70, 90, 100, 130, 0)
        self.assertEqual(RealGame.portal_regions(g, state), ((70, 90, 100, 130, 22),))
        g.pointer = lambda ptr: 22
        with self.assertRaises(ValueError):
            RealGame.portal_regions(g, state)

    def test_drill_reroutes_around_live_portal_and_never_clicks_across_it(self):
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        pos = (520, 520)
        goal = (680, 520)
        regions = ((576, 512, 608, 528, 19),)
        base = MapTerrain(64, 64, bytes(4096), pos)
        terrain = base.avoiding_portals(regions, pos)
        path = terrain.path((32, 32), (42, 32))
        self.assertTrue(path)
        self.assertTrue(all(terrain.walkable(p) for p in path))
        self.assertFalse(terrain.drill_segment_clear(pos, goal))
        self.assertNotIn((37, 32), terrain.reachable)
        mouse = RealMouse(1)
        mouse.drill_map = (2, terrain)
        self.assertFalse(mouse.click(goal, dict(position=pos, map_index=2)))
        self.assertTrue(base.drill_segment_clear(pos, goal))
        e = self.make()
        e.pending = None
        e.terrain = base
        e.map_index = 2
        e.targets = [(32, 32), (37, 32), (42, 32)]
        e.game.terrain = lambda state: base
        e.game.portal_regions = lambda state: regions
        self.state.update(position=pos, map_index=2)
        e.refresh_drill_portals(self.state, 10)
        self.assertNotIn((37, 32), e.targets)
        self.assertEqual(e.terrain.portals, regions)
        e.targets = [(42, 32)]
        self.tick(e, 10.1)
        self.assertTrue(e.mouse.clicks)
        self.assertTrue(e.terrain.drill_segment_clear(pos, e.mouse.clicks[0]))

    def portal_setup(self):
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        e = self.make()
        pos = (552, 520)
        regions = ((576, 512, 608, 528, 19),)
        self.state.update(position=pos)
        base = MapTerrain(64, 64, bytes(4096), pos)
        e.terrain = base.avoiding_portals(regions, pos)
        e.game.state = lambda: self.state
        e.game.portal_regions = lambda state: regions
        e.targets = [(32, 32), (30, 32)]
        e.index = 1
        e.attempts = 9
        health = dict(hp=100, max_hp=100, mp=100, max_mp=100)
        for name, result in [
            ("trickster_helper.drill.defense.vitals", health),
            ("trickster_helper.engine.monsters", []),
        ]:
            mock = patch(name, side_effect=lambda *args, value=result: value.copy())
            mock.start()
            self.addCleanup(mock.stop)
        return e, health

    def test_start_in_margin_walks_out_verifies_arrival_and_continues_same_sweep(self):
        e, health = self.portal_setup()
        e.running = False
        e.toggle(3)
        self.tick(e, 10)
        self.assertEqual(e.mouse.keys, [0x44])
        self.assertFalse(e.mouse.clicks)
        self.state["drill_mode"] = False
        self.tick(e, 10.7)
        goal = e.mouse.clicks[-1]
        self.assertTrue(e.terrain.walkable(tuple(v // 16 for v in goal)))
        self.tick(e, 11.1)
        self.assertEqual(e.mouse.clicks, [goal])
        self.assertIsNotNone(e.portal_escape)
        self.state["position"] = goal
        self.tick(e, 11.2)
        self.assertIsNone(e.portal_escape)
        self.tick(e, 11.4)
        self.assertEqual(e.mouse.keys, [0x44, 0x44])
        self.state["drill_mode"] = True
        self.tick(e, 12.2)
        self.assertTrue(e.running)
        self.assertIsNotNone(e.pending)
        self.assertEqual((e.index, e.attempts, e.trial_start), (1, 9, 9))

    def test_portal_exit_retries_another_waypoint_and_heals_while_waiting(self):
        e, health = self.portal_setup()
        self.state["drill_mode"] = False
        self.tick(e, 10)
        first = e.mouse.clicks[-1]
        health["hp"] = 1
        with patch(
            "trickster_helper.drill.defense.hotbar", return_value=(0, [dict(key=112, category=10, count=1)])
        ):
            self.tick(e, 10.4)
            self.assertEqual(e.mouse.keys, [112])
            self.tick(e, 11.2)
        self.assertNotEqual(first, e.mouse.clicks[-1])
        self.assertTrue(e.running)

    def test_escape_click_guard_rejects_trigger_crossing_wrong_map_and_drill_mode(self):
        e, _ = self.portal_setup()
        mouse = RealMouse(1)
        mouse.drill_map = (1, e.terrain)
        self.state["drill_mode"] = False
        self.assertFalse(mouse.click((664, 520), self.state, portal_exit=True))
        self.assertFalse(mouse.click((520, 520), dict(self.state, map_index=3), portal_exit=True))
        self.assertFalse(mouse.click((520, 520), dict(self.state, drill_mode=True), portal_exit=True))
        self.assertFalse(mouse.click((520, 520), self.state))

    def test_overlapping_portals_off_center_and_collision_corner(self):
        from trickster_helper.navigation.portal_escape import clear_walk
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        regions = ((576, 512, 608, 528, 19), (546, 494, 554, 508, 23))
        raw = MapTerrain(64, 64, bytes(4096), (552, 520))
        self.assertFalse(clear_walk(raw, (552, 520), (552, 480), regions))
        self.assertTrue(clear_walk(raw, (577, 520), (552, 520), regions))
        self.assertFalse(clear_walk(raw, (577, 520), (632, 520), regions))
        cells = bytearray(4096)
        cells[32 * 64 + 35] = 1
        raw = MapTerrain(64, 64, cells, (552, 520))
        self.assertFalse(clear_walk(raw, (559, 527), (568, 536), ()))

    def test_map_change_preserves_departure_and_arrival_separately(self):
        e = self.make()
        e.trial = 3
        e.last_state = dict(self.state, position=(512, 512))
        self.state.update(map_index=2, position=(944, 2100))
        self.tick(e, 10)
        self.assertEqual((e.last_stop["from_map"], e.last_stop["to_map"]), (1, 2))
        self.assertEqual(e.last_stop["from_position"], (512, 512))
        self.assertEqual(e.last_stop["position"], (944, 2100))

    def test_arriving_player_cancels_retry_without_stopping(self):
        e = self.make()
        e.pending.update(life=100, seen_request=False)
        e.game.players = [(512, 512)]
        self.tick(e, 10)
        self.assertTrue(e.running)
        self.assertIsNone(e.pending)
        self.assertFalse(e.mouse.clicks)

    def test_mouse_release_is_retried_after_access_denied(self):
        m = RealMouse(1)
        m.held = True
        with patch("trickster_helper.engine.u.SendInput", side_effect=[0, 1]):
            m.button(False)
            self.assertTrue(m.release_pending)
            self.assertTrue(m.held)
            m.flush_releases()
            self.assertFalse(m.held)
            self.assertFalse(m.release_pending)

    def test_known_item_survives_scope_expiry_and_outside_old_radius(self):
        t = DropTracker()
        t.add((100, 100), set(), 0)
        item = dict(actor=9, id=2, position=(170, 100))
        self.assertEqual(t.eligible([item], 1), [item])
        self.assertEqual(t.eligible([item], 25), [item])

    def test_pickup_moves_closer_with_drill_mode_off(self):
        e = self.make()
        a = LootApproach(10)
        item = dict(actor=7, id=1, position=(568, 520))
        self.assertEqual(a.step(10, self.state, item, e.terrain, [], close=True)[0], "mode")
        self.state["drill_mode"] = False
        action, p = a.step(10.2, self.state, item, e.terrain, [], close=True)
        self.assertEqual(action, "move")
        self.assertGreaterEqual(__import__("math").dist(p, item["position"]), 12)
        self.state["position"] = (568, 520)
        self.assertEqual(a.step(10.5, self.state, item, e.terrain, [])[0], "ready")

    def test_temporary_missing_item_is_not_confirmed(self):
        loot = LootCollector(0)
        i = dict(actor=1, id=2, position=(0, 0))
        self.assertEqual(loot.step(0, [i]), "key")
        self.assertEqual(loot.step(0.05, []), "wait")
        loot.step(0.12, [i])
        self.assertFalse(loot.picked)

    def test_standard_quest_shortcut_and_chat_hud_are_excluded(self):
        self.assertTrue(safe_point(512, 384, 1024, 768))
        for p in [(750, 560), (940, 500), (512, 660), (900, 100)]:
            self.assertFalse(safe_point(*p, 1024, 768))

    def test_resuming_mid_gauge_tracks_the_result_drop(self):
        e = self.make()
        e.pending = None
        self.state.update(phase=5, pressure=150, band=80)
        self.tick(e, 10)
        self.assertIsNotNone(e.pending)
        self.state["phase"] = 0
        e.game.items = [dict(actor=8, id=2, position=(512, 512))]
        self.tick(e, 11)
        self.assertIn(0x5A, e.mouse.keys)

    def test_near_top_edge_rebases_to_safe_visible_target(self):
        e = self.make()
        e.pending = None
        e.targets = [(16, 2), (16, 12)]
        self.state.update(position=(264, 40), camera=(0, 0))
        self.tick(e, 10)
        self.assertTrue(e.running)
        self.assertEqual(e.index, 0)
        self.assertEqual(e.skipped, 0)
        self.assertEqual(e.targets, [(16, 12), (16, 2)])
        self.assertEqual(e.mouse.clicks, [(264, 200)])

    def test_restarting_exhausted_route_retries_only_unconfirmed_sites(self):
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        e = self.make()
        e.pending = None
        e.terrain = MapTerrain(64, 64, bytes(4096), (512, 512))
        e.game.state = lambda: self.state
        e.index = 1  # First site was drilled.
        e.defer_drill_target(10)
        e.defer_drill_target(11)
        self.state["position"] = (584, 520)
        self.tick(e, 12)
        self.assertTrue(e.running)
        self.assertEqual(e.index, 1)
        self.assertEqual(e.targets, [(32, 32), (36, 32), (34, 32)])
        self.tick(e, e.ready_at + 0.01)
        self.assertEqual(e.pending["point"], (584, 520))

    def test_skipping_every_site_is_not_a_completed_sweep(self):
        e = self.make()
        e.pending = None
        e.targets = [(x, y) for x in range(39) for y in range(39)]
        for i in range(1521):
            e.defer_drill_target(i)
        self.tick(e, 1600)
        self.assertTrue(e.running)
        self.assertEqual((e.attempts, e.index), (0, 0))
        self.assertEqual(len(set(e.targets)), 1521)

    def test_genuine_completion_can_be_started_again(self):
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        e = self.make()
        e.pending = None
        e.index = len(e.targets)
        e.terrain = MapTerrain(64, 64, bytes(4096), (512, 512))
        e.game.state = lambda: self.state
        self.tick(e, 10)
        self.assertTrue(e.running)
        self.assertEqual(e.index, 0)
        self.tick(e, 10.4)
        self.assertTrue(e.mouse.clicks)

    def test_disconnected_component_replans_without_restart(self):
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        e = self.make()
        e.pending = None
        cells = bytearray(64 * 64)
        for y in range(64):
            cells[y * 64 + 40] = 1
        e.terrain = MapTerrain(64, 64, cells, (512, 512))
        self.state["position"] = (800, 512)
        e.game.state = lambda: self.state
        e.game.terrain = lambda state: MapTerrain(64, 64, cells, state["position"])
        self.tick(e, 10)
        self.assertTrue(e.running)
        self.assertIn((50, 32), e.terrain.reachable)
        self.assertTrue(all(x > 40 for x, y in e.targets))

    def test_blocked_feet_walk_back_before_drilling_without_losing_progress(self):
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        e = self.make()
        self.state.update(position=(520, 520), drill_mode=True)
        cells = bytearray(4096)
        for y in range(31, 34):
            for x in range(31, 34):
                cells[y * 64 + x] = 1
        e.terrain = MapTerrain(64, 64, cells, self.state["position"])
        e.targets = [(28, 32), (30, 32)]
        e.index = 1
        e.attempts = 49
        with patch("trickster_helper.engine.monsters", return_value=[]):
            self.tick(e, 10)
            self.assertEqual(e.mouse.keys, [0x44])
            self.state["drill_mode"] = False
            self.tick(e, 10.7)
            destination = e.mouse.clicks[-1]
            self.assertIn(tuple(v // 16 for v in destination), e.terrain.reachable)
            self.assertIsNone(e.pending)
            self.state["position"] = destination
            self.tick(e, 11)
            self.tick(e, 11.2)
            self.assertEqual(e.mouse.keys, [0x44, 0x44])
            self.state["drill_mode"] = True
            self.tick(e, 12)
        self.assertTrue(e.running)
        self.assertIsNotNone(e.pending)
        self.assertEqual((e.attempts, e.index), (49, 1))

    def test_return_guard_rejects_second_wall_and_portal(self):
        from trickster_helper.navigation.portal_escape import clear_walk
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        cells = bytearray(4096)
        cells[32 * 64 + 32] = cells[32 * 64 + 34] = 1
        terrain = MapTerrain(64, 64, cells, (520, 520))
        self.assertTrue(clear_walk(terrain, (520, 520), (536, 520), (), leave_blocked_tile=True))
        self.assertFalse(clear_walk(terrain, (520, 520), (568, 520), (), leave_blocked_tile=True))
        self.assertFalse(
            clear_walk(terrain, (520, 520), (536, 520), ((529, 514, 532, 528, 3),), leave_blocked_tile=True)
        )

    def test_focus_recovers_without_input_and_stop_cancels_wait(self):
        e = self.make()
        e.pending = None
        e.mouse.foreground = lambda: False
        self.tick(e, 10)
        self.assertTrue(e.running)
        self.assertFalse(e.mouse.clicks)
        e.mouse.foreground = lambda: True
        self.tick(e, 10.7)
        self.assertTrue(e.mouse.clicks)
        e.mouse.foreground = lambda: False
        self.tick(e, 11)
        e.toggle()
        self.assertFalse(e.running)
        self.assertFalse(e.wait_reason)

    def test_continuous_map_change_uses_new_route_and_keeps_count(self):
        from trickster_helper.navigation.terrain import Terrain as MapTerrain

        e = self.make()
        e.attempts = 49
        self.state.update(map_index=2, position=(520, 520))
        e.game.terrain = lambda state: MapTerrain(64, 64, bytes(4096), state["position"])
        self.tick(e, 10)
        self.assertEqual((e.running, e.map_index, e.attempts), (True, 2, 49))
        self.assertEqual(e.mouse.drill_map, (2, e.terrain))
        self.assertIsNone(e.pending)

    def test_original_stop_reason_survives_later_chat_pause(self):
        e = self.make()
        e.pause("original automatic stop")
        e.pause("later chat pause")
        self.assertEqual(e.last_stop["message"], "original automatic stop")
        self.assertEqual(len(e.stop_history), 1)

    def test_magpie_screen_coordinates_are_classified_in_render_space(self):
        import ctypes as c
        from ctypes import wintypes as w

        m = RealMouse(1)
        m.scaled_window = lambda: 2
        bounds = dict(
            SrcLeft=100,
            SrcTop=200,
            SrcRight=1636,
            SrcBottom=1352,
            DestLeft=500,
            DestTop=100,
            DestRight=2548,
            DestBottom=1636,
        )

        def rect(hwnd, ptr):
            r = c.cast(ptr, c.POINTER(w.RECT)).contents
            r.left = 0
            r.top = 0
            r.right = 1536
            r.bottom = 1152
            return 1

        def origin(hwnd, ptr):
            p = c.cast(ptr, c.POINTER(w.POINT)).contents
            p.x = 100
            p.y = 200
            return 1

        with (
            patch("trickster_helper.engine.u.GetClientRect", side_effect=rect),
            patch("trickster_helper.engine.u.ClientToScreen", side_effect=origin),
            patch(
                "trickster_helper.engine.u.GetPropW",
                side_effect=lambda hwnd, name: bounds[name.split(".")[1]],
            ),
        ):
            self.assertTrue(m.is_world_screen((1524, 868), {"render": (1024, 768)}))
            self.assertFalse(m.is_world_screen((2000, 1220), {"render": (1024, 768)}))

    def test_continuous_mode_does_not_finish_after_first_drill(self):
        e = self.make()
        e.trial = None
        self.tick(e, 10)
        self.tick(e, 10.46)
        self.assertEqual(e.attempts, 1)
        self.assertTrue(e.running)
        self.assertFalse(e.finish_trial)

    def test_drop_under_top_hud_tries_z_without_mouse_movement(self):
        e = self.make()
        self.state.update(position=(420, 90), camera=(0, 0))
        a = LootApproach(10)
        item = dict(actor=7, id=1, position=(440, 70))
        self.assertEqual(a.step(10, self.state, item, e.terrain, []), ("ready", None))
        self.assertEqual(a.step(10.5, self.state, item, e.terrain, [], close=True), ("ready", None))

    def test_new_equipped_drill_is_authority_over_broken_cached_drill(self):
        import struct

        fake = type(
            "EquipmentReader",
            (),
            {
                "pointer": lambda self, address: 2000,
                "read": lambda self, address, size: struct.pack("<i", 500),
            },
        )()
        result = RealGame.drill_equipment(fake, 100, 1000)
        self.assertEqual(result["life"], 500)
        self.assertTrue(result["drill_swap_pending"])

    def test_stale_old_drill_wait_does_not_block_restart(self):
        e = self.make()
        e.pending = None
        self.state.update(phase=7, actor_phase=0, drill_mode=False, gauge_visible=False)
        self.assertEqual(workflow_phase(self.state, None, False), 0)
        self.assertEqual(workflow_phase(self.state, {"time": 1}, False), 7)
        self.assertEqual(workflow_phase(self.state, None, True), 7)

    def test_replaced_equipment_refreshes_mode_once(self):
        e = self.make()
        e.pending = None
        self.state.update(equipped_drill=2000, cached_drill=1000, drill_swap_pending=True)
        self.tick(e, 10)
        self.assertEqual(e.mouse.keys, [0x44])
        self.assertEqual(e.drill_seen, 2000)


if __name__ == "__main__":
    unittest.main()
