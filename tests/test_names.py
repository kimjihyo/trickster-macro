"""Monster and item names from trickster-db: exact-name lookup and suggestions."""

import unittest

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
from trickster_helper.names import NameList, Spawns, monster_spawns, name_list

ITEMS = NameList(
    [
        "500 겔더 쿠폰",
        "50 겔더 쿠폰",
        "1000 겔더 쿠폰",
        "카오스 드릴",
        "드릴 가이드북",
        "슈퍼 카오스 드릴",
        "귀환날개(고스트블루)",
        "귀환날개(데저트)",
        "귀환날개(까발라)",
        "귀환날개(웁스부두)",
        "귀환날개(인어궁전)",
        "귀환날개(코라비치)",
        "Mini Drill",
    ]
)


class NameListTests(unittest.TestCase):
    def test_suggest_ranks_like_the_app(self):
        # Same order as client/src/suggest.js: exact, prefix, contains; shorter first.
        self.assertEqual(ITEMS.suggest("카오스 드릴"), ["카오스 드릴", "슈퍼 카오스 드릴"])
        self.assertEqual(ITEMS.suggest("드릴"), ["드릴 가이드북", "카오스 드릴", "슈퍼 카오스 드릴"])
        self.assertEqual(ITEMS.suggest("겔더 쿠폰"), ["50 겔더 쿠폰", "500 겔더 쿠폰", "1000 겔더 쿠폰"])
        self.assertEqual(len(ITEMS.suggest("귀환")), 5)
        self.assertEqual(ITEMS.suggest("mini d"), ["Mini Drill"])
        self.assertEqual(ITEMS.suggest("  "), [])

    def test_resolve_returns_the_game_name_ignoring_spaces_and_case(self):
        self.assertEqual(ITEMS.resolve("500 겔더 쿠폰"), "500 겔더 쿠폰")
        self.assertEqual(ITEMS.resolve(" 500겔더쿠폰 "), "500 겔더 쿠폰")
        self.assertEqual(ITEMS.resolve("MINI DRILL"), "Mini Drill")
        self.assertIsNone(ITEMS.resolve("500 겔더"))

    def test_bundled_lists_load(self):
        self.assertEqual(name_list("monsters").resolve("코라퓨퓨"), "코라퓨퓨")
        self.assertEqual(name_list("items").resolve("500겔더쿠폰"), "500 겔더 쿠폰")
        with self.assertRaises(ValueError):
            name_list("pets")


SPAWNS = Spawns(
    [
        dict(
            name="코라퓨퓨",
            levels=[3],
            maps=[dict(map=27, map_name="고스트블루 필드1 - 북부", kinds=["region"])],
        ),
        dict(name="코라퓨퓨 령", levels=[40], maps=[dict(map=300, map_name="령 미션", kinds=["mission"])]),
        dict(name="진혼에 잡힌 에트", levels=[], maps=[]),
    ]
)


class SpawnTests(unittest.TestCase):
    def test_an_exact_name_gives_only_that_monster(self):
        found = SPAWNS.find("코라 퓨퓨")
        self.assertTrue(found["exact"])
        self.assertEqual([m["name"] for m in found["monsters"]], ["코라퓨퓨"])
        self.assertEqual(found["monsters"][0]["maps"][0]["map_name"], "고스트블루 필드1 - 북부")

    def test_a_partial_name_gives_candidates_with_their_maps(self):
        found = SPAWNS.find("퓨퓨")
        self.assertFalse(found["exact"])
        self.assertEqual([m["name"] for m in found["monsters"]], ["코라퓨퓨", "코라퓨퓨 령"])
        self.assertEqual(SPAWNS.find("없는 몬스터")["monsters"], [])
        self.assertEqual(SPAWNS.find("진혼에 잡힌 에트")["monsters"][0]["maps"], [])

    def test_bundled_spawns_place_sea_scorpions_on_the_desert_coast(self):
        found = monster_spawns().find("바다전갈")
        self.assertTrue(found["exact"])
        scorpion = found["monsters"][0]
        self.assertIn(22, scorpion["levels"])
        self.assertIn(13, [m["map"] for m in scorpion["maps"]])
        self.assertEqual(
            next(m for m in scorpion["maps"] if m["map"] == 13)["map_name"],
            "데저트해안 필드3 - 아누비스 사상",
        )


if __name__ == "__main__":
    unittest.main()
