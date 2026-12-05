import sys, math, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import trickster_helper.hunt.hunter as h
import trickster_helper.win32.input as macro
from trickster_helper.hunt.area import plan_cast
from trickster_helper.hunt.settings import policy, validate_settings, DEFAULTS
from trickster_helper.hunt.scheduler import CastScheduler
from trickster_helper.navigation.terrain import Terrain
import test_hunt as fixtures


def mob(i, x, y, hp=100, **extra):
    return dict(actor=i, id=i, position=(x, y), hp=hp, max_hp=100, phase=0, **extra)


def meta(i=2111, mode=0):
    return dict(
        id=i,
        name="바람의 칼날" if i == 2111 else "땅가르기",
        kind="attack",
        target_mode=mode,
        slot=3,
        level=10,
    )


def state():
    return dict(
        root=1,
        map_index=1,
        position=(512, 400),
        camera=(0, 0),
        render=(1024, 768),
        drill_mode=False,
        phase=0,
        actor_phase=0,
    )


def area(mode="ground", radius=48, reach=200, minimum=1):
    return dict(cast=mode, radius=radius, range=reach, min_targets=minimum)


class AreaPolicyTests(unittest.TestCase):
    def test_automatic_attack_retry_uses_animation_but_explicit_interval_wins(self):
        automatic = policy(meta(), DEFAULTS)
        self.assertEqual(automatic["interval"], automatic["animation"])
        settings = validate_settings(dict(DEFAULTS, skills={"2111": dict(interval=7)}))
        self.assertEqual(policy(meta(), settings)["interval"], 7)

    def test_ground_skill_keeps_primary_target_in_crowd(self):
        group = [mob(i, 520 + i, 400) for i in range(1, 26)]
        target = mob(99, 630, 400)
        plan = plan_cast(area(radius=24), state(), group + [target], target, require_target=True)
        self.assertIsNotNone(plan)
        self.assertIn(target, plan["victims"])

    def test_wind_blade_is_enabled_and_key_only(self):
        p = policy(meta(), DEFAULTS)
        self.assertTrue(p["enabled"])
        self.assertEqual(p["cast"], "instant")
        self.assertTrue(p["area"])

    def test_earthquake_is_enabled_and_ground_cast(self):
        p = policy(meta(2109, 3), DEFAULTS)
        self.assertTrue(p["enabled"])
        self.assertEqual(p["cast"], "ground")

    def test_unknown_mode_is_not_automatically_used(self):
        self.assertFalse(policy(meta(99, 99), DEFAULTS)["enabled"])

    def test_explicit_mode_override_and_area_threshold(self):
        settings = validate_settings(
            dict(
                DEFAULTS,
                skills={"99": dict(cast="instant", enabled=True, interval=5, radius=64, min_targets=3)},
            )
        )
        p = policy(meta(99, 99), settings)
        self.assertTrue(p["enabled"])
        self.assertEqual(p["min_targets"], 3)
        self.assertEqual(p["radius"], 64)

    def test_passive_cannot_be_forced_to_cast(self):
        p = policy(
            dict(meta(), kind="passive"), dict(DEFAULTS, skills={"2111": dict(cast="ground", enabled=True)})
        )
        self.assertFalse(p["enabled"])

    def test_targeted_healing_is_not_used_as_an_attack(self):
        p = policy(meta(2005, 2), DEFAULTS)
        self.assertEqual(p["kind"], "heal")
        self.assertFalse(p["enabled"])

    def test_invalid_area_controls_are_rejected(self):
        for value in [dict(cast="bad"), dict(radius=float("nan")), dict(radius=0), dict(min_targets=0)]:
            with self.assertRaises(ValueError):
                validate_settings(dict(DEFAULTS, skills={"2111": value}))


class AreaPlannerTests(unittest.TestCase):
    def test_no_key_only_attack_with_no_targets(self):
        self.assertIsNone(plan_cast(area("instant"), state(), []))

    def test_self_area_excludes_ghosts_dead_and_out_of_range(self):
        mobs = [
            mob(1, 540, 400),
            mob(2, 512, 430),
            mob(3, 520, 400, targetable=False),
            mob(4, 512, 400, hp=0),
            mob(5, 700, 400),
        ]
        p = plan_cast(area("instant"), state(), mobs)
        self.assertEqual({m["id"] for m in p["victims"]}, {1, 2})

    def test_minimum_target_threshold(self):
        self.assertIsNone(plan_cast(area("instant", minimum=2), state(), [mob(1, 520, 400)]))

    def test_area_cast_keeps_current_target_when_required(self):
        mobs = [mob(1, 540, 400), mob(2, 650, 400), mob(3, 670, 410), mob(4, 660, 430)]
        p = plan_cast(area(radius=30), state(), mobs, mobs[0], require_target=True)
        self.assertIn(1, {m["id"] for m in p["victims"]})

    def test_key_only_cast_does_not_ignore_out_of_range_primary(self):
        primary = mob(1, 700, 400)
        self.assertIsNone(
            plan_cast(area("instant"), state(), [primary, mob(2, 520, 400)], primary, require_target=True)
        )

    def test_ground_cast_prefers_cluster_over_nearest_single(self):
        mobs = [mob(1, 540, 400), mob(2, 650, 400), mob(3, 670, 410), mob(4, 660, 430)]
        p = plan_cast(area(radius=30), state(), mobs, mobs[0])
        self.assertEqual(p["count"], 3)

    def test_circle_intersections_find_cluster_not_covered_by_midpoints(self):
        mobs = [mob(1, 550, 400), mob(2, 595, 425.9), mob(3, 595, 374.1)]
        p = plan_cast(area(radius=30), state(), mobs)
        self.assertEqual(p["count"], 3)

    def test_no_ground_click_on_hud(self):
        self.assertIsNone(plan_cast(area(radius=16, reach=500), state(), [mob(1, 900, 400)]))

    def test_ground_near_hud_edge_can_cover_target_without_clicking_hud(self):
        m = mob(1, 700, 400)
        p = plan_cast(area(), state(), [m], m, require_target=True)
        self.assertIsNotNone(p)
        self.assertLessEqual(p["point"][0], 684)
        self.assertLessEqual(math.dist(p["point"], m["position"]), 48)

    def test_ground_reach_can_cover_target_beyond_click_range(self):
        m = mob(1, 720, 400)
        p = plan_cast(area(radius=64, reach=160), state(), [m], m, require_target=True)
        self.assertIsNotNone(p)
        self.assertLessEqual(math.dist(p["point"], state()["position"]), 160)

    def test_ground_aims_inside_target_group_instead_of_nearest_radius_edge(self):
        m = mob(1, 570, 400)
        p = plan_cast(area(radius=96), state(), [m], m, require_target=True)
        self.assertEqual(p["point"], m["position"])

    def test_ground_spell_can_hit_without_clicking_monster_sprite(self):
        from trickster_helper.navigation.geometry import clear_of_monsters

        m = mob(1, 570, 400, bounds=(-20, -55, 21, 10))
        p = plan_cast(area(radius=96), state(), [m], m, require_target=True, empty_ground=True)
        self.assertTrue(clear_of_monsters(p["point"], [m]))
        self.assertIn(m, p["victims"])

    def test_nearby_walkable_ground_is_used_for_blocked_monster_feet(self):
        cells = bytearray(64 * 64)
        cells[25 * 64 + 37] = 1
        terrain = Terrain(64, 64, bytes(cells), (512, 400))
        m = mob(1, 600, 400)
        p = plan_cast(area(), state(), [m], m, terrain, require_target=True)
        self.assertIsNotNone(p)
        self.assertIn((int(p["point"][0]) // 16, int(p["point"][1]) // 16), terrain.reachable)

    def test_no_ground_cast_across_solid_wall(self):
        cells = bytearray(128 * 128)
        for y in range(128):
            cells[y * 128 + 40] = 1
        terrain = Terrain(128, 128, bytes(cells), (512, 400))
        self.assertIsNone(plan_cast(area(radius=16, reach=500), state(), [mob(1, 900, 400)], terrain=terrain))


class AreaExecutionTests(unittest.TestCase):
    def make(self):
        self.fixture = fixtures.HuntTests()
        x = self.fixture.make()
        x.health = dict(hp=1000, mp=200, max_hp=1000, max_mp=200)
        x.target = mob(1, 560, 400)
        x.mobs = [x.target.copy(), mob(2, 540, 420)]
        x.last_hp = 100
        x.damage_at = 10
        x.target_since = 10
        x.skills = [policy(meta(), DEFAULTS)]
        return x, state()

    def setup_pack(self, mode, reach, radius):
        x, s = self.make()
        x.skills[0].update(id=7701, cast=mode, range=reach, radius=radius)
        x.target = mob(1, 424, 400)
        x.mobs = [x.target.copy(), mob(2, 632, 390), mob(3, 644, 410), mob(4, 650, 390)]
        return x, s

    def test_self_area_moves_to_pack_and_casts_after_arrival(self):
        x, s = self.setup_pack("instant", 96, 96)
        with (
            patch.object(h, "vitals", return_value=x.health),
            patch.object(h, "monsters", return_value=x.mobs),
        ):
            x.tick(s, 10)
            self.assertEqual(self.fixture.keys, [])
            self.assertEqual(len(self.fixture.clicks), 1)
            s["position"] = self.fixture.clicks[0]
            self.assertTrue(h.clear_of_monsters(s["position"], x.mobs))
            x.tick(s, 10.3)
        self.assertEqual(self.fixture.keys, [0x72])
        self.assertEqual(len(x.area_watch), 3)

    def test_ground_area_moves_only_as_far_as_needed_to_reach_pack(self):
        x, s = self.setup_pack("ground", 70, 42)
        with (
            patch.object(h, "vitals", return_value=x.health),
            patch.object(h, "monsters", return_value=x.mobs),
        ):
            x.tick(s, 10)
            self.assertFalse(self.fixture.keys)
            self.assertEqual(len(self.fixture.clicks), 1)
            s["position"] = self.fixture.clicks[0]
            self.assertLess(s["position"][0], 632)
            x.tick(s, 10.3)
            x.e.game.state = lambda: s
            x.handle_cast(s, 10.5)
        self.assertEqual(self.fixture.keys, [0x72])
        self.assertEqual(len(x.area_watch), 3)

    def test_ground_area_can_switch_to_in_range_pack_without_walking(self):
        x, s = self.setup_pack("ground", 180, 42)
        with (
            patch.object(h, "vitals", return_value=x.health),
            patch.object(h, "monsters", return_value=x.mobs),
        ):
            x.tick(s, 10)
            x.tick(s, 10.1)
        self.assertEqual(self.fixture.keys, [0x72])
        self.assertFalse(self.fixture.clicks)
        self.assertNotEqual(x.target["id"], 1)

    def test_pack_across_wall_or_outside_defense_does_not_pull_character(self):
        for defense in (False, True):
            with self.subTest(defense=defense):
                x, s = self.setup_pack("instant", 96, 96)
                if defense:
                    x.defense_radius = 100
                    x.defense_anchor = s["position"]
                else:
                    cells = bytearray(64 * 64)
                    for y in range(64):
                        cells[y * 64 + 36] = 1
                    x.e.terrain = Terrain(64, 64, cells, s["position"])
                with (
                    patch.object(h, "vitals", return_value=x.health),
                    patch.object(x, "read_active_buffs", return_value=set()),
                ):
                    x.tick(s, 10)
                self.assertEqual(self.fixture.keys, [0x72])
                self.assertFalse(self.fixture.clicks)

    def test_damaged_primary_is_not_abandoned_for_disjoint_pack(self):
        x, s = self.setup_pack("instant", 96, 96)
        x.damage_observed = True
        x.attack_started = 9.8
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(s, 10)
        self.assertEqual(x.target["id"], 1)
        self.assertEqual(self.fixture.keys, [0x72])
        self.assertFalse(self.fixture.clicks)

    def test_pack_dispersing_during_walk_is_rechecked_before_cast(self):
        x, s = self.setup_pack("instant", 96, 96)
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(s, 10)
            s["position"] = self.fixture.clicks[0]
            x.skills[0]["min_targets"] = 3
            x.mobs = [x.target.copy()]
            with patch.object(h, "monsters", return_value=x.mobs):
                x.tick(s, 10.3)
        self.assertFalse(self.fixture.keys)

    def test_key_only_skill_never_sends_monster_click(self):
        x, s = self.make()
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(s, 10)
        self.assertEqual(self.fixture.keys, [0x72])
        self.assertFalse(self.fixture.clicks)
        self.assertTrue(x.scheduler.attempt["clicked"])
        x.handle_cast(s, 10.3)
        self.assertFalse(self.fixture.clicks)

    def test_ground_cast_refreshes_positions_before_click(self):
        x, s = self.make()
        skill = policy(meta(2109, 3), DEFAULTS)
        x.skills = [skill]
        x.e.game.state = lambda: s
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(s, 10)
        self.assertFalse(self.fixture.clicks)
        changed = [mob(1, 630, 400), mob(2, 640, 440)]
        with patch.object(h, "monsters", return_value=changed):
            x.handle_cast(s, 10.2)
        self.assertEqual(len(self.fixture.clicks), 1)
        self.assertTrue(x.scheduler.attempt["clicked"])
        self.assertEqual(len(x.area_watch), 2)

    def pending_ground(self):
        x, s = self.make()
        skill = policy(meta(2109, 3), DEFAULTS)
        x.e.game.state = lambda: s
        x.scheduler.begin(skill, x.health, h.identity(x.target), 10)
        return x, s

    def test_ground_cast_does_not_switch_to_other_target_after_original_death(self):
        x, s = self.pending_ground()
        cancelled = []
        x.e.mouse.cancel_skill = cancelled.append
        x.mobs[0]["hp"] = 0
        x.refresh_target(s, 10.2)
        with patch.object(x, "ground_skill_click") as ground_click:
            x.handle_cast(s, 10.2)
        ground_click.assert_not_called()
        self.assertEqual(cancelled, [s])
        self.assertIsNone(x.scheduler.attempt)
        self.assertFalse(self.fixture.stops)

    def test_temporary_invalid_ground_retries_without_pausing(self):
        x, s = self.pending_ground()
        plan = dict(point=(560, 400), victims=x.mobs, count=2)
        with patch.object(x, "ground_skill_click", side_effect=[(None, None), (plan, s)]):
            x.handle_cast(s, 10.2)
            self.assertIsNotNone(x.scheduler.attempt)
            self.assertFalse(self.fixture.stops)
            x.handle_cast(s, 10.3)
        self.assertTrue(x.scheduler.attempt["clicked"])
        self.assertFalse(self.fixture.stops)

    def test_invalid_ground_cancels_only_skill_and_keeps_hunting(self):
        x, s = self.pending_ground()
        cancelled = []
        x.e.mouse.cancel_skill = cancelled.append
        with patch.object(x, "ground_skill_click", return_value=(None, None)):
            x.handle_cast(s, 10.2)
            x.handle_cast(s, 10.7)
        self.assertEqual(cancelled, [s])
        self.assertIsNone(x.scheduler.attempt)
        self.assertFalse(self.fixture.stops)
        self.assertNotIn(0x1B, self.fixture.keys)
        self.assertEqual(x.scheduler.stats["cancelled"], 1)

    def test_map_change_during_retry_does_not_send_cancel_into_new_map(self):
        x, s = self.pending_ground()
        cancelled = []
        x.e.mouse.cancel_skill = cancelled.append
        x.e.game.state = lambda: dict(s, map_index=2)
        with patch.object(x, "ground_skill_click", return_value=(None, None)):
            x.handle_cast(s, 10.2)
            x.handle_cast(s, 10.7)
        self.assertFalse(cancelled)
        self.assertTrue(self.fixture.stops)

    def test_cast_confirmation_timeout_starts_at_actual_click(self):
        x, s = self.pending_ground()
        x.scheduler.attempt.update(clicked=True, click_time=11.1)
        self.assertFalse(x.scheduler.finish(x.health, 11.3))
        self.assertTrue(x.scheduler.finish(x.health, 12.4))

    def test_three_simultaneous_deaths_count_once_each_and_watch_all_drops(self):
        x, s = self.make()
        victims = [mob(i, 550 + i * 8, 400) for i in range(1, 4)]
        x.target = victims[0].copy()
        x.remember_area(x.skills[0], dict(point=s["position"], victims=victims, count=3), s, 10, set())
        x.mobs = [dict(m, hp=0) for m in victims]
        x.refresh_target(s, 10.4)
        x.refresh_target(s, 10.5)
        self.assertEqual(x.kills, 3)
        self.assertEqual(len(x.tracker.scopes), 3)
        self.assertIsNone(x.target)
        self.assertTrue(x.finish_trial)

    def test_secondary_death_does_not_discard_living_primary(self):
        x, s = self.make()
        x.remember_area(x.skills[0], dict(point=s["position"], victims=x.mobs, count=2), s, 10, set())
        x.mobs[1]["hp"] = 0
        x.refresh_target(s, 10.4)
        self.assertEqual(x.kills, 1)
        self.assertEqual(x.target["id"], 1)
        self.assertIsNotNone(x.collector)

    def test_disappearing_actor_is_not_counted_as_dead(self):
        x, s = self.make()
        x.remember_area(x.skills[0], dict(point=s["position"], victims=x.mobs, count=2), s, 10, set())
        x.mobs = []
        with patch.object(h, "dead_target_snapshot", return_value=None):
            x.observe_area(s, 10.4)
        self.assertEqual(x.kills, 0)

    def test_expired_area_watch_is_removed(self):
        x, s = self.make()
        x.remember_area(x.skills[0], dict(point=s["position"], victims=x.mobs, count=2), s, 10, set())
        x.observe_area(s, 19)
        self.assertFalse(x.area_watch)
        self.assertEqual(x.kills, 0)

    def test_reused_actor_can_be_counted_after_fresh_alive_scan(self):
        x, s = self.make()
        old = x.target.copy()
        x.confirm_kill(old, set(), 10)
        x.target = None
        x.next_scan = 0
        with patch.object(h, "monsters", return_value=[old]):
            x.refresh_target(s, 11)
        x.confirm_kill(old, set(), 12)
        self.assertEqual(x.kills, 2)

    def test_collateral_loot_does_not_interrupt_living_primary(self):
        x, s = self.make()
        x.confirm_kill(x.mobs[1], set(), 10)
        with (
            patch.object(x, "collect", side_effect=AssertionError("loot interrupted combat")),
            patch.object(h, "vitals", return_value=x.health),
        ):
            x.tick(s, 10.4)
        self.assertEqual(x.target["id"], 1)

    def test_pre_cast_drop_baseline_does_not_swallow_one_shot_drop(self):
        x, s = self.make()
        items = [dict(actor=99, id=99, position=(550, 400))]
        x.e.game.ground_items = lambda st, radius=None: list(items)

        def press(key):
            self.fixture.keys.append(key)
            items.append(dict(actor=100, id=100, position=(550, 400)))

        x.e.mouse.tap_key = press
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(s, 10)
        for watch in x.area_watch.values():
            self.assertEqual(watch["before"], {(99, 99)})


class SkillCancelInputTests(unittest.TestCase):
    def make(self):
        m = macro.Mouse(0)
        self.moves = []
        m.move_to = lambda p, s: self.moves.append(p)
        m.foreground = lambda: True
        self.flags = []

        def send(n, ptr, size):
            self.flags.append(macro.c.cast(ptr, macro.c.POINTER(macro.INPUT)).contents.mi.dwFlags)
            return 1

        return m, send

    def test_cancel_sends_right_button_pair_over_safe_world(self):
        m, send = self.make()
        with patch.object(macro.u, "SendInput", side_effect=send), patch.object(macro.time, "sleep"):
            m.cancel_skill(state())
        self.assertEqual(self.flags, [8, 16])
        self.assertTrue(macro.safe_point(*self.moves[0], 1024, 768))

    def test_cancel_does_not_send_input_after_focus_loss(self):
        m, send = self.make()
        m.foreground = lambda: False
        with patch.object(macro.u, "SendInput", side_effect=send), self.assertRaises(PermissionError):
            m.cancel_skill(state())
        self.assertFalse(self.flags)

    def test_failed_right_button_release_is_queued_and_retried(self):
        m, send = self.make()
        calls = []

        def fail_up(n, ptr, size):
            flag = macro.c.cast(ptr, macro.c.POINTER(macro.INPUT)).contents.mi.dwFlags
            calls.append(flag)
            return 0 if len(calls) == 2 else 1

        with patch.object(macro.u, "SendInput", side_effect=fail_up), patch.object(macro.time, "sleep"):
            with self.assertRaises(OSError):
                m.cancel_skill(state())
            self.assertTrue(m.right_release_pending)
            m.flush_releases()
        self.assertEqual(calls, [8, 16, 16])
        self.assertFalse(m.right_release_pending)


if __name__ == "__main__":
    unittest.main()
