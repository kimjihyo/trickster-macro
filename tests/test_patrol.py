"""Patrol: where the hunt looks next when no monster is known nearby."""

import unittest

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
from trickster_helper.navigation.patrol import FRESH, Patrol, center
from trickster_helper.navigation.terrain import Terrain

ROW = [(x, 8) for x in range(4, 120, 12)]  # one row of points 192 px apart


def open_map(width=128, height=40, walls=()):
    cells = bytearray(width * height)
    for x, y in walls:
        cells[y * width + x] = 1
    return Terrain(width, height, bytes(cells), (72, 136))


class PatrolTests(unittest.TestCase):
    def test_the_nearest_unsearched_point_is_next(self):
        patrol = Patrol(open_map(), ROW)
        goal = patrol.next(center((40, 8)), 0)
        # Points within 256 px of the start count as searched already.
        self.assertGreater(abs(goal[0] - 40) * 16, 256)
        self.assertLessEqual(abs(goal[0] - 40) * 16, 256 + 192)

    def test_after_a_fight_elsewhere_it_does_not_turn_back(self):
        patrol = Patrol(open_map(), ROW)
        patrol.next(center((4, 8)), 0)
        # A fight drags the character right along the row, past the goal.
        for x in range(4, 90, 2):
            patrol.mark(center((x, 8)), 1 + x / 10)
        goal = patrol.next(center((88, 8)), 12)
        self.assertGreater(goal[0], 88)

    def test_the_goal_is_kept_until_it_is_searched(self):
        patrol = Patrol(open_map(), ROW)
        goal = patrol.next(center((40, 8)), 0)
        # A small step back does not change the plan.
        self.assertEqual(patrol.next(center((38, 8)), 1), goal)

    def test_walking_distance_wins_over_a_point_behind_a_wall(self):
        wall = [(30, y) for y in range(0, 39)]  # gap at the bottom row only
        points = [(8, 8), (46, 8)]
        patrol = Patrol(open_map(walls=wall), points)
        # (46,8) is closer in a straight line (288 px vs 320 px) but behind the wall.
        self.assertEqual(patrol.next(center((28, 8)), 0), (8, 8))

    def test_a_failed_goal_is_skipped(self):
        patrol = Patrol(open_map(), ROW)
        first = patrol.next(center((40, 8)), 0)
        patrol.failed(0)
        self.assertIsNone(patrol.next(center((40, 8)), 0.1))  # short pause after a failure
        self.assertNotEqual(patrol.next(center((40, 8)), 1), first)

    def test_when_everything_was_searched_the_oldest_points_come_first(self):
        patrol = Patrol(open_map(), ROW)
        for i, point in enumerate(ROW):
            patrol.seen[point] = 100 + i
        goal = patrol.next(center((100, 8)), 100 + FRESH - 1)
        self.assertIn(goal, ROW[: len(ROW) // 4])


class TerrainDistanceTests(unittest.TestCase):
    def test_distances_follow_walls(self):
        terrain = open_map(walls=[(30, y) for y in range(0, 39)])
        steps = terrain.distances((28, 8))
        self.assertEqual(steps[(28, 8)], 0)
        self.assertGreater(steps[(32, 8)], 20)  # around the wall through the gap
        self.assertNotIn((32, 8), terrain.distances((28, 8), limit=10))

    def test_snap_finds_a_reachable_tile_near_a_solid_one(self):
        terrain = open_map(walls=[(10, 10)])
        tile = terrain.snap((10 * 16 + 8, 10 * 16 + 8))
        self.assertIsNotNone(tile)
        self.assertNotEqual(tile, (10, 10))


if __name__ == "__main__":
    unittest.main()
