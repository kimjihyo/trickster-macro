import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trickster_helper.navigation.terrain import Terrain
from trickster_helper.hunt.planner import HuntPlanner, identity
from trickster_helper.hunt.settings import policy, validate_settings, DEFAULTS
from trickster_helper.hunt.scheduler import CastScheduler
from trickster_helper.game.skills import SkillBook


def mob(key, x, y, hp=100):
    return dict(actor=10000 + key, id=key, position=(x * 16 + 8, y * 16 + 8), hp=hp, max_hp=hp, phase=0)


def skill(key=1, role="attack", **extra):
    result = dict(
        id=key, role=role, enabled=True, slot=key, range=80, interval=5, target="instant", animation=1.2
    )
    result.update(extra)
    return result


HEALTH = dict(hp=1000, max_hp=1000, mp=1000, max_mp=1000)


class PlannerTests(unittest.TestCase):
    def terrain(self, closed=False):
        w, h = 20, 20
        cells = bytearray(w * h)
        for y in range(h if closed else 16):
            cells[y * w + 5] = 1
        return Terrain(w, h, bytes(cells), (40, 40))

    def test_prefers_actual_path_to_euclidean_nearness(self):
        p = HuntPlanner(self.terrain())
        near_behind_wall = mob(1, 8, 2)
        clear_path = mob(2, 2, 8)
        chosen = p.choose((40, 40), [near_behind_wall, clear_path], {}, 10)
        self.assertEqual(chosen["id"], 2)

    def test_no_path_through_solid_wall(self):
        p = HuntPlanner(self.terrain(True))
        self.assertIsNone(p.choose((40, 40), [mob(1, 10, 2)], {}, 10))

    def test_dead_and_blacklisted_targets_are_ignored(self):
        p = HuntPlanner(self.terrain())
        a = mob(1, 2, 3)
        b = mob(2, 2, 4)
        c = mob(3, 2, 6)
        a["hp"] = 0
        self.assertEqual(p.choose((40, 40), [a, b, c], {identity(b): 20}, 10)["id"], 3)

    def test_hp_limit_applies_before_planning(self):
        p = HuntPlanner(self.terrain())
        self.assertEqual(
            p.choose((40, 40), [mob(1, 2, 3, 20000), mob(2, 2, 6, 100)], {}, 10, max_hp=1000)["id"], 2
        )

    def test_route_has_unique_monsters_and_walkable_path(self):
        t = self.terrain()
        p = HuntPlanner(t)
        p.choose((40, 40), [mob(i, 2 + i, 17) for i in range(1, 6)], {}, 10)
        self.assertEqual(len({identity(m) for m in p.route}), len(p.route))
        self.assertTrue(all(n in t.reachable for n in p.path))

    def test_empty_snapshot_has_no_fabricated_target(self):
        self.assertIsNone(HuntPlanner(self.terrain()).choose((40, 40), [], {}, 10))

    def test_diagonal_cannot_cut_blocked_corners(self):
        cells = bytearray(25)
        cells[1] = 1
        cells[5] = 1
        t = Terrain(5, 5, bytes(cells), (8, 8))
        self.assertIsNone(HuntPlanner(t).choose((8, 8), [mob(1, 3, 3)], {}, 10))


class LocalPlannerTests(unittest.TestCase):
    def test_close_monster_wins_over_far_weak_monster(self):
        terrain = Terrain(64, 64, bytes(4096), (512, 512))
        planner = HuntPlanner(terrain)
        strong = mob(1, 35, 32, 100000)
        weak = mob(2, 52, 32, 10)
        self.assertEqual(planner.choose((520, 520), [strong, weak], {}, 10)["id"], 1)


class GhostTargetTests(unittest.TestCase):
    def test_untargetable_ghost_is_ignored_even_if_nearest_and_weakest(self):
        terrain = Terrain(64, 64, bytes(4096), (512, 512))
        planner = HuntPlanner(terrain)
        ghost = mob(1, 33, 32, 10)
        ghost.update(ghost=True, targetable=False)
        normal = mob(2, 36, 32, 1000)
        self.assertEqual(planner.choose((520, 520), [ghost, normal], {}, 10)["id"], 2)

    def test_currently_targetable_ghost_can_be_selected(self):
        terrain = Terrain(64, 64, bytes(4096), (512, 512))
        planner = HuntPlanner(terrain)
        ghost = mob(1, 33, 32, 10)
        ghost.update(ghost=True, targetable=True)
        self.assertEqual(planner.choose((520, 520), [ghost], {}, 10)["id"], 1)


class SkillTests(unittest.TestCase):
    def meta(self, kind="attack", **extra):
        result = dict(id=1004, name="test", kind=kind, slot=4, level=10, target_mode=2)
        result.update(extra)
        return result

    def test_passive_never_cast_even_if_profile_says_attack(self):
        settings = validate_settings(
            dict(DEFAULTS, skills={"1004": dict(enabled=True, role="attack", interval=1, range=80)})
        )
        s = policy(self.meta(kind="passive"), settings)
        self.assertFalse(s["enabled"])
        self.assertEqual(s["role"], "passive")

    def test_unknown_skill_requires_explicit_configuration(self):
        self.assertFalse(policy(self.meta(kind="unknown"), DEFAULTS)["enabled"])

    def test_unregistered_and_unlearned_skills_are_not_cast(self):
        self.assertFalse(policy(self.meta(slot=None), DEFAULTS)["enabled"])
        self.assertFalse(policy(self.meta(level=0), DEFAULTS)["enabled"])

    def test_slot_eight_is_usable_now(self):
        self.assertTrue(policy(self.meta(kind="buff", slot=8, target_mode=0), DEFAULTS)["enabled"])

    def test_self_buff_defaults_to_key_only(self):
        self.assertEqual(policy(self.meta(kind="buff", target_mode=0), DEFAULTS)["target"], "instant")

    def test_mp_reserve_and_observed_cost_are_enforced(self):
        s = CastScheduler()
        s.mp_cost[1] = 900
        self.assertIsNone(s.choose([skill()], HEALTH, 10, 30, DEFAULTS))

    def test_attack_requires_target_in_range(self):
        self.assertIsNone(CastScheduler().choose([skill()], HEALTH, 10, 200, DEFAULTS))

    def test_quickslot_order_overrides_skill_id_and_old_priority(self):
        s = CastScheduler()
        a, b = skill(2109, slot=3, priority=20), skill(2111, slot=2, priority=100)
        self.assertEqual(s.choose([a, b], HEALTH, 10, 30, DEFAULTS)["id"], 2111)
        s.begin(b, HEALTH, (1, 1), 10)
        s.attempt = None
        self.assertEqual(s.choose([a, b], HEALTH, 11, 30, DEFAULTS)["id"], 2109)

    def test_accepted_cast_learns_mp_cost(self):
        s = CastScheduler()
        s.begin(skill(), HEALTH, (1, 1), 10)
        self.assertTrue(s.finish(dict(HEALTH, mp=800), 10.3))
        self.assertEqual(s.mp_cost[1], 200)
        self.assertEqual(s.stats["accepted"], 1)

    def test_failed_cast_backoff_does_not_spam(self):
        s = CastScheduler()
        s.begin(skill(), HEALTH, (1, 1), 10)
        self.assertFalse(s.finish(HEALTH, 10.5))
        self.assertTrue(s.finish(HEALTH, 12))
        self.assertIsNone(s.choose([skill()], HEALTH, 12.5, 30, DEFAULTS))
        self.assertEqual(s.choose([skill()], HEALTH, 13, 30, DEFAULTS)["id"], 1)

    def test_attack_and_buff_queues_are_separate(self):
        s = CastScheduler()
        a, b = skill(1), skill(2, "buff")
        self.assertEqual(s.choose([b, a], HEALTH, 10, 30, DEFAULTS, buffs=True)["id"], 2)

    def test_invalid_intervals_and_nan_are_rejected(self):
        for value in [-1, float("nan")]:
            with self.assertRaises(ValueError):
                validate_settings(dict(DEFAULTS, skills={"1": dict(interval=value)}))


class ActiveBuffTests(unittest.TestCase):
    def test_active_manual_buff_is_skipped_even_after_timer_elapsed(self):
        scheduler = CastScheduler()
        buff = skill(1002, "buff")
        scheduler.next_use[1002] = 1
        self.assertIsNone(
            scheduler.choose([buff], HEALTH, 1000, 30, DEFAULTS, buffs=True, active_buffs={1002})
        )
        self.assertEqual(
            scheduler.choose([buff], HEALTH, 1001, 30, DEFAULTS, buffs=True, active_buffs=set())["id"], 1002
        )

    def test_other_buff_still_available(self):
        scheduler = CastScheduler()
        chosen = scheduler.choose(
            [skill(1002, "buff"), skill(1003, "buff")],
            HEALTH,
            10,
            30,
            DEFAULTS,
            buffs=True,
            active_buffs={1002},
        )
        self.assertEqual(chosen["id"], 1003)

    def test_unknown_effect_snapshot_withholds_buffs_only(self):
        scheduler = CastScheduler()
        self.assertIsNone(
            scheduler.choose([skill(1002, "buff")], HEALTH, 10, 30, DEFAULTS, buffs=True, active_buffs=None)
        )
        self.assertEqual(scheduler.choose([skill()], HEALTH, 10, 30, DEFAULTS, active_buffs=None)["id"], 1)

    def reader(self):
        import struct
        from types import SimpleNamespace

        head = bytearray(0x2C)
        struct.pack_into("<I", head, 0, 2000)
        struct.pack_into("<I", head, 8, 1)
        struct.pack_into("<I", head, 0x14, 8)
        struct.pack_into("<i", head, 0x24, 2)
        node = bytearray(40)
        struct.pack_into("<I", node, 0x14, 3000)
        struct.pack_into("<i", node, 0x20, -1)
        effect = bytearray(0x18A)
        struct.pack_into("<I", effect, 0, 0xE00000)
        struct.pack_into("<H", effect, 0x188, 1009)
        memory = {1000 + 0x404: head, 2000 + 2 * 40: node, 3000: effect}
        return SimpleNamespace(base=0xA30000, read=lambda a, n: bytes(memory[a][:n])), memory

    def test_follows_active_chain_ignoring_retained_slots(self):
        from trickster_helper.game.skills import active_effect_skills

        game, _ = self.reader()
        self.assertEqual(active_effect_skills(game, {"actor": 1000}), {1009})

    def test_empty_chain_does_not_report_removed_buff(self):
        import struct
        from trickster_helper.game.skills import active_effect_skills

        game, memory = self.reader()
        head = memory[1000 + 0x404]
        struct.pack_into("<I", head, 8, 0)
        struct.pack_into("<i", head, 0x24, -1)
        self.assertEqual(active_effect_skills(game, {"actor": 1000}), set())

    def test_corrupt_cycle_is_unknown_not_empty(self):
        import struct
        from trickster_helper.game.skills import active_effect_skills

        game, memory = self.reader()
        struct.pack_into("<i", memory[2080], 0x20, 2)
        with self.assertRaises(ValueError):
            active_effect_skills(game, {"actor": 1000})


if __name__ == "__main__":
    unittest.main()
