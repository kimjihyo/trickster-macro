"""tools/import_trickster_db.py: the bundled data files from trickster-db's trickster.sqlite."""

import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)

TOOL = Path(__file__).resolve().parents[1] / "tools" / "import_trickster_db.py"
spec = importlib.util.spec_from_file_location("import_trickster_db", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

SCHEMA = """
CREATE TABLE items (item_key TEXT, item_id INTEGER, source_table TEXT, namespace TEXT, name TEXT);
CREATE TABLE monsters (monster_id INTEGER, name TEXT, name_en TEXT, level INTEGER);
CREATE TABLE monster_locations (monster_id INTEGER, map_id INTEGER);
CREATE TABLE monster_location_evidence (monster_id INTEGER, map_id INTEGER, evidence_no INTEGER, kind TEXT);
CREATE TABLE maps (map_id INTEGER, name TEXT, asset TEXT);
CREATE TABLE map_nodes (node_key TEXT, map_id INTEGER, name TEXT);
CREATE TABLE map_edges (edge_id INTEGER, from_key TEXT, to_key TEXT, kind TEXT, evidence_json TEXT);
CREATE TABLE npcs (npc_id INTEGER, name TEXT, name_en TEXT);
CREATE TABLE npc_locations (npc_id INTEGER, map_id INTEGER, pos_id INTEGER, coordinates_json TEXT);
"""


def build(path):
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.executemany(
        "INSERT INTO items VALUES (?, ?, ?, ?, ?)",
        [
            ("ItemParamCM2:1", 1, "ItemParamCM2", "inventory", "캐시 상자"),
            ("MCItemParam:2", 2, "MCItemParam", "camp", "통나무펜션"),
            ("ItemParam2:3", 3, "ItemParam2", "inventory", "증정 핑크포션"),
            ("ItemParam2:4", 4, "ItemParam2", "inventory", " 증정 핑크포션 "),
            ("ItemParamEx:5", 5, "ItemParamEx", "inventory", "카오스 드릴"),
            ("ItemParamNetCafe:6", 6, "ItemParamNetCafe", "netCafe", "PC방 쿠폰"),
        ],
    )
    db.executemany(
        "INSERT INTO monsters VALUES (?, ?, ?, ?)",
        [(1, "숨은 몬스터", "", 1), (2, "바다전갈", "", 22), (3, "바다전갈", "", 24), (4, "코라퓨퓨", "", 3)],
    )
    db.executemany("INSERT INTO monster_locations VALUES (?, ?)", [(2, 13), (3, 13), (3, 14), (4, 27)])
    db.executemany(
        "INSERT INTO monster_location_evidence VALUES (?, ?, ?, ?)",
        [(2, 13, 1, "region"), (3, 13, 1, "mission"), (3, 14, 1, "region"), (4, 27, 1, "region")],
    )
    db.executemany(
        "INSERT INTO maps VALUES (?, ?, ?)",
        [
            (13, "데저트해안 필드3", ""),
            (14, "데저트해안 필드4", ""),
            (27, "고스트블루 필드1", ""),
            (43, "아쿠아리스", ""),
        ],
    )
    db.executemany(
        "INSERT INTO map_nodes VALUES (?, ?, ?)",
        [("13", 13, "데저트해안 필드3"), ("14", 14, "데저트해안 필드4"), ("asset:x.md3", None, "")],
    )
    edges = [
        (1, "13", "14", "region_portal", dict(kind="region_portal", bounds=[1, 2, 3, 4], layer=0)),
        (2, "14", "13", "door_portal", dict(kind="door_portal", position=[5, 6], layer=2)),
        (3, "13", "14", "npc_teleport", dict(kind="npc_teleport")),
        (4, "13", "asset:x.md3", "region_portal", dict(kind="region_portal", bounds=[0, 0, 1, 1], layer=0)),
        (5, "13", "13", "region_portal", dict(kind="region_portal", bounds=[0, 0, 1, 1], layer=0)),
    ]
    db.executemany(
        "INSERT INTO map_edges VALUES (?, ?, ?, ?, ?)", [(*e[:4], json.dumps(e[4])) for e in edges]
    )
    db.executemany(
        "INSERT INTO npcs VALUES (?, ?, ?)",
        [
            (1178, "파치", "Pachi"),
            (1032, "소피아", "Sophia"),
            (9, "어디에도 없는 NPC", ""),
            (1179, "파치", ""),
        ],
    )
    db.executemany(
        "INSERT INTO npc_locations VALUES (?, ?, ?, ?)",
        [
            (1178, 43, 2, json.dumps([dict(spotId=2, x=1062, y=2076, layer=0)])),
            (1179, 43, 3, json.dumps([dict(spotId=3, x=900, y=800, layer=0)])),
            (1032, 14, 1, "[]"),
        ],
    )
    db.commit()
    db.close()


class ImportTricksterDbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "trickster.sqlite"
        build(self.path)
        self.data = tool.read(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_item_names_are_inventory_items_with_cash_items_last(self):
        self.assertEqual(self.data["items.json"], ["증정 핑크포션", "카오스 드릴", "캐시 상자"])

    def test_monster_names_put_monsters_on_a_map_first(self):
        self.assertEqual(self.data["monsters.json"], ["바다전갈", "코라퓨퓨", "숨은 몬스터"])

    def test_spawns_merge_records_with_one_name(self):
        spawns = {e["name"]: e for e in self.data["monster_spawns.json"]}
        self.assertEqual(spawns["바다전갈"]["levels"], [22, 24])
        self.assertEqual(
            spawns["바다전갈"]["maps"],
            [
                dict(map=13, map_name="데저트해안 필드3", kinds=["mission", "region"]),
                dict(map=14, map_name="데저트해안 필드4", kinds=["region"]),
            ],
        )
        self.assertEqual(spawns["숨은 몬스터"]["maps"], [])

    def test_map_graph_keeps_walkable_portals_between_registered_maps(self):
        graph = self.data["map_graph.json"]
        self.assertEqual(graph["maps"], {"13": "데저트해안 필드3", "14": "데저트해안 필드4"})
        self.assertEqual(graph["links"]["13"], [dict(to=14, kind="region", bounds=[1, 2, 3, 4], layer=0)])
        self.assertEqual(graph["links"]["14"], [dict(to=13, kind="door", position=[5, 6], layer=2)])

    def test_npc_places_group_npcs_by_name_with_their_spots(self):
        places = {e["name"]: e for e in self.data["npc_locations.json"]}
        self.assertEqual(
            places["파치"]["maps"],
            [dict(map=43, map_name="아쿠아리스", positions=[[1062, 2076], [900, 800]])],
        )
        self.assertEqual(places["소피아"]["maps"], [dict(map=14, map_name="데저트해안 필드4", positions=[])])
        self.assertNotIn("어디에도 없는 NPC", places)


if __name__ == "__main__":
    unittest.main()
