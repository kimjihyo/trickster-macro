import math
import queue
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import trickster_helper.hunt.hunter as h
from trickster_helper.game.actors import MONSTER_VTABLES
from trickster_helper.hunt.settings import DEFAULTS, validate_settings
from trickster_helper.navigation.patrol import Patrol, center
from trickster_helper.navigation.terrain import Terrain


class HuntTests(unittest.TestCase):
    def make(self):
        self.keys = []
        self.clicks = []
        self.stops = []
        game = SimpleNamespace(
            other_characters=lambda s: [],
            ground_items=lambda s, radius=None: [],
            read=lambda a, n: (_ for _ in ()).throw(OSError("missing")),
        )
        terrain = Terrain(64, 64, bytes(64 * 64), (512, 512))
        e = SimpleNamespace(
            game=game,
            terrain=terrain,
            events=queue.Queue(),
            mouse=SimpleNamespace(tap_key=self.keys.append, click=lambda p, s: self.clicks.append(p)),
            pause=self.stops.append,
            notify=lambda t: None,
            pickups=0,
            pickup_keys=0,
            trial=3,
            trial_start=0,
            attempts=0,
        )
        x = h.Hunter(e)
        x.page = (0, 0)
        x.slots = [dict(slot=1, key=0x70, skill=0, item=123, category=10, count=1)]
        x.bar_signature = h.signature(x.slots)
        x.next_bar = 100
        x.next_players = 100
        x.next_scan = 100
        x.planner = h.HuntPlanner(terrain)
        x.settings = validate_settings(DEFAULTS)
        x.patrol = []
        x.read_attack_target = lambda state: x.target
        x.fresh_click_target = lambda state: (x.aim.point(x.target), state) if x.target else (None, None)
        return x

    def test_vitals_offsets(self):
        raw = bytearray(0x30)
        for offset, value in [(0, 500), (4, 80), (0x14, 200), (0x2C, 1000)]:
            struct.pack_into("<i", raw, offset, value)
        g = SimpleNamespace(read=lambda a, n: bytes(raw))
        self.assertEqual(h.vitals(g, {"actor": 123}), dict(hp=500, mp=80, max_hp=1000, max_mp=200))

    def test_recovery_preempts_attack(self):
        x = self.make()
        with patch.object(h, "vitals", return_value=dict(hp=300, mp=100, max_hp=1000, max_mp=200)):
            x.tick({}, 10)
        self.assertEqual(self.keys, [0x70])
        self.assertFalse(self.clicks)

    def test_empty_hp_potions_continue_combat_below_twenty_percent(self):
        x, state, attack = self.combat()
        x.slots[0]["count"] = 0
        with patch.object(h, "vitals", return_value=dict(x.health, hp=15)):
            x.tick(state, 10)
        self.assertFalse(self.stops)
        self.assertEqual(self.keys, [0x6F + attack["slot"]])

    def test_expended_potion_slot_can_disappear_without_stopping_combat(self):
        x, state, attack = self.combat()
        x.next_bar = 0
        with (
            patch.object(h, "vitals", return_value=dict(x.health, hp=15)),
            patch.object(h, "hotbar", return_value=(x.page, [])),
        ):
            x.tick(state, 10)
        self.assertFalse(self.stops)
        self.assertEqual(self.keys, [0x6F + attack["slot"]])

    def test_zero_hp_tries_potion_once_and_waits_without_stopping(self):
        x, state, _ = self.combat()
        x.trial_deadline = 10.5
        with patch.object(h, "vitals", return_value=dict(x.health, hp=0)):
            x.tick(state, 10)
            x.tick(state, 12)
        self.assertFalse(self.stops)
        self.assertEqual(self.keys, [0x70])
        self.assertFalse(self.clicks)
        self.assertEqual(x.stage, "HP 회복 대기")

    def test_zero_hp_without_potions_waits_then_resumes_on_recovery(self):
        x, state, attack = self.combat()
        x.slots[0]["count"] = 0
        x.trial_deadline = 10.5
        with patch.object(h, "vitals", return_value=dict(x.health, hp=0)):
            x.tick(state, 10)
            x.tick(state, 12)
        self.assertFalse(self.stops)
        self.assertFalse(self.keys)
        self.assertFalse(self.clicks)
        with (
            patch.object(h, "vitals", return_value=dict(x.health, hp=15)),
            patch.object(h, "monsters", return_value=x.mobs),
        ):
            x.tick(state, 13)
        self.assertFalse(self.stops)
        self.assertEqual(self.keys, [0x6F + attack["slot"]])
        self.assertIsNone(x.zero_hp_since)

    def test_changed_hotbar_stops(self):
        x = self.make()
        x.next_bar = 0
        with (
            patch.object(h, "vitals", return_value=dict(hp=1000, mp=200, max_hp=1000, max_mp=200)),
            patch.object(h, "hotbar", return_value=((0, 1), x.slots)),
        ):
            x.tick({}, 10)
        self.assertTrue(self.stops)
        self.assertFalse(self.keys)

    def test_vanished_monster_does_not_count_as_kill(self):
        x = self.make()
        x.target = dict(actor=1, id=2, hp=300, max_hp=500, phase=0, position=(500, 500))
        x.next_scan = 100
        x.mobs = []
        with patch.object(h, "vitals", return_value=dict(hp=1000, mp=200, max_hp=1000, max_mp=200)):
            x.tick({"drill_mode": False, "position": (512, 512), "actor_phase": 0, "phase": 0}, 10)
        self.assertEqual(x.kills, 0)
        self.assertIsNotNone(x.target)
        x.refresh_target({}, 11.3)
        self.assertIsNone(x.target)

    def test_zero_hp_counts_then_loots(self):
        x = self.make()
        m = dict(actor=1, id=2, hp=0, max_hp=500, phase=3, position=(500, 500))
        x.target = dict(m, hp=10)
        x.mobs = [m]
        x.next_scan = 100
        with patch.object(h, "vitals", return_value=dict(hp=1000, mp=200, max_hp=1000, max_mp=200)):
            x.tick({"drill_mode": False, "position": (512, 512), "actor_phase": 0, "phase": 0}, 10)
        self.assertEqual(x.kills, 1)
        self.assertGreater(x.loot_until, 10)
        self.assertFalse(self.clicks)
        self.assertNotIn(0x1B, self.keys)

    def test_loot_waits_until_attack_animation_finishes(self):
        from trickster_helper.loot import LootCollector

        x = self.make()
        x.collector = LootCollector(10)
        self.assertTrue(x.collect({"actor_phase": 5, "position": (512, 512)}, 12))
        self.assertFalse(self.clicks)
        self.assertFalse(self.stops)

    def combat(self):
        x = self.make()
        x.health = dict(hp=1000, mp=200, max_hp=1000, max_mp=200)
        x.target = dict(actor=1, id=2, hp=300, max_hp=500, phase=0, position=(560, 512))
        x.mobs = [x.target.copy()]
        x.last_hp = 300
        x.damage_at = 10
        x.target_since = 10
        attack = dict(
            id=1004,
            name="공격",
            role="attack",
            enabled=True,
            slot=4,
            interval=5,
            range=80,
            priority=10,
            animation=1,
            target="self",
        )
        buff = dict(
            id=1002,
            name="버프",
            role="buff",
            enabled=True,
            slot=6,
            interval=120,
            range=80,
            priority=1,
            animation=1,
            target="instant",
        )
        x.skills = [buff, attack]
        state = dict(
            position=(512, 512), camera=(0, 128), render=(1024, 768), drill_mode=False, actor_phase=0, phase=0
        )
        return x, state, attack

    def test_arrival_attacks_in_same_tick_before_buff(self):
        x, state, attack = self.combat()
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        self.assertEqual(self.keys, [0x73])
        self.assertFalse(self.clicks)
        x.handle_cast(state, 10.2)
        self.assertEqual(self.clicks, [(560, 480)])
        self.assertFalse(self.stops)

    def test_basic_attack_does_not_delay_a_skill_about_to_be_ready(self):
        x, state, attack = self.combat()
        x.scheduler.next_use[attack["id"]] = 10.4
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
            self.assertFalse(self.clicks)
            self.assertFalse(self.keys)
            x.tick(state, 10.4)
        self.assertEqual(self.keys, [0x73])
        self.assertFalse(self.clicks)

    def test_basic_attack_still_available_during_long_skill_cooldown(self):
        x, state, attack = self.combat()
        x.scheduler.next_use[attack["id"]] = 15
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        self.assertEqual(self.clicks, [(560, 480)])
        self.assertFalse(self.keys)

    def test_ready_area_skill_wins_when_live_target_enters_range_before_basic_click(self):
        x, state, attack = self.combat()
        attack.update(cast="instant", radius=32)
        fresh = dict(x.target, position=(536, 512))

        def read_target(_):
            x.target = fresh
            return fresh

        x.read_attack_target = read_target
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        self.assertEqual(self.keys, [0x73])
        self.assertFalse(self.clicks)
        self.assertEqual(x.scheduler.attempt["skill"]["id"], attack["id"])

    def test_spell_only_waits_through_cooldown_then_casts_without_attacking(self):
        x, state, attack = self.combat()
        x.settings["basic_attack"] = False
        x.scheduler.next_use[attack["id"]] = 15
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
            x.tick(state, 14.7)
            x.tick(state, 15)
        self.assertFalse(self.clicks)
        self.assertEqual(self.keys, [0x73])

    def test_approaches_for_ready_spell_while_longer_range_spell_is_cooling_down(self):
        x, state, attack = self.combat()
        attack.update(cast="instant", range=32, radius=32)
        longer = dict(attack, id=1005, slot=5, range=200, radius=200)
        x.skills.append(longer)
        x.scheduler.next_use[longer["id"]] = 20
        x.move_at = 10
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
            self.assertEqual(len(self.clicks), 1)
            self.assertTrue(h.clear_of_monsters(self.clicks[0], x.mobs))
            state["position"] = self.clicks[0]
            x.tick(state, 10.2)
        self.assertEqual(self.keys, [0x73])
        self.assertEqual(len(self.clicks), 1)

    def test_ready_shorter_slot_opens_after_approach_even_when_f4_already_reaches(self):
        x, state, f4 = self.combat()
        f3 = dict(f4, id=2111, slot=3, cast="instant", range=32, radius=32)
        x.skills = [f4, f3]
        x.move_at = 10
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
            self.assertFalse(self.keys)
            self.assertEqual(len(self.clicks), 1)
            state["position"] = self.clicks[0]
            x.tick(state, 10.25)
        self.assertEqual(self.keys, [0x72])

    def test_long_range_opener_is_available_when_no_safe_approach(self):
        x, state, f4 = self.combat()
        x.skills = [dict(f4, id=2111, slot=3, cast="instant", range=32, radius=32), f4]
        with (
            patch.object(h, "vitals", return_value=x.health),
            patch.object(x, "approach", return_value=False),
        ):
            x.tick(state, 10)
        self.assertEqual(self.keys, [0x73])

    def test_slot_priority_follows_loadout_across_attack_types(self):
        for mode in ("target", "ground", "self", "instant"):
            with self.subTest(mode=mode):
                x, state, other = self.combat()
                first = dict(other, id=9908, slot=2, cast=mode, radius=80)
                x.skills = [dict(other, id=9021, slot=7), dict(other, role="passive", slot=1), first]
                with patch.object(h, "vitals", return_value=x.health):
                    x.tick(state, 10)
                self.assertEqual(self.keys, [0x71])
                self.assertFalse(self.clicks)

    def test_targeted_ranged_loadout_opens_without_walking_into_melee_range(self):
        x, state, attack = self.combat()
        x.target["position"] = (632, 512)
        x.mobs = [x.target.copy()]
        x.skills = [dict(attack, id=9201, slot=1, cast="target", range=200)]
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        self.assertEqual(self.keys, [0x70])
        self.assertFalse(self.clicks)

    def test_basic_only_loadout_can_still_attack(self):
        x, state, _ = self.combat()
        x.skills = []
        x.settings["basic_attack"] = True
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        self.assertEqual(self.clicks, [(560, 480)])
        self.assertFalse(self.keys)

    def test_trial_limit_with_live_primary_finishes_looting_without_new_attacks(self):
        x, state, _ = self.combat()
        x.finish_trial = True
        with (
            patch.object(h, "vitals", return_value=x.health),
            patch.object(x, "collect", side_effect=[True, False]),
        ):
            x.tick(state, 10)
            self.assertFalse(self.stops)
            x.tick(state, 10.2)
        self.assertTrue(self.stops)
        self.assertFalse(self.keys)
        self.assertFalse(self.clicks)

    def test_late_drop_on_route_preempts_approach_to_unengaged_target(self):
        x, state, _ = self.combat()
        drop = dict(actor=27, id=8, position=(520, 512))
        x.tracker.add((520, 512), set(), 9.4)
        x.adopt_target(x.target, state, 10, "test")
        x.e.game.ground_items = lambda s, radius=None: [drop]
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10.2)
            x.tick(state, 10.4)
        self.assertEqual(self.keys, [0x5A])
        self.assertFalse(self.clicks)

    def test_mixed_mode_aborts_basic_click_when_skill_becomes_ready_during_aim(self):
        x, state, attack = self.combat()
        x.scheduler.next_use[attack["id"]] = 11
        with (
            patch.object(h, "vitals", return_value=x.health),
            patch.object(h.time, "monotonic", side_effect=[100, 100.3]),
        ):
            x.tick(state, 10)
        self.assertFalse(self.clicks)
        self.assertFalse(self.keys)
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 11)
        self.assertEqual(self.keys, [0x73])

    def test_mp_potion_can_enable_skill_above_normal_mp_threshold(self):
        x, state, attack = self.combat()
        x.health["mp"] = 70
        x.scheduler.mp_cost[attack["id"]] = 40
        x.slots.append(dict(slot=2, key=0x71, skill=0, item=456, category=11, count=1))
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        self.assertEqual(self.keys, [0x71])
        self.assertFalse(self.clicks)

    def test_fresh_dead_target_prevents_skill_key_even_if_cached_alive(self):
        x, state, _ = self.combat()
        del x.read_attack_target
        with (
            patch.object(h, "vitals", return_value=x.health),
            patch.object(h, "live_target_snapshot", return_value=None),
        ):
            x.tick(state, 10)
        self.assertFalse(self.keys)
        self.assertIsNone(x.scheduler.attempt)
        self.assertEqual(x.next_scan, 0)

    def test_death_after_targeted_key_cancels_selection_without_left_click(self):
        x, state, _ = self.combat()
        state.update(root=1, map_index=1)
        x.e.game.state = lambda: state
        cancelled = []
        x.e.mouse.cancel_skill = cancelled.append
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
            x.mobs[0]["hp"] = 0
            x.tick(state, 10.2)
        self.assertEqual(self.keys, [0x73])
        self.assertEqual(cancelled, [state])
        self.assertFalse(self.clicks)
        self.assertEqual(x.kills, 1)
        self.assertIsNone(x.scheduler.attempt)
        self.assertFalse(self.stops)

    def test_drill_defense_casts_missing_buff_before_nearby_attack(self):
        x, state, _ = self.combat()
        x.defense_radius = 144
        x.defense_anchor = state["position"]
        with (
            patch.object(h, "vitals", return_value=x.health),
            patch.object(h, "active_effect_skills", return_value=set()),
        ):
            x.tick(state, 10)
        self.assertEqual(self.keys, [0x75])
        self.assertFalse(self.clicks)
        self.assertEqual(x.scheduler.attempt["skill"]["role"], "buff")

    def test_drill_defense_skips_active_buff_and_attacks(self):
        x, state, _ = self.combat()
        x.defense_radius = 144
        x.defense_anchor = state["position"]
        with (
            patch.object(h, "vitals", return_value=x.health),
            patch.object(h, "active_effect_skills", return_value={1002}),
        ):
            x.tick(state, 10)
        self.assertEqual(self.keys, [0x73])

    def test_moving_beyond_skill_range_retargets_without_pause(self):
        x, state, attack = self.combat()
        x.scheduler.begin(attack, x.health, h.identity(x.target), 10)
        x.target["position"] = (650, 512)
        self.assertTrue(x.handle_cast(state, 10.2))
        self.assertEqual(self.clicks, [(650, 480)])
        self.assertFalse(self.stops)

    def test_missing_target_replans_without_escape_or_pause(self):
        x, state, attack = self.combat()
        x.scheduler.begin(attack, x.health, h.identity(x.target), 10)
        x.abandon(10.1, "대상 이탈")
        self.assertIsNone(x.target)
        self.assertIsNone(x.scheduler.attempt)
        self.assertFalse(self.stops)
        self.assertFalse(self.keys)

    def test_approach_rescans_before_old_movement_delay(self):
        x, state, _ = self.combat()
        self.assertTrue(x.approach((680, 512), state, 10))
        self.assertLessEqual(x.next_input, 10.1)
        x.approach((680, 512), state, 10.1)
        self.assertEqual(len(self.clicks), 1)
        self.assertGreater(x.movement.suppressed, 0)

    def test_skill_animation_phase20_prevents_movement_interrupt(self):
        x, state, attack = self.combat()
        x.action_gate.start(10, 2.8)
        x.target["position"] = (800, 512)
        x.mobs = [x.target.copy()]
        state["actor_phase"] = 20
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10.4)
        self.assertFalse(self.keys)
        self.assertFalse(self.clicks)

    def test_completed_animation_releases_before_configured_maximum(self):
        x, state, attack = self.combat()
        x.action_gate.start(10, 2.8)
        x.action_gate.blocked(10.2, 20)
        x.action_gate.blocked(10.5, 0)
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10.7)
        self.assertEqual(self.keys, [0x73])

    def test_hp_damage_before_target_click_does_not_confirm_skill(self):
        x, state, attack = self.combat()
        x.scheduler.begin(attack, x.health, h.identity(x.target), 10)
        x.last_damage = True
        x.handle_cast(state, 10.2)
        self.assertEqual(x.scheduler.stats["accepted"], 0)
        self.assertTrue(x.scheduler.attempt["clicked"])

    def test_target_position_is_refreshed_between_key_and_click(self):
        x, state, attack = self.combat()
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        x.mobs[0]["position"] = (600, 512)
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10.2)
        self.assertEqual(self.clicks, [(600, 480)])


class ControlTests(unittest.TestCase):
    def test_line_smoothing_rejects_diagonal_corner_cut(self):
        from trickster_helper.navigation.geometry import line_clear

        terrain = SimpleNamespace(reachable={(0, 0), (1, 1), (0, 1)})
        self.assertFalse(line_clear(terrain, (0, 0), (1, 1)))

    def test_line_smoothing_does_not_cross_wall(self):
        from trickster_helper.navigation.geometry import line_clear

        terrain = SimpleNamespace(
            reachable={(x, y) for x in range(10) for y in range(10)} - {(5, y) for y in range(10)}
        )
        self.assertFalse(line_clear(terrain, (2, 2), (8, 2)))
        self.assertTrue(line_clear(terrain, (2, 2), (4, 3)))

    def test_motion_latch_allows_changed_goal_and_stall_retry(self):
        from trickster_helper.hunt.control import MovementLatch

        latch = MovementLatch()
        self.assertTrue(latch.should_send((600, 480), (500, 500), 10))
        self.assertFalse(latch.should_send((600, 480), (520, 500), 10.1))
        self.assertTrue(latch.should_send((600, 480), (520, 500), 10.6))
        self.assertTrue(latch.should_send((500, 650), (520, 500), 10.7))

    def test_action_gate_has_upper_bound_when_phase_is_stuck(self):
        from trickster_helper.hunt.control import ActionGate

        gate = ActionGate()
        gate.start(10, 1)
        self.assertTrue(gate.blocked(10.2, 20))
        self.assertFalse(gate.blocked(12, 20))


class AimTests(unittest.TestCase):
    def test_failed_point_rotates_and_verified_point_is_retained(self):
        from trickster_helper.hunt.control import AimPolicy

        aim = AimPolicy()
        mob = dict(template=10, position=(500, 500))
        self.assertEqual(aim.point(mob), (500, 468))
        aim.result(mob, 32, False)
        self.assertEqual(aim.point(mob), (500, 452))
        aim.result(mob, 48, True)
        other = dict(mob, position=(800, 800))
        self.assertEqual(aim.point(other), (800, 752))
        aim.result(other, 48, False)
        self.assertEqual(aim.offset(other), 48)

    def test_calibration_never_leaves_bounded_body_offsets(self):
        from trickster_helper.hunt.control import AimPolicy

        aim = AimPolicy()
        mob = dict(template=10, position=(500, 500))
        for _ in range(20):
            offset = aim.offset(mob)
            self.assertIn(offset, (16, 32, 48))
            aim.result(mob, offset, False)


class InputBoundaryTests(unittest.TestCase):
    def game(self):
        raw = bytearray(0x1F4)
        struct.pack_into("<I", raw, 0, 0xA30000 + next(iter(MONSTER_VTABLES)))
        struct.pack_into("<HH", raw, 0x38, 7, 3)
        struct.pack_into("<I", raw, 0x64, 100)
        struct.pack_into("<hh", raw, 0x6C, 700, 600)
        struct.pack_into("<i", raw, 0x1C4, 100)
        latest = dict(root=100, map_index=10, camera=(200, 200), position=(650, 600))
        return (
            SimpleNamespace(base=0xA30000, read=lambda a, n: bytes(raw[:n]), state=lambda: latest),
            raw,
            latest,
        )

    def test_input_reads_current_actor_and_camera_not_cached_scan(self):
        game, raw, latest = self.game()
        x = h.Hunter(SimpleNamespace(game=game))
        x.target = dict(actor=200, id=7, hp=200, max_hp=300, position=(500, 500))
        point, state = x.fresh_click_target(dict(root=100, map_index=10, camera=(0, 0)))
        self.assertEqual(point, (700, 568))
        self.assertEqual(state["camera"], (200, 200))

    def test_dead_or_reused_actor_is_never_clicked(self):
        game, raw, latest = self.game()
        x = h.Hunter(SimpleNamespace(game=game))
        x.target = dict(actor=200, id=8, hp=200, max_hp=300, position=(500, 500))
        self.assertEqual(x.fresh_click_target(dict(root=100, map_index=10)), (None, None))
        x.target["id"] = 7
        struct.pack_into("<i", raw, 0x1C4, 0)
        self.assertEqual(x.fresh_click_target(dict(root=100, map_index=10)), (None, None))

    def test_hunt_loot_uses_only_one_z_and_skips_far_drop(self):
        from trickster_helper.loot import LootCollector

        keys = []
        clicks = []
        stops = []
        item = dict(actor=1, id=2, position=(1500, 1500))
        game = SimpleNamespace(ground_items=lambda state, radius=None: [item])
        engine = SimpleNamespace(
            game=game,
            terrain=None,
            mouse=SimpleNamespace(tap_key=keys.append, click=lambda *args: clicks.append(args)),
            pause=stops.append,
            pickups=0,
            pickup_keys=0,
            trial=None,
        )
        x = h.Hunter(engine)
        x.tracker.add((1500, 1500), set(), 10)
        x.collector = LootCollector(10)
        state = dict(position=(500, 500), actor_phase=0)
        with patch("trickster_helper.hunt.hunter.LootApproach.step", return_value=("move", (600, 500))):
            x.collect(state, 10)
        self.assertFalse(keys)
        self.assertTrue(clicks)
        self.assertFalse(stops)
        self.assertIsNotNone(x.collector)
        self.assertNotIn((1, 2), x.tracker.ignored)


class MovingInputTests(unittest.TestCase):
    def test_prediction_uses_camera_relative_motion_and_caps_offset(self):
        from trickster_helper.hunt.control import CursorIntercept

        predictor = CursorIntercept()
        predictor.sample((500, 500), (0, 0), 10)
        self.assertEqual(predictor.sample((520, 500), (20, 0), 10.02), (520, 500))
        point = predictor.sample((550, 500), (20, 0), 10.04)
        self.assertGreater(point[0], 550)
        self.assertLessEqual(point[0], 562)

    def test_prediction_resets_on_warp_instead_of_aiming_far_ahead(self):
        from trickster_helper.hunt.control import CursorIntercept

        predictor = CursorIntercept()
        predictor.sample((500, 500), (0, 0), 10)
        self.assertEqual(predictor.sample((900, 500), (0, 0), 10.02), (900, 500))

    def test_click_tracks_motion_over_several_frames_before_press(self):
        from trickster_helper.win32.input import Mouse

        mouse = Mouse(1)
        events = []
        mouse.foreground = lambda: True
        mouse.blocked = lambda p, s: None
        mouse.move_to = lambda p, s: events.append(("move", p))
        mouse.button = lambda down: events.append(("button", down))
        points = iter([(500 + i * 4, 500) for i in range(4)])

        def resolve():
            return next(points), dict(camera=(0, 128), render=(1024, 768))

        with (
            patch("trickster_helper.engine.time.sleep"),
            patch(
                "trickster_helper.engine.time.perf_counter", side_effect=[10, 10, 10.02, 10.04, 10.06, 10.06]
            ),
        ):
            self.assertTrue(mouse.click_tracked(resolve))
        self.assertEqual([e[0] for e in events], ["move"] * 4 + ["button"] * 2)
        self.assertGreaterEqual(events[3][1][0], 512)

    def test_target_disappearing_during_hover_is_not_clicked(self):
        from trickster_helper.win32.input import Mouse

        mouse = Mouse(1)
        buttons = []
        mouse.move_to = lambda p, s: None
        mouse.button = buttons.append
        values = iter([((500, 500), dict(camera=(0, 128), render=(1024, 768))), (None, None)])
        with patch("trickster_helper.engine.time.sleep"):
            self.assertFalse(mouse.click_tracked(lambda: next(values)))
        self.assertFalse(buttons)


class HuntFilterTests(unittest.TestCase):
    """Monster and item filters for auto hunt: names typed by the user, all maps."""

    make = HuntTests.make
    combat = HuntTests.combat

    def filtered(self, monsters=None, items=None):
        x = self.make()
        x.settings = validate_settings(dict(DEFAULTS, monster_filter=monsters, item_filter=items))
        x.health = dict(hp=1000, mp=200, max_hp=1000, max_mp=200)
        x.next_bar = x.next_players = x.next_scan = 10**9  # no hotbar/player/monster rescans
        return x

    @staticmethod
    def mob(ident, name, x):
        return dict(actor=ident, id=ident, name=name, hp=100, max_hp=100, phase=0, position=(x, 512))

    STATE = {
        "drill_mode": False,
        "position": (512, 512),
        "actor_phase": 0,
        "phase": 0,
        "map_index": 31,
        "camera": (0, 128),
        "render": (1024, 768),
    }

    def test_settings_keep_clean_filters(self):
        s = validate_settings(
            dict(DEFAULTS, monster_filter=[" 메로우 ", "메로우", "", 5], item_filter=["카오스 드릴", ""])
        )
        self.assertEqual(s["monster_filter"], ["메로우"])
        self.assertEqual(s["item_filter"], ["카오스 드릴"])
        self.assertIsNone(validate_settings(DEFAULTS)["monster_filter"])  # off: hunt everything
        self.assertIsNone(validate_settings(DEFAULTS)["item_filter"])  # off: pick up everything
        # an older per-map form is not a list of names: treated as off
        self.assertIsNone(
            validate_settings(dict(DEFAULTS, monster_filter={"31": ["메로우"]}))["monster_filter"]
        )

    def test_only_chosen_monsters_become_targets(self):
        x = self.filtered(["코라퓨퓨"])
        x.mobs = [self.mob(1, "메로우", 540), self.mob(2, "코라퓨퓨", 800)]
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(dict(self.STATE), 10)
        self.assertEqual(x.target["id"], 2)

    def test_exact_names_only_and_drill_defense_hunts_everything(self):
        x = self.filtered(["코라퓨퓨"])
        mobs = [self.mob(1, "메로우", 540), self.mob(2, "코라퓨퓨", 800), self.mob(3, "코라퓨퓨 령", 900)]
        self.assertEqual([m["id"] for m in x.huntable(mobs, self.STATE)], [2])
        x.defense_radius = 200  # drill defense fights whatever comes close
        self.assertEqual(len(x.huntable(mobs, self.STATE)), 3)

    def test_nearby_unchosen_monster_does_not_take_over(self):
        x, state, _ = self.combat()
        x.settings = validate_settings(dict(DEFAULTS, monster_filter=["코라퓨퓨"]))
        x.target.update(name="코라퓨퓨", position=(900, 512))
        x.mobs = [x.target.copy(), dict(x.target, actor=3, id=4, name="메로우", position=(560, 512))]
        x.prefer_local_target(state, 10)
        self.assertEqual(x.target["id"], 2)

    def test_empty_monster_choice_pauses_and_says_why(self):
        x = self.filtered([])
        x.mobs = [self.mob(1, "메로우", 540)]
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(dict(self.STATE), 10)
        self.assertIsNone(x.target)
        self.assertIn("잡을 몬스터", self.stops[0])

    def test_search_for_chosen_monsters_lasts_longer(self):
        x = self.filtered(["코라퓨퓨"])
        x.mobs = [self.mob(1, "메로우", 540)]
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(dict(self.STATE), 10)
            x.tick(dict(self.STATE), 100)  # past the usual 60 s
            self.assertFalse(self.stops)
            self.assertIn("코라퓨퓨", x.stage)
            x.tick(dict(self.STATE), 10 + h.FILTERED_SEARCH_SECONDS + 1)
        self.assertIn("코라퓨퓨", self.stops[0])

    def test_without_monsters_it_patrols_to_unsearched_ground_and_keeps_going(self):
        x = self.filtered()
        x.patrol = Patrol(x.e.terrain, x.e.terrain.route(192, (512, 512)))
        x.mobs = []
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(dict(self.STATE), 10)
        goal = x.patrol.goal
        self.assertIsNotNone(goal)
        self.assertGreater(math.dist(center(goal), (512, 512)), 256)  # not where it stands
        self.assertTrue(self.clicks)
        # A fight carried the character somewhere else: the search goes on from there.
        x.patrol.mark((900, 900), 20)
        x.next_input = 0
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(dict(self.STATE, position=(900, 900), camera=(900 - 512, 900 - 384)), 21)
        self.assertIsNotNone(x.patrol.goal)
        self.assertGreater(math.dist(center(x.patrol.goal), (900, 900)), 256)
        self.assertLess(math.dist(center(x.patrol.goal), (900, 900)), 256 + 192 * 1.5)

    def test_item_filter_picks_up_only_chosen_items(self):
        x = self.filtered(items=["카오스 드릴"])
        ground = [
            dict(actor=7, id=7, name="증정 핑크포션", position=(520, 512)),
            dict(actor=8, id=8, name="카오스 드릴", position=(560, 512)),
        ]
        self.assertEqual([i["id"] for i in x.wanted_items(ground)], [8])
        x.settings = validate_settings(DEFAULTS)
        self.assertEqual(len(x.wanted_items(ground)), 2)
        x.settings = validate_settings(dict(DEFAULTS, item_filter=[]))
        self.assertEqual(x.wanted_items(ground), [])  # filter on, nothing chosen: pick up nothing


class DrillItemFilterSettingTests(unittest.TestCase):
    def test_drill_and_hunt_keep_separate_item_filters(self):
        from trickster_helper.hunt.settings import validate_settings

        out = validate_settings(
            dict(item_filter=["메로우의 아가미"], drill_item_filter=[" 카오스 드릴 ", ""])
        )
        self.assertEqual(out["drill_item_filter"], ["카오스 드릴"])
        self.assertIsNone(validate_settings({})["drill_item_filter"])

    def test_hunter_uses_the_filter_of_the_current_mode(self):
        x = HuntTests().make()
        x.settings.update(item_filter=["메로우의 아가미"], drill_item_filter=["카오스 드릴"])
        items = [dict(name="메로우의 아가미"), dict(name="카오스 드릴")]
        x.e.mode = "hunt"
        self.assertEqual([i["name"] for i in x.wanted_items(items)], ["메로우의 아가미"])
        x.e.mode = "drill"  # drops of monsters fought while drilling
        self.assertEqual([i["name"] for i in x.wanted_items(items)], ["카오스 드릴"])


class HuntPaceTests(unittest.TestCase):
    """Idle time found in the 2026-12-06 hunt logs (map 31, ~25 min)."""

    make = HuntTests.make
    combat = HuntTests.combat

    STATE = {
        "drill_mode": False,
        "position": (512, 512),
        "actor_phase": 0,
        "phase": 0,
        "map_index": 31,
        "camera": (0, 128),
        "render": (1024, 768),
    }

    def test_approach_starts_from_nearest_walkable_tile(self):
        # The character stood on a tile the collision grid calls solid
        # (2008,1080); terrain.path() from it is empty, so every target failed
        # in turn without a single step.
        x = self.make()
        cells = bytearray(64 * 64)
        cells[32 * 64 + 32] = 1  # the character's own tile
        x.e.terrain = Terrain(64, 64, bytes(cells), (520, 520))
        x.planner = h.HuntPlanner(x.e.terrain)
        x.mobs = []
        x.players = []
        self.assertTrue(x.approach((800, 512), dict(self.STATE), 10))
        self.assertTrue(self.clicks)

    def test_monster_fighting_over_the_drops_is_fought_first(self):
        # A monster stood on the last drop; the character swung at it
        # (actor_phase 5/23) while the macro waited "until the attack ends"
        # for 15 s and then skipped the drop.
        x = self.make()
        item = dict(actor=7, id=7, name="겔더", position=(520, 576), bounds=(-10, -10, 10, 6))
        x.ground = [item]
        x.last_ground_scan = 10**9
        x.tracker.add((520, 576), set(), 9.5)
        x.mobs = [dict(actor=3, id=4, name="코라퓨퓨", hp=100, max_hp=100, phase=0, position=(520, 592))]
        busy = dict(self.STATE, actor_phase=23)
        self.assertTrue(x.collect(busy, 10))  # a short swing: wait for it
        self.assertFalse(x.collect(busy, 10 + h.LOOT_BUSY_FIGHT + 0.1))  # fight instead
        self.assertIn("교전", x.stage)
        self.assertIsNotNone(x.collector)  # the drop is still collected afterwards
        # fighting does not count against the 15 s loot stall
        self.assertFalse(x.loot_stalled(x.stall_keys, 10 + h.LOOT_STALL_SECONDS))

    def test_area_where_approach_failed_is_avoided_for_a_while(self):
        # Monsters past an edge the grid calls walkable (x 3800-3960 while the
        # character stopped at 3656) were picked one after another.
        x = self.make()
        x.target = dict(actor=1, id=2, hp=100, max_hp=100, phase=0, position=(900, 512))
        x.approach_fail_since = 10 - h.APPROACH_GRACE - 0.1
        x.approach_failed(10, "안전한 접근 경로 없음")
        self.assertIsNone(x.target)
        beyond = dict(actor=5, id=6, hp=100, max_hp=100, phase=0, position=(930, 540))
        reachable = dict(actor=8, id=9, hp=100, max_hp=100, phase=0, position=(512, 700))
        self.assertEqual([m["id"] for m in x.approachable([beyond, reachable], 11)], [9])
        self.assertEqual(len(x.approachable([beyond, reachable], 10 + h.AVOID_SECONDS + 1)), 2)

    def test_approach_grace_is_short(self):
        self.assertLessEqual(h.APPROACH_GRACE, 0.8)


class TestIsolationTests(unittest.TestCase):
    def test_tests_never_read_the_apps_saved_settings(self):
        # 2026-12-06: the dev app saved item_filter [] and 8 loot tests failed.
        from trickster_helper.hunt import settings
        from trickster_helper.paths import APP_DIR

        self.assertNotEqual(settings.SETTINGS.parent, APP_DIR)


class LootReachTests(unittest.TestCase):
    def test_drop_just_past_the_walkable_edge_is_picked_from_the_edge(self):
        # Live: a drop at (3688,2984) with the character stopped at the edge
        # (3656,3000), 36 px away. The approach side-stepped twice and gave
        # up; Z from the edge reaches about two tiles.
        from trickster_helper.loot import LootApproach

        cells = bytearray(128 * 128)
        for y in range(128):
            for x in range(61, 128):
                cells[y * 128 + x] = 1  # nothing walkable past x = 976
        terrain = Terrain(128, 128, bytes(cells), (968, 520))
        state = dict(
            position=(968, 520), camera=(500, 200), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        item = dict(actor=1, id=1, position=(1000, 504), bounds=(-10, -17, 11, 4))
        self.assertEqual(
            LootApproach(10).step(10, state, item, terrain, [], close=True, drops=[item])[0], "ready"
        )
        far = dict(item, position=(1060, 504))  # out of Z reach: not "ready"
        self.assertNotEqual(
            LootApproach(10).step(10, state, far, terrain, [], close=True, drops=[far])[0], "ready"
        )


class TargetRetentionTests(unittest.TestCase):
    make = HuntTests.make
    combat = HuntTests.combat

    def test_missing_hash_entry_keeps_directly_verified_live_target(self):
        x, state, _ = self.combat()
        x.mobs = []
        with patch.object(h, "live_target_snapshot", return_value=x.target.copy()):
            x.refresh_target(state, 10)
        self.assertIsNotNone(x.target)
        self.assertIsNone(x.missing_since)

    def test_untouched_distant_target_gives_way_to_local_target(self):
        x, state, _ = self.combat()
        x.target["position"] = (900, 512)
        near = dict(x.target, actor=3, id=4, position=(560, 512))
        x.mobs = [x.target.copy(), near]
        x.prefer_local_target(state, 10)
        self.assertEqual(x.target["id"], 4)

    def test_wounded_current_target_is_not_switched_for_nearby_monster(self):
        x, state, _ = self.combat()
        x.target["position"] = (900, 512)
        x.damage_observed = True
        x.mobs = [x.target.copy(), dict(x.target, actor=3, id=4, position=(560, 512))]
        x.prefer_local_target(state, 10)
        self.assertEqual(x.target["id"], 2)

    def test_death_after_missing_snapshot_clears_recheck_and_counts_kill(self):
        x, state, _ = self.combat()
        x.missing_since = 9
        x.mobs = [dict(x.target, hp=0)]
        x.refresh_target(state, 10)
        self.assertEqual(x.kills, 1)
        self.assertIsNone(x.missing_since)

    def test_stalled_damaged_target_is_released_without_stopping_the_hunt(self):
        # Used to pause the whole hunt ("갑자기 정지"); now it moves on and logs why.
        x, state, _ = self.combat()
        x.damage_observed = True
        x.attack_started = 1
        x.damage_at = 1
        with patch.object(h, "vitals", return_value=x.health), self.assertLogs("trickster_helper", "WARNING"):
            x.tick(state, 15)
        self.assertIsNone(x.target)
        self.assertFalse(self.stops)
        self.assertEqual(x.blacklist[(1, 2)], 15 + h.APPROACH_SKIP_SECONDS)


class LootBatchTests(unittest.TestCase):
    def test_successful_pickup_continues_batch_and_failed_item_gets_three_tries(self):
        from trickster_helper.loot import LootCollector

        a = dict(actor=1, id=1)
        b = dict(actor=2, id=2)
        collector = LootCollector(10)
        self.assertEqual(collector.step(10, [a, b]), "key")
        self.assertEqual(collector.step(10.05, [b]), "wait")
        self.assertEqual(collector.step(10.41, [b]), "key")
        self.assertEqual(collector.step(10.80, [b]), "key")
        self.assertEqual(collector.step(11.20, [b]), "key")
        self.assertEqual(collector.step(11.60, [b]), "skip")
        self.assertEqual(collector.exhausted([a, b]), [b])
        self.assertEqual(collector.pulses, 4)


class PickupDistanceTests(unittest.TestCase):
    def test_far_drop_is_not_attempted_or_ignored_until_character_is_close(self):
        item = dict(actor=1, id=2, position=(560, 500))
        keys = []
        engine = SimpleNamespace(
            game=SimpleNamespace(ground_items=lambda s, radius=None: [item]),
            terrain=Terrain(64, 64, bytes(4096), (512, 512)),
            mouse=SimpleNamespace(tap_key=keys.append, click=lambda p, s: None),
            pickups=0,
            pickup_keys=0,
            pickup_target=None,
        )
        x = h.Hunter(engine)
        x.tracker.add((560, 500), set(), 10)
        self.assertTrue(
            x.collect(
                dict(
                    position=(500, 500), camera=(0, 128), render=(1024, 768), drill_mode=False, actor_phase=0
                ),
                10,
            )
        )
        self.assertFalse(keys)
        state = dict(
            position=(540, 500), camera=(0, 128), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        self.assertTrue(x.collect(state, 10.1))
        self.assertFalse(keys)
        x.collect(state, 10.3)
        self.assertEqual(keys, [0x5A])
        self.assertNotIn((1, 2), x.tracker.ignored)


class PostKillLootTests(unittest.TestCase):
    def make(self):
        items = []
        keys = []
        clicks = []
        terrain = Terrain(64, 64, bytes(4096), (512, 512))
        engine = SimpleNamespace(
            game=SimpleNamespace(ground_items=lambda s, radius=None: list(items)),
            terrain=terrain,
            mouse=SimpleNamespace(tap_key=keys.append, click=lambda p, s: clicks.append(p)),
            pickups=0,
            pickup_keys=0,
            pickup_target=None,
        )
        x = h.Hunter(engine)
        from trickster_helper.loot import LootCollector

        x.collector = LootCollector(10)
        x.loot_quiet_until = 10.65
        x.tracker.add((560, 500), set(), 10)
        state = dict(
            position=(500, 500), camera=(0, 128), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        return x, state, items, keys, clicks

    def test_delayed_drop_is_collected_before_next_target(self):
        x, state, items, keys, clicks = self.make()
        x.collect(state, 10.3)
        self.assertIsNotNone(x.collector)
        items.append(dict(actor=1, id=1, position=(560, 500)))
        x.collect(state, 10.5)
        self.assertTrue(clicks)
        self.assertTrue(all(__import__("math").dist(p, (560, 500)) >= 12 for p in clicks))
        self.assertFalse(keys)
        state["position"] = (540, 500)
        x.collect(state, 10.8)
        self.assertFalse(keys)
        x.collect(state, 11)
        self.assertEqual(keys, [0x5A])
        items.clear()
        x.collect(state, 11.15)
        x.collect(state, 11.3)
        self.assertEqual(x.e.pickups, 1)
        self.assertIsNotNone(x.collector)
        x.collect(state, 11.7)
        self.assertIsNone(x.collector)

    def test_ranged_kill_approaches_death_site_for_late_drop_then_uses_z(self):
        x, state, items, keys, clicks = self.make()
        x.planner = h.HuntPlanner(x.e.terrain)
        x.e.trial = None
        x.e.notify = lambda text: None
        x.confirm_kill(dict(actor=11, id=8, position=(720, 500)), set(), 10, state["position"])
        self.assertTrue(x.collect(state, 10.8))
        self.assertTrue(clicks)
        state.update(position=(680, 500), camera=(160, 128))
        self.assertTrue(x.collect(state, 11.2))
        self.assertIsNotNone(x.collector)
        items.append(dict(actor=12, id=14, position=(720, 500)))
        self.assertTrue(x.collect(state, 11.9))
        state["position"] = (708, 500)
        x.collect(state, 12.2)
        x.collect(state, 12.45)
        self.assertEqual(keys, [0x5A])
        items.clear()
        x.collect(state, 12.6)
        x.collect(state, 12.8)
        self.assertEqual(x.e.pickups, 1)

    def test_no_drop_exits_after_bounded_spawn_window(self):
        x, state, items, keys, clicks = self.make()
        x.collect(state, 10.3)
        self.assertIsNotNone(x.collector)
        x.collect(state, 10.7)
        self.assertIsNone(x.collector)
        self.assertFalse(keys)
        self.assertFalse(clicks)

    def test_collection_of_first_drop_preserves_second_ranged_death_site(self):
        x, state, items, keys, clicks = self.make()
        x.planner = h.HuntPlanner(x.e.terrain)
        x.track_kill_site((710, 500), set(), 10, state["position"])
        items.append(dict(actor=1, id=1, position=(520, 500)))
        x.collect(state, 10)
        x.collect(state, 10.2)
        self.assertEqual(keys, [0x5A])
        items.clear()
        x.collect(state, 10.35)
        x.collect(state, 10.55)
        x.collect(state, 10.75)
        self.assertTrue(clicks)
        self.assertEqual(x.stage, "원거리 처치 위치로 이동")
        self.assertEqual(x.e.pickups, 1)


class PickupInputOrderTests(unittest.TestCase):
    make = PostKillLootTests.make

    def test_no_movement_click_between_z_and_pickup_acknowledgement(self):
        x, state, items, keys, clicks = self.make()
        state["position"] = (540, 500)
        items.append(dict(actor=1, id=1, position=(560, 500)))
        x.collect(state, 10)
        x.collect(state, 10.2)
        self.assertEqual(keys, [0x5A])
        items.append(dict(actor=2, id=2, position=(700, 500)))
        x.collect(state, 10.35)
        self.assertFalse(clicks)
        self.assertEqual(keys, [0x5A])

    def test_approach_point_excludes_entire_item_icon(self):
        from trickster_helper.loot import LootApproach, pickup_ground_safe

        x, state, items, keys, clicks = self.make()
        item = dict(actor=1, id=1, position=(560, 500))
        action, point = LootApproach(10).step(10, state, item, x.e.terrain, [], close=True, drops=[item])
        self.assertEqual(action, "move")
        self.assertTrue(pickup_ground_safe(point, [item]))
        self.assertFalse(pickup_ground_safe((560, 480), [item]))


class SmoothLootApproachTests(unittest.TestCase):
    def make(self):
        from trickster_helper.loot import LootApproach

        terrain = Terrain(128, 128, bytes(128 * 128), (512, 512))
        state = dict(
            position=(512, 512), camera=(200, 128), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        return LootApproach(10), terrain, state, dict(actor=1, id=1, position=(1000, 512))

    def test_straight_path_uses_long_visible_waypoint(self):
        approach, terrain, state, item = self.make()
        action, point = approach.step(10, state, item, terrain, [], close=True, drops=[item])
        self.assertEqual(action, "move")
        self.assertGreater(__import__("math").dist(point, state["position"]), 200)

    def test_progress_does_not_reissue_movement_on_each_tick(self):
        approach, terrain, state, item = self.make()
        self.assertEqual(approach.step(10, state, item, terrain, [], close=True, drops=[item])[0], "move")
        for index in range(1, 7):
            state["position"] = (512 + index * 20, 512)
            self.assertEqual(
                approach.step(10 + index * 0.2, state, item, terrain, [], close=True, drops=[item])[0], "wait"
            )

    def test_stalled_movement_retries_without_spamming(self):
        approach, terrain, state, item = self.make()
        self.assertEqual(approach.step(10, state, item, terrain, [], close=True, drops=[item])[0], "move")
        self.assertEqual(approach.step(10.3, state, item, terrain, [], close=True, drops=[item])[0], "wait")
        self.assertEqual(approach.step(10.8, state, item, terrain, [], close=True, drops=[item])[0], "move")

    def test_waypoint_never_shortcuts_through_wall(self):
        from trickster_helper.navigation.geometry import line_clear

        approach, terrain, state, item = self.make()
        cells = bytearray(128 * 128)
        for y in range(10, 50):
            cells[y * 128 + 40] = 1
        terrain = Terrain(128, 128, bytes(cells), (512, 512))
        action, point = approach.step(10, state, item, terrain, [], close=True, drops=[item])
        self.assertEqual(action, "move")
        self.assertTrue(line_clear(terrain, (32, 32), (int(point[0]) // 16, int(point[1]) // 16)))


class LootOrbitRegressionTests(unittest.TestCase):
    def test_circling_without_path_progress_is_bounded(self):
        from trickster_helper.loot import LootApproach

        terrain = Terrain(128, 128, bytes(128 * 128), (512, 512))
        approach = LootApproach(10)
        state = dict(
            position=(512, 512), camera=(200, 128), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        item = dict(actor=1, id=1, position=(1000, 512))
        self.assertEqual(approach.step(10, state, item, terrain, [], close=True, drops=[item])[0], "move")
        for t, p in [(10.5, (512, 544)), (11, (480, 544)), (11.5, (480, 512))]:
            state["position"] = p
            approach.step(t, state, item, terrain, [], close=True, drops=[item])
        state["position"] = (512, 512)
        self.assertEqual(
            approach.step(12.1, state, item, terrain, [], close=True, drops=[item])[0], "blocked"
        )

    def test_stationary_waypoint_is_not_clicked_indefinitely(self):
        from trickster_helper.loot import LootApproach

        terrain = Terrain(128, 128, bytes(128 * 128), (512, 512))
        approach = LootApproach(10)
        state = dict(
            position=(512, 512), camera=(200, 128), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        item = dict(actor=1, id=1, position=(1000, 512))
        actions = [
            approach.step(t, state, item, terrain, [], close=True, drops=[item])[0] for t in (10, 10.8, 11.6)
        ]
        self.assertEqual(actions, ["move", "move", "blocked"])

    def test_ground_hover_refreshes_camera_without_prediction_into_item(self):
        latest = dict(root=1, map_index=1, camera=(0, 128), render=(1024, 768), position=(500, 500))
        calls = []

        def tracked(resolve, predict=True):
            calls.append(predict)
            point, state = resolve()
            self.assertEqual(state["camera"], (0, 128))
            return point is not None

        engine = SimpleNamespace(
            game=SimpleNamespace(state=lambda: latest), mouse=SimpleNamespace(click_tracked=tracked)
        )
        x = h.Hunter(engine)
        with patch.object(h, "monsters", return_value=[]):
            self.assertTrue(
                x.click_loot_ground((600, 500), dict(root=1, map_index=1), [dict(position=(700, 500))])
            )
        self.assertEqual(calls, [False])


class ThreeZPickupTests(unittest.TestCase):
    def test_failed_item_receives_exactly_three_pulses_then_skips(self):
        from trickster_helper.loot import LootCollector

        c = LootCollector(10)
        item = dict(actor=1, id=1)
        actions = [c.step(t, [item]) for t in (10, 10.2, 10.36, 10.5, 10.72, 11.08)]
        self.assertEqual(actions, ["key", "wait", "key", "wait", "key", "skip"])
        self.assertEqual(c.attempts[(1, 1)], 3)

    def test_first_success_stops_remaining_pulses(self):
        from trickster_helper.loot import LootCollector

        c = LootCollector(10)
        item = dict(actor=1, id=1)
        self.assertEqual(c.step(10, [item]), "key")
        self.assertEqual(c.step(10.05, []), "wait")
        self.assertEqual(c.step(10.2, []), "done")
        self.assertEqual(c.pulses, 1)
        self.assertEqual(len(c.picked), 1)

    def test_new_item_has_own_retry_budget(self):
        from trickster_helper.loot import LootCollector

        c = LootCollector(10)
        a = dict(actor=1, id=1)
        b = dict(actor=2, id=2)
        for t in (10, 10.4, 10.8):
            self.assertEqual(c.step(t, [a]), "key")
        self.assertEqual(c.step(11.2, [b]), "key")
        self.assertEqual(c.attempts[(2, 2)], 1)


class RealDropRegressionTests(unittest.TestCase):
    def test_overlap_without_a_clickable_pickup_tile_tries_bounded_safe_side_step(self):
        from trickster_helper.loot import LootApproach, pickup_ground_safe

        item = dict(actor=1, id=1, position=(680, 2808), bounds=(-12, -17, 13, 8))
        covered = dict(position=(680, 2808), bounds=(-34, -34, 34, 34))
        state = dict(
            position=(680, 2712), camera=(168, 2328), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        terrain = Terrain(64, 192, bytes(64 * 192), state["position"])
        nav = LootApproach(10)
        action, point = nav.step(10, state, item, terrain, [], close=True, drops=[item, covered])
        self.assertEqual(action, "move")
        self.assertTrue(pickup_ground_safe(point, [item, covered]))
        state["position"] = point
        action, other = nav.step(11, state, item, terrain, [], close=True, drops=[item, covered])
        self.assertIn(action, ("move", "ready"))
        if action == "move":
            self.assertNotEqual(point, other)
            state["position"] = other
            self.assertIn(
                nav.step(12, state, item, terrain, [], close=True, drops=[item, covered])[0],
                ("ready", "blocked"),
            )

    def test_near_drop_at_bottom_hud_edge_can_be_collected_from_the_side(self):
        from trickster_helper.loot import LootApproach, pickup_ground_safe
        from trickster_helper.navigation.geometry import safe_point

        terrain = Terrain(128, 256, bytes(128 * 256), (1624, 3736))
        item = dict(actor=1, id=28121, position=(1640, 3768), bounds=(-11, -21, 12, 5))
        state = dict(
            position=(1624, 3736), camera=(1120, 3250), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        approach = LootApproach(10)
        action, point = approach.step(10, state, item, terrain, [], close=True, drops=[item])
        self.assertEqual(action, "move")
        self.assertTrue(pickup_ground_safe(point, [item]))
        self.assertTrue(safe_point(point[0] - 1120, point[1] - 3250, 1024, 768))
        state["position"] = point
        self.assertEqual(approach.step(10.3, state, item, terrain, [], close=True, drops=[item])[0], "ready")

    def test_same_tile_while_still_approaching_is_not_a_failure(self):
        from trickster_helper.loot import LootApproach

        terrain = Terrain(128, 256, bytes(128 * 256), (1496, 3720))
        a = LootApproach(10)
        item = dict(actor=1, id=1, position=(1496, 3752), bounds=(-12, -9, 14, 8))
        s = dict(
            position=(1496, 3720), camera=(984, 3336), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        self.assertEqual(a.step(10, s, item, terrain, [], close=True, drops=[item])[0], "move")
        s["position"] = (1496, 3728)
        self.assertEqual(a.step(10.2, s, item, terrain, [], close=True, drops=[item])[0], "wait")
        s["position"] = (1496, 3736)
        self.assertEqual(a.step(10.4, s, item, terrain, [], close=True, drops=[item])[0], "ready")

    def test_real_item_rect_allows_safe_close_ground_that_old_mask_excluded(self):
        from trickster_helper.loot import pickup_ground_safe

        item = dict(position=(500, 500), bounds=(-12, -9, 14, 8))
        self.assertTrue(pickup_ground_safe((500, 480), [item]))
        self.assertFalse(pickup_ground_safe((500, 500), [item]))

    def test_player_animation_is_not_lifecycle_state(self):
        from trickster_helper.game.client import Game

        values = {
            1000: 2000,
            2000 + 0x74: 0xA30000 + 0x2C8CD0,
            1000 + 0x508: 1,
            1000 + 0x4F8: 2,
            1000 + 0x178: 2,
            1000 + 0x1C: 0,
        }
        fake = SimpleNamespace(base=0xA30000, pointer=lambda p: values[p], read=lambda p, n: bytes(n))
        result = Game.animation_state(fake, 1000)
        self.assertEqual(result["actor_phase"], 5)
        self.assertEqual(result["actor_lifecycle"], 0)

    def test_attack_recovery_blocks_loot_movement_and_z(self):
        x, state, items, keys, clicks = PostKillLootTests.make(self)
        items.append(dict(actor=1, id=1, position=(560, 500)))
        state["actor_phase"] = 5
        self.assertTrue(x.collect(state, 10))
        self.assertFalse(keys)
        self.assertFalse(clicks)


class GroundItemVisibilityTests(unittest.TestCase):
    def test_unselectable_ghost_drop_is_not_loot_target(self):
        from trickster_helper.game.client import Game

        raw = bytearray(0x224)
        struct.pack_into("<I", raw, 0x64, 1000)
        struct.pack_into("<H", raw, 0x38, 7)
        struct.pack_into("<hh", raw, 0x6C, 500, 500)
        struct.pack_into("<4h", raw, 0x84, -12, -9, 14, 8)
        raw[0x180] = 1
        memory = {
            1000 + 0x38: struct.pack("<II", 2000, 0),
            2000: struct.pack("<I", 3000),
            3000: struct.pack("<III", 0, 4000, 0),
            5000: bytes(raw),
            9000 + 0x33DC: bytes([0]),
        }
        pointers = {4008: 5000, 5000: 0xA30000 + 0x9DDC9C, 5000 + 0x220: 6000, 6000 + 0x24: 0}
        fake = SimpleNamespace(base=0xA30000, read=lambda a, n: memory[a][:n], pointer=lambda a: pointers[a])
        state = dict(root=1000, actor=9000, position=(500, 500))
        self.assertEqual(Game.ground_items(fake, state), [])
        memory[9000 + 0x33DC] = bytes([1])
        self.assertEqual(len(Game.ground_items(fake, state)), 1)


class SelfOcclusionTests(unittest.TestCase):
    def test_known_failed_approach_never_clicks_own_body(self):
        from trickster_helper.loot import LootApproach, ground_outside_self

        terrain = Terrain(256, 256, bytes(256 * 256), (1352, 1608))
        a = LootApproach(10)
        item = dict(actor=1, id=1, position=(1336, 1576), bounds=(-14, -16, 15, 9))
        state = dict(
            position=(1352, 1608),
            camera=(840, 1224),
            render=(1024, 768),
            drill_mode=False,
            actor_phase=0,
            actor_bounds=(-20, -66, 22, 6),
        )
        action, point = a.step(10, state, item, terrain, [], close=True, drops=[item])
        self.assertEqual(action, "move")
        self.assertTrue(ground_outside_self(point, state))
        self.assertNotEqual(point, (1336, 1592))

    def test_drop_directly_above_uses_side_step_when_all_close_goals_are_occluded(self):
        from trickster_helper.loot import LootApproach, ground_outside_self

        terrain = Terrain(128, 128, bytes(128 * 128), (512, 512))
        a = LootApproach(10)
        item = dict(actor=1, id=1, position=(512, 480), bounds=(-14, -16, 15, 9))
        state = dict(
            position=(512, 512), camera=(0, 128), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        action, point = a.step(10, state, item, terrain, [], close=True, drops=[item])
        self.assertEqual(action, "move")
        self.assertTrue(ground_outside_self(point, state))


class ItemEdgeMarginTests(unittest.TestCase):
    def test_near_icon_edge_is_not_a_ground_click(self):
        from trickster_helper.loot import pickup_ground_safe

        item = dict(position=(3032, 664), bounds=(-10, -13, 15, 11))
        self.assertFalse(pickup_ground_safe((3032, 648), [item]))
        self.assertTrue(pickup_ground_safe((3032, 696), [item]))


class AbortedLootMoveTests(unittest.TestCase):
    def test_aborted_click_does_not_spend_move_retry_budget(self):
        from trickster_helper.loot import LootApproach

        a = LootApproach(10)
        p = (600, 500)
        a.repeated[p] = 1
        a.waypoint = p
        a.cancel_move(p, 10.1)
        self.assertNotIn(p, a.repeated)
        self.assertIsNone(a.waypoint)

    def test_latest_hit_reaction_cancels_ground_click(self):
        latest = dict(
            root=1, map_index=1, camera=(0, 128), render=(1024, 768), position=(500, 500), actor_phase=4
        )
        mouse = SimpleNamespace(click_tracked=lambda resolve, predict=True: resolve()[0] is not None)
        x = h.Hunter(SimpleNamespace(game=SimpleNamespace(state=lambda: latest), mouse=mouse))
        self.assertFalse(x.click_loot_ground((600, 500), dict(root=1, map_index=1), []))


class PickupNearPriorityTests(unittest.TestCase):
    def test_occluded_close_position_uses_staging_instead_of_distant_z(self):
        from trickster_helper.loot import LootApproach

        terrain = Terrain(256, 128, bytes(256 * 128), (2600, 408))
        a = LootApproach(10)
        item = dict(actor=1, id=1, position=(2584, 376), bounds=(-12, -17, 13, 8))
        state = dict(
            position=(2600, 408), camera=(2088, 24), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        action, point = a.step(10, state, item, terrain, [], close=True, drops=[item])
        self.assertEqual(action, "move")
        if not a.staging:
            self.assertLessEqual(__import__("math").dist(a.goal_point, item["position"]), 20)
        state["position"] = point
        action, point = a.step(10.5, state, item, terrain, [], close=True, drops=[item])
        if action == "move":
            self.assertLessEqual(__import__("math").dist(a.goal_point, item["position"]), 20)


class LootRegressionTests(unittest.TestCase):
    def test_reused_actor_does_not_pull_hunter_to_another_drop(self):
        from trickster_helper.loot import DropTracker

        t = DropTracker()
        t.add((500, 500), set(), 10)
        item = dict(actor=1, id=2, position=(500, 500))
        self.assertEqual(t.eligible([item], 10), [item])
        reused = dict(item, position=(1400, 1000))
        self.assertEqual(t.eligible([reused], 11), [])
        t.add((1400, 1000), set(), 12)
        self.assertEqual(t.eligible([reused], 12), [reused])

    def test_offscreen_drop_uses_visible_safe_waypoint(self):
        from trickster_helper.loot import LootApproach
        from trickster_helper.navigation.geometry import safe_point

        terrain = Terrain(128, 128, bytes(128 * 128), (512, 512))
        state = dict(
            position=(512, 512), camera=(0, 128), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        action, point = LootApproach(10).step(10, state, dict(position=(1200, 512)), terrain, [])
        self.assertEqual(action, "move")
        self.assertTrue(safe_point(point[0], point[1] - 128, 1024, 768))

    def test_long_approach_continues_while_making_progress(self):
        from trickster_helper.loot import LootApproach

        terrain = Terrain(128, 128, bytes(128 * 128), (512, 512))
        approach = LootApproach(10)
        state = dict(
            position=(512, 512), camera=(0, 128), render=(1024, 768), drill_mode=False, actor_phase=0
        )
        item = dict(position=(1200, 512))
        self.assertEqual(approach.step(10, state, item, terrain, [])[0], "move")
        state.update(position=(640, 512), camera=(128, 128))
        self.assertEqual(approach.step(17, state, item, terrain, [])[0], "wait")
        self.assertEqual(approach.step(24, state, item, terrain, [])[0], "blocked")


if __name__ == "__main__":
    unittest.main()
