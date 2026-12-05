"""Never click NPCs, pets, players or portals; approach monsters with line of sight."""

import unittest
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import test_drill_flow
import test_hunt
import trickster_helper.hunt.hunter as h
from test_memory_parsers import FakeMemory, actor_table, make_game, raw_actor
from trickster_helper.hunt.planner import HuntPlanner
from trickster_helper.navigation.geometry import (
    clear_of_actors,
    line_clear,
    portal_click_blocked,
    sight_clear,
)
from trickster_helper.navigation.terrain import Terrain

# An NPC drawn high above its feet (seen in town: bounds -22,-160 .. 23,-107).
BALCONY_NPC = dict(kind=2, position=(2682, 2087), bounds=(-22, -160, 23, -107))
PORTAL = (1194, 3681, 1322, 3795, 270)


def grid(width, height, walls=()):
    cells = bytearray(width * height)
    for x, y in walls:
        cells[y * width + x] = 1
    return bytes(cells)


class ClickGeometryTests(unittest.TestCase):
    def test_npc_box_comes_from_the_actor_not_its_feet(self):
        self.assertFalse(clear_of_actors((2682, 1960), [BALCONY_NPC]))  # on the drawn body
        self.assertTrue(clear_of_actors((2682, 2087), [BALCONY_NPC]))  # empty ground at its feet
        self.assertFalse(clear_of_actors((2682 + 23 + 5, 1960), [BALCONY_NPC]))  # inside the 6 px pad
        self.assertTrue(clear_of_actors((2682 + 23 + 8, 1960), [BALCONY_NPC]))

    def test_portal_clicks_and_walks_through_portals_are_blocked(self):
        start = (1100, 3700)
        self.assertTrue(portal_click_blocked(start, (1250, 3700), [PORTAL]))  # onto the trigger
        self.assertTrue(portal_click_blocked(start, (1185, 3700), [PORTAL]))  # inside the 16 px margin
        self.assertTrue(portal_click_blocked(start, (1400, 3700), [PORTAL]))  # straight through it
        self.assertFalse(portal_click_blocked(start, (1100, 3600), [PORTAL]))
        # Standing in the margin, a click away from the portal is still allowed.
        self.assertFalse(portal_click_blocked((1186, 3700), (1100, 3700), [PORTAL]))

    def test_sight_allows_an_unwalkable_target_tile_but_not_a_wall_between(self):
        terrain = Terrain(16, 16, grid(16, 16, [(8, 5), (6, 9)]), (8, 8))
        self.assertTrue(sight_clear(terrain, (5, 5), (8, 5)))  # monster stands on a prop
        self.assertFalse(line_clear(terrain, (5, 5), (8, 5)))
        self.assertFalse(sight_clear(terrain, (5, 9), (8, 9)))  # prop in between


class OverlayPlacementTests(unittest.TestCase):
    def test_panel_ends_above_the_click_zone_at_any_scale(self):
        from trickster_helper.navigation.geometry import safe_point
        from trickster_helper.ui.overlay import OVERLAY_SIZE, overlay_origin

        for left, top, width, height in [(0, 0, 1024, 768), (100, 200, 1536, 1152), (500, 100, 2048, 1536)]:
            x, y = overlay_origin(left, left + width, top, top + height, 768)
            panel_bottom = y + OVERLAY_SIZE[1]
            first_click_row = top + 155 * height / 768
            self.assertLessEqual(panel_bottom, first_click_row)
            self.assertGreaterEqual(y, top)
            self.assertFalse(safe_point(512, (panel_bottom - 1 - top) * 768 / height, 1024, 768))
            self.assertEqual(x, round(left + (width - OVERLAY_SIZE[0]) / 2))


class ApproachTileTests(unittest.TestCase):
    def walled(self):
        # Thin wall at x=34 (gap at the bottom). The monster stands on a prop column
        # (35, 31..33), so its nearest walkable tiles are (33,32) behind the wall
        # and (36,32) beside it, both 24 px away.
        walls = [(34, y) for y in range(0, 63)] + [(35, 31), (35, 32), (35, 33)]
        return Terrain(64, 64, grid(64, 64, walls), (512, 520))

    def test_stand_tile_is_on_the_monster_side_of_a_thin_wall(self):
        planner = HuntPlanner(self.walled())
        monster = (560, 520)  # equally close to (33,32) behind the wall and (36,32) beside it
        self.assertEqual(planner.snap(monster), (33, 32))  # the old choice: wrong side
        self.assertEqual(planner.stand(monster), (36, 32))

    def test_enclosed_monster_has_no_stand_tile(self):
        walls = [(x, y) for x in range(30, 41) for y in range(28, 37) if x in (30, 40) or y in (28, 36)]
        walls.append((35, 32))
        terrain = Terrain(64, 64, grid(64, 64, walls), (100, 100))
        self.assertIsNone(HuntPlanner(terrain).stand((568, 520)))

    def test_target_choice_uses_reachable_line_of_sight_cost(self):
        terrain = self.walled()
        planner = HuntPlanner(terrain)
        behind = dict(actor=1, id=1, hp=10, max_hp=10, phase=0, position=(560, 520))
        target = planner.choose((512, 520), [behind], {}, 10)
        self.assertEqual(target["id"], 1)
        self.assertEqual(planner.path[-1], (36, 32))  # walks around through the gap
        self.assertGreater(planner.cost, 900)


class BasicAttackSightTests(unittest.TestCase):
    def test_basic_attack_never_clicks_a_monster_across_a_wall(self):
        case = test_hunt.HuntTests()
        x, state, attack = case.combat()
        x.scheduler.next_use[attack["id"]] = 15  # skill cooling down -> basic attack
        walls = [(34, y) for y in range(0, 63)]
        x.e.terrain = Terrain(64, 64, grid(64, 64, walls), (512, 512))
        x.planner = HuntPlanner(x.e.terrain)
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        self.assertNotIn((560, 480), case.clicks)  # the target body click
        start = (512 // 16, 512 // 16)
        for point in case.clicks:  # any movement is a straight, walkable segment
            self.assertTrue(line_clear(x.e.terrain, start, (point[0] // 16, point[1] // 16)))

    def test_monster_on_an_unwalkable_tile_is_attacked_not_abandoned(self):
        # 715 of 742 target releases in the play logs were "안전한 접근 경로 없음":
        # monsters on props/edges failed the walkable line check forever.
        case = test_hunt.HuntTests()
        x, state, attack = case.combat()
        x.scheduler.next_use[attack["id"]] = 15
        x.e.terrain = Terrain(64, 64, grid(64, 64, [(35, 32)]), (512, 512))  # monster tile is a prop
        x.planner = HuntPlanner(x.e.terrain)
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        self.assertEqual(case.clicks, [(560, 480)])
        self.assertIsNotNone(x.target)

    def test_target_skill_reaches_a_monster_on_a_prop(self):
        from trickster_helper.hunt.area import plan_cast

        terrain = Terrain(64, 64, grid(64, 64, [(35, 32)]), (512, 512))
        skill = dict(cast="target", range=80)
        mob = dict(actor=1, id=2, hp=5, max_hp=5, phase=0, position=(560, 512))
        state = dict(position=(512, 512), camera=(0, 128), render=(1024, 768))
        self.assertEqual(plan_cast(skill, state, [mob], mob, terrain)["count"], 1)

    def test_basic_attack_with_clear_sight_still_clicks_the_target(self):
        case = test_hunt.HuntTests()
        x, state, attack = case.combat()
        x.scheduler.next_use[attack["id"]] = 15
        with patch.object(h, "vitals", return_value=x.health):
            x.tick(state, 10)
        self.assertEqual(case.clicks, [(560, 480)])


class ActorTableTests(unittest.TestCase):
    ROOT = 0x200000
    SELF = 0x300000

    def test_npcs_pets_and_players_are_blockers_monsters_items_effects_are_not(self):
        m = FakeMemory()
        actors = {
            0x310000: dict(kind=1, x=100, y=100, bounds=(-20, -69, 21, 6)),  # player
            0x320000: dict(kind=2, x=200, y=200, bounds=(-22, -160, 23, -107)),  # Npc1
            0x330000: dict(kind=4, x=300, y=300, bounds=(-12, -20, 14, 15)),  # pet
            0x340000: dict(kind=14, x=400, y=400, bounds=(-20, -62, 15, 10)),  # SkillShopNpc
            0x350000: dict(kind=3, x=500, y=500),  # monster
            0x360000: dict(kind=9, x=600, y=600),  # item
            0x370000: dict(kind=11, x=700, y=700),  # effect
            0x380000: dict(kind=2, x=-1000, y=-1000),  # NPC not placed on this map
        }
        for address, fields in actors.items():
            m.put(address, raw_actor(0x90, owner=self.ROOT, **fields))
        m.put(self.SELF, raw_actor(0x90, kind=1, owner=self.ROOT, x=1, y=1))
        actor_table(m, self.ROOT, [(i % 4, a) for i, a in enumerate([*actors, self.SELF])])
        game = make_game(m)
        state = dict(root=self.ROOT, actor=self.SELF)
        blockers = sorted(game.other_actors(state), key=lambda a: a["kind"])
        self.assertEqual(
            [(a["kind"], a["position"], a["bounds"]) for a in blockers],
            [
                (1, (100, 100), (-20, -69, 21, 6)),
                (2, (200, 200), (-22, -160, 23, -107)),
                (4, (300, 300), (-12, -20, 14, 15)),
                (14, (400, 400), (-20, -62, 15, 10)),
            ],
        )
        # Route planners avoid players and NPCs; pets are only avoided by exact box.
        self.assertEqual(sorted(game.other_characters(state)), [(100, 100), (200, 200), (400, 400)])


class RefusedLootClickTests(unittest.TestCase):
    """Live stall (2026-12-06 01:01:44): the last drop's approach point was on
    the player's pet, every click was refused, and the hunt sat still for 25 s."""

    def make(self):
        x, state, items, keys, clicks = test_hunt.PostKillLootTests.make(self)
        state.update(root=1, map_index=1)
        pet = dict(kind=4, position=(540, 500), bounds=(-12, -20, 14, 15))
        x.e.blockers = []
        x.e.mouse.last_refusal = None

        def tracked(resolve, predict=True):
            point, latest = resolve()
            if point is None:
                return False
            if not clear_of_actors(point, [pet]):  # what Engine.click_blocked does
                x.e.mouse.last_refusal = dict(
                    reason="NPC·펫·캐릭터 위", point=tuple(point), time=__import__("time").time()
                )
                return False
            clicks.append(point)
            return True

        x.e.mouse.click_tracked = tracked
        x.e.game.state = lambda: dict(state, root=1, map_index=1)
        items.append(dict(actor=1, id=1, position=(560, 500), bounds=(-12, -15, 12, 6)))
        return x, state, items, keys, clicks, pet

    def run_collect(self, x, state, until):
        t = 10.0
        with patch.object(h, "monsters", return_value=[]):
            while t < until and x.collector is not None:
                x.collect(state, t)
                t += 0.25
        return t

    def test_pet_box_is_avoided_when_planning(self):
        x, state, items, keys, clicks, pet = self.make()
        x.e.blockers = [pet]
        self.run_collect(x, state, 13)
        self.assertTrue(clicks)
        self.assertTrue(all(clear_of_actors(p, [pet]) for p in clicks))

    def test_refused_clicks_end_in_a_skip_not_a_stall(self):
        x, state, items, keys, clicks, pet = self.make()  # guard knows the pet, planner does not
        finished = self.run_collect(x, state, 40)
        self.assertLess(finished, 10 + 16)  # gave up well before the old 30 s approach limit
        self.assertIsNone(x.collector)
        self.assertIn((1, 1), x.tracker.ignored)


class EngineClickGuardTests(unittest.TestCase):
    def engine(self):
        case = test_drill_flow.DrillFlow()
        e = case.make()
        e.terrain = Terrain(256, 256, bytes(256 * 256), (1100, 3600))
        e.terrain.portals = (PORTAL,)
        return case, e

    def test_guard_refuses_npc_and_portal_clicks(self):
        case, e = self.engine()
        e.blockers = [BALCONY_NPC]
        state = dict(case.state, position=(1100, 3700))
        self.assertEqual(e.click_blocked((2682, 1960), state), "NPC·펫·캐릭터 위")
        self.assertEqual(e.click_blocked((1250, 3700), state), "포탈 영역")
        self.assertIsNone(e.click_blocked((1100, 3600), state))

    def test_blockers_refresh_splits_pets_from_route_avoidance(self):
        case, e = self.engine()
        pet = dict(kind=4, position=(10, 10), bounds=(-12, -20, 14, 15))
        e.game.other_actors = lambda state: [BALCONY_NPC, pet]
        e.refresh_blockers(case.state)
        self.assertEqual(e.blockers, [BALCONY_NPC, pet])
        self.assertEqual(e.players, [BALCONY_NPC["position"]])

    def test_blockers_are_refreshed_while_hunting(self):
        case, e = self.engine()
        e.mode = "hunt"
        seen = []
        e.game.other_actors = lambda state: [BALCONY_NPC]
        e.hunter.tick = lambda state, now: seen.append(list(e.blockers))
        case.tick(e, 10)
        self.assertEqual(seen, [[BALCONY_NPC]])

    def test_new_mouse_gets_the_guard(self):
        case, e = self.engine()
        with patch("trickster_helper.engine.Mouse") as mouse_class:
            e.attach_mouse(42)
        mouse_class.assert_called_once_with(42)
        self.assertEqual(e.mouse.click_guard, e.click_blocked)


if __name__ == "__main__":
    unittest.main()
