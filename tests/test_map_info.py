"""Minimap content of the current map: NPC dots with names, portals (game/map_info.py)."""

import queue
import struct
import threading
import unittest

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import trickster_helper.engine as macro
from test_memory_parsers import BASE, FakeMemory, actor_table, make_game
from trickster_helper.game import map_info

ROOT = 0x200000
WORLD = 0x500000
MAPS = 0x800000
LIST_NODES = 0x900000
INDEX = 43


def cp949(text, size):
    raw = text.encode("cp949")
    return raw + bytes(size - len(raw))


def spot_table(m, records, vtable=BASE + 0x9CB16C, count=None):
    table = 0x600000
    entries = []
    for i, record in enumerate(records):
        ptr = 0x620000 + i * 0x20
        m.i32(ptr, *record, 0)
        entries += [ptr, 0, 0, 1]
    entries += [0, 0, 0, 0]
    m.u32(table, *entries)
    m.u32(WORLD + 0x18EC, vtable, table, len(records), len(records) if count is None else count, 64)


def map_record(m, index, name, placed, number=None):
    m.u32(BASE + 0xC988F4, MAPS)
    record = bytearray(0x190)
    struct.pack_into("<I", record, 4, index if number is None else number)
    record[0x14 : 0x14 + 0x40] = cp949(name, 0x40)
    array = 0x880000 + index * 0x1000
    struct.pack_into("<Ii", record, 0x138, array if placed else 0, len(placed))
    m.put(MAPS + index * 0x190, record)
    rows = bytearray()
    for template, spot in placed:
        row = bytearray(0xB4)
        struct.pack_into("<ii", row, 0, template, spot)
        struct.pack_into("<i", row, 0x18, -1)
        rows += row
    if rows:
        m.put(array, rows)


def character_list(m, entries, vtable=BASE + 0x9CC6D8, flag=1):
    """CharacterInfo nodes, 0x16C apart. A link L = node+0xC holds the next link, a flag,
    the template and the name. The first node of a block has no vtable; it is found
    through the node two after it (+0x4 points two links back)."""
    links = [LIST_NODES + i * 0x16C + 0xC for i in range(len(entries))]
    for i, (template, name) in enumerate(entries):
        node = links[i] - 0xC
        back = links[i - 2] if i >= 2 else 0
        nxt = links[i + 1] if i + 1 < len(links) else 0
        m.u32(node, vtable if i else 0xDEAD, back, links[i], nxt, flag, template)
        m.put(links[i] + 0xC, cp949(name, 0x20))


def scannable(m):
    """A Game over FakeMemory that can also list its memory regions."""
    game = make_game(m)
    game.private_regions = lambda: [(start, len(data)) for start, data in m.regions]
    return game


def npc_actor(m, address, kind, name, position, template, owner=ROOT):
    raw = bytearray(0x1C4)
    struct.pack_into("<H", raw, 0x3A, kind)
    raw[0x3C : 0x3C + 0x28] = cp949(name, 0x28)
    struct.pack_into("<I", raw, 0x64, owner)
    struct.pack_into("<hh", raw, 0x6C, *position)
    struct.pack_into("<H", raw, 0x1C0, template)
    m.put(address, raw)


def portal_table(m, records):
    table = 0x640000
    entries = []
    for i, record in enumerate(records):
        ptr = 0x650000 + i * 0x40
        m.i32(ptr, *record)
        entries += [ptr, 0, 0, 1]
    m.u32(table, *entries, 0, 0, 0, 0)
    m.u32(WORLD + 0x18D8, BASE + 0x9CB164, table, len(records), len(records), 8)


def aquaris():
    """A small 아쿠아리스: two sign NPCs, one spawned-only NPC, an arrival spot, one portal."""
    m = FakeMemory()
    spot_table(
        m,
        [
            (9, 4, 0, 631, 1130),  # 돈 주반니 (sign)
            (4, 4, 0, 286, 518),  # 미란다 워티: not in the sign file
            (3, 1, 27, 100, 100),  # portal arrival point, not an NPC
            (7, 4, 0, 142, 715),  # 라비다 (sign)
            (22, 4, 0, 1339, 970),  # nobody near, not in the sign file
        ],
    )
    map_record(m, INDEX, "고스트블루 타운 - 아쿠아리스", [(1001, 9), (1037, 7), (17430, 73)])
    map_record(m, 27, "고스트블루 필드1 - 북부", [])
    character_list(m, [(1001, "돈 주반니"), (1037, "라비다"), (17430, "안타레스"), (1002, "미란다 워티")])
    npc_actor(m, 0x300000, 2, "미란다 워티", (290, 520), 1002)
    npc_actor(m, 0x301000, 2, "숨은 NPC", (-1000, -1000), 1500)  # hidden: left over from another map
    npc_actor(m, 0x302000, 3, "몬스터", (1339, 970), 99)  # a monster on a dot is not its name
    actor_table(m, ROOT, [(0, 0x300000), (1, 0x301000), (2, 0x302000)])
    portal_table(m, [(0, 0, 27, 2000, 100, 2040, 140, 0)])
    m.u32(ROOT + 0x1B88, INDEX)
    return m, dict(world=WORLD, root=ROOT, map_index=INDEX)


class ParserTests(unittest.TestCase):
    def test_spots_are_read_and_the_table_is_checked(self):
        m, state = aquaris()
        self.assertEqual(map_info.spots(make_game(m), WORLD)[0], (9, 4, 0, 631, 1130))
        spot_table(m, [(9, 4, 0, 1, 1)], vtable=BASE + 4)
        with self.assertRaises(ValueError):
            map_info.spots(make_game(m), WORLD)
        spot_table(m, [(9, 4, 0, 1, 1)], count=2)
        with self.assertRaises(ValueError):
            map_info.spots(make_game(m), WORLD)

    def test_placed_npcs_come_from_the_map_record(self):
        m, _ = aquaris()
        game = make_game(m)
        self.assertEqual(map_info.placed_npcs(game, INDEX), [(1001, 9), (1037, 7), (17430, 73)])
        self.assertEqual(map_info.placed_npcs(game, 27), [])
        map_record(m, 50, "엉뚱한 맵", [(1, 1)], number=51)
        with self.assertRaises(ValueError):
            map_info.placed_npcs(game, 50)

    def test_character_names_are_found_by_scanning_for_the_nodes(self):
        m, _ = aquaris()
        names = map_info.character_names(scannable(m))
        self.assertEqual(
            names, {1001: "돈 주반니", 1037: "라비다", 17430: "안타레스", 1002: "미란다 워티"}
        )  # 돈 주반니 is the block head without a vtable

    def test_character_names_need_real_nodes(self):
        m = FakeMemory()
        character_list(m, [(1, "a"), (2, "b"), (3, "c")], vtable=BASE + 8)
        with self.assertRaises(ValueError):
            map_info.character_names(scannable(m))
        m = FakeMemory()
        character_list(m, [(1, "a"), (2, "b"), (3, "c")], flag=0)
        with self.assertRaises(ValueError):
            map_info.character_names(scannable(m))

    def test_visible_npcs_skip_hidden_monsters_and_other_owners(self):
        m, state = aquaris()
        npc_actor(m, 0x303000, 5, "아이템 걸", (431, 586), 5001, owner=ROOT + 4)
        actor_table(m, ROOT, [(0, 0x300000), (1, 0x301000), (2, 0x302000), (3, 0x303000)])
        self.assertEqual(
            map_info.visible_npcs(make_game(m), state),
            [dict(name="미란다 워티", template=1002, position=(290, 520))],
        )


class NpcMapTests(unittest.TestCase):
    def test_npc_maps_lists_named_npcs_of_every_map(self):
        m, _ = aquaris()
        map_record(m, 50, "노라의 하수관", [(1002, 3), (9999, 4)])
        names = {1001: "돈 주반니", 1037: "라비다", 17430: "안타레스", 1002: "미란다 워티"}
        found = map_info.npc_maps(make_game(m), names)
        self.assertEqual(found, {INDEX: ["돈 주반니", "라비다", "안타레스"], 50: ["미란다 워티"]})


class ReadTests(unittest.TestCase):
    def test_npc_dots_get_names_from_the_sign_list_or_a_visible_npc(self):
        m, state = aquaris()
        game = make_game(m)
        info = map_info.read(game, state, map_info.character_names(scannable(m)))
        self.assertEqual((info["map"], info["map_name"]), (INDEX, "고스트블루 타운 - 아쿠아리스"))
        self.assertEqual(
            info["npcs"],
            [
                dict(spot=4, name="미란다 워티", template=1002, position=(286, 518), source="seen"),
                dict(spot=7, name="라비다", template=1037, position=(142, 715), source="map"),
                dict(spot=9, name="돈 주반니", template=1001, position=(631, 1130), source="map"),
                dict(spot=22, name=None, template=None, position=(1339, 970), source=None),
            ],
        )
        self.assertEqual(
            info["portals"],
            [
                dict(
                    destination=27,
                    destination_name="고스트블루 필드1 - 북부",
                    area=(2000, 100, 2040, 140),
                    position=(2020, 120),
                )
            ],
        )

    def test_a_name_seen_earlier_is_kept_after_the_npc_leaves_the_screen(self):
        m, state = aquaris()
        game = make_game(m)
        names = map_info.character_names(scannable(m))
        first = map_info.read(game, state, names)
        actor_table(m, ROOT, [])
        again = map_info.read(game, state, names, previous=first)
        self.assertEqual(again["npcs"][0]["name"], "미란다 워티")
        self.assertIsNone(map_info.read(game, state, names)["npcs"][0]["name"])

    def test_missing_names_leave_the_dot_unnamed(self):
        m, state = aquaris()
        info = map_info.read(make_game(m), state, {})
        self.assertEqual(
            info["npcs"][1], dict(spot=7, name=None, template=1037, position=(142, 715), source=None)
        )


class FakeMapGame:
    def __init__(self):
        self.name_reads = 0
        self.fail = None
        self.names_error = None
        self.scan_done = threading.Event()
        self.scan_done.set()
        self.npcs = [dict(spot=1, name="파치")]

    def character_names(self):
        self.scan_done.wait(2)
        self.name_reads += 1
        if self.names_error:
            raise self.names_error
        return {1178: "파치"}

    def map_info(self, state, names, previous=None):
        if self.fail:
            raise self.fail
        return dict(map=state["map_index"], npcs=list(self.npcs), portals=[], names=len(names))

    def npc_maps(self, names):
        return {43: [names[1178]]}


class EngineRefreshTests(unittest.TestCase):
    def engine(self):
        events = queue.Queue()
        engine = macro.Engine(events)
        engine.game = FakeMapGame()
        return engine, events

    def drain(self, events):
        out = []
        while not events.empty():
            out.append(events.get_nowait())
        return [value for kind, value in out if kind == "map_info"]

    def test_names_load_in_the_background_and_the_map_is_read_again(self):
        engine, events = self.engine()
        state = dict(world=1, map_index=43)
        engine.game.scan_done.clear()
        engine.refresh_map_info(state, 10.0)  # names not loaded yet: dots without names
        self.assertEqual(self.drain(events)[0]["names"], 0)
        engine.game.scan_done.set()
        engine.names_thread.join(2)
        engine.refresh_map_info(state, 10.1)  # loaded: read again at once
        self.assertEqual(
            self.drain(events), [dict(map=43, npcs=[dict(spot=1, name="파치")], portals=[], names=1)]
        )
        engine.refresh_map_info(state, 10.5)  # too soon
        engine.refresh_map_info(state, 13.0)  # same content
        self.assertEqual(self.drain(events), [])
        engine.game.npcs = []
        engine.refresh_map_info(state, 16.0)
        self.assertEqual(self.drain(events)[0]["npcs"], [])
        self.assertEqual(engine.game.name_reads, 1)

    def test_every_map_npc_list_is_sent_once_the_names_are_known(self):
        engine, events = self.engine()
        engine.refresh_map_info(dict(world=1, map_index=43), 10.0)
        engine.names_thread.join(2)
        sent = []
        while not events.empty():
            kind, value = events.get_nowait()
            if kind == "npc_maps":
                sent.append(value)
        self.assertEqual(sent, [{43: ["파치"]}])

    def test_a_failed_name_scan_is_retried_later_and_a_stale_one_is_dropped(self):
        engine, events = self.engine()
        engine.game.names_error = ValueError("없음")
        engine.refresh_map_info(dict(world=1, map_index=43), 10.0)
        engine.names_thread.join(2)
        self.assertIsNone(engine.character_names)
        self.assertGreater(engine.names_retry_at, 0)
        engine.game.names_error = None
        engine.names_retry_at = 0
        engine.refresh_map_info(dict(world=1, map_index=43), 20.0)
        engine.reset_map_info()  # the game was reconnected meanwhile
        engine.names_thread.join(2)
        self.assertIsNone(engine.character_names)

    def test_a_new_map_is_read_at_once_and_errors_are_retried(self):
        engine, events = self.engine()
        engine.refresh_map_info(dict(world=1, map_index=43), 10.0)
        engine.names_thread.join(2)
        self.drain(events)
        engine.game.fail = ValueError("맵 전환 중")
        engine.refresh_map_info(dict(world=2, map_index=27), 10.1)  # new map: no waiting
        self.assertEqual(self.drain(events), [None])  # the old map's dots are gone
        engine.game.fail = None
        engine.refresh_map_info(dict(world=2, map_index=27), 10.5)
        self.assertEqual(self.drain(events), [])  # retried after a second
        engine.refresh_map_info(dict(world=2, map_index=27), 11.2)
        self.assertEqual(self.drain(events)[0]["map"], 27)

    def test_games_without_map_reading_are_ignored(self):
        engine, events = self.engine()
        engine.game = object()
        engine.refresh_map_info(dict(world=1, map_index=43), 10.0)
        self.assertEqual(self.drain(events), [])


if __name__ == "__main__":
    unittest.main()
