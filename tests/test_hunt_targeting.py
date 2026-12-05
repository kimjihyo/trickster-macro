"""Hunting must not walk past monsters: approach retries, local retargeting, safe move clicks.

Play log (map 272, 01:10-01:19): 67 target selections, 48 releases with
"안전한 접근 경로 없음" although a walkable path existed in 45 of them; most
were released in the same tick they were selected and skipped for 20 s.
"""

import unittest
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import test_hunt
import trickster_helper.hunt.hunter as h
from trickster_helper.navigation.geometry import clear_of_monsters


def combat():
    case = test_hunt.HuntTests()
    x, state, attack = case.combat()
    x.move_at = 10  # set by adopt_target when the target is chosen
    x.move_position = state["position"]
    return case, x, state, attack


class ApproachGraceTests(unittest.TestCase):
    def test_momentary_approach_failure_keeps_the_target(self):
        case, x, state, attack = combat()
        x.target["position"] = (700, 512)  # out of skill range -> approach
        x.mobs = [x.target.copy()]
        with (
            patch.object(h.Hunter, "approach", return_value=False),
            patch.object(h, "vitals", return_value=x.health),
        ):
            x.tick(state, 10)
            self.assertIsNotNone(x.target)
            self.assertEqual(x.stage, "접근 지점 재탐색")
            x.next_input = 0
            x.tick(state, 11)
            self.assertIsNotNone(x.target)
            x.next_input = 0
            x.tick(state, 11.6)
        self.assertIsNone(x.target)
        self.assertEqual(x.blacklist[(1, 2)], 11.6 + h.APPROACH_SKIP_SECONDS)
        self.assertFalse(case.stops)

    def test_recovered_approach_resets_the_grace_timer(self):
        case, x, state, attack = combat()
        x.target["position"] = (700, 512)
        x.mobs = [x.target.copy()]
        results = iter([False, True, False])
        with (
            patch.object(h.Hunter, "approach", side_effect=lambda *a: next(results)),
            patch.object(h, "vitals", return_value=x.health),
        ):
            for t in (10, 11, 12):
                x.next_input = 0
                x.tick(state, t)
        self.assertIsNotNone(x.target)


class WaypointTests(unittest.TestCase):
    def test_move_click_keeps_clearance_from_monsters(self):
        mob = dict(hp=10, position=(600, 512), bounds=(-24, -64, 24, 8))
        self.assertTrue(clear_of_monsters((600 - 24 - 6, 512), [mob]))  # old 4 px margin
        self.assertFalse(clear_of_monsters((600 - 24 - 6, 512), [mob], h.MOVE_CLEARANCE))

    def test_blocked_path_tiles_fall_back_to_a_free_neighbour(self):
        case, x, state, attack = combat()
        target = (800, 512)
        # Monsters standing on every path tile in view (y=512 row), clear rows above and below.
        x.mobs = [dict(hp=10, position=(px, 524), bounds=(-6, -4, 6, 4)) for px in range(520, 780, 16)]
        with patch.object(h, "clear_of_players", return_value=True):
            self.assertTrue(x.approach(target, state, 10))
        point = case.clicks[-1]
        self.assertNotEqual(point[1] // 16, 512 // 16)
        self.assertLess(abs(point[0] - target[0]), abs(512 - target[0]))
        self.assertTrue(clear_of_monsters(point, x.mobs, h.MOVE_CLEARANCE))


class LocalRetargetTests(unittest.TestCase):
    def test_close_monster_replaces_a_far_planned_target(self):
        case, x, state, attack = combat()
        x.target["position"] = (1200, 512)
        x.path_cost = 700
        near = dict(x.target, actor=3, id=4, position=(650, 512))  # 138 px: ignored before (limit 96)
        x.mobs = [x.target.copy(), near]
        x.prefer_local_target(state, 10)
        self.assertEqual(x.target["id"], 4)

    def test_similar_distances_do_not_cause_churn(self):
        case, x, state, attack = combat()
        x.target["position"] = (760, 512)
        x.path_cost = 250
        x.mobs = [x.target.copy(), dict(x.target, actor=3, id=4, position=(660, 512))]
        x.prefer_local_target(state, 10)
        self.assertEqual(x.target["id"], 2)


class AutoAttackTraceTests(unittest.TestCase):
    def test_unrequested_action_is_traced_with_the_last_click(self):
        case, x, state, attack = combat()
        x.record("move", 9.0, point=(590, 500))
        state = dict(state, actor_phase=9, animation_code=12)
        x.watch_auto_attack(state, 10)
        x.watch_auto_attack(state, 11)  # throttled
        seen = [e for e in x.trace if e["event"] == "auto_attack_seen"]
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0]["last_click"], seen[0]["last_click_age"]), ((590, 500), 1.0))

    def test_own_casts_are_not_reported(self):
        case, x, state, attack = combat()
        x.record("cast_key", 9.5, skill=1)
        x.watch_auto_attack(dict(state, actor_phase=9), 10)
        self.assertFalse([e for e in x.trace if e["event"] == "auto_attack_seen"])


if __name__ == "__main__":
    unittest.main()
