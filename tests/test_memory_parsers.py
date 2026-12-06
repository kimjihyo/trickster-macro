"""Characterization tests for read-only game-memory parsers.

A FakeMemory stands in for the client process: each test lays out the exact
structures the parsers expect (offsets taken from the analyzed client build)
and pins the decoded result, so refactors cannot silently change parsing.
"""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import trickster_helper.engine as macro
import trickster_helper.game.names as game_names
import trickster_helper.game.skills as game_skills
import trickster_helper.hunt.hunter as hunt
import trickster_helper.hunt.settings as skills

BASE = 0x400000


class FakeMemory:
    """Sparse little-endian address space. Later writes shadow earlier ones."""

    def __init__(self, base=BASE):
        self.base = base
        self.regions = []

    def put(self, address, data):
        self.regions.insert(0, (address, bytes(data)))

    def u32(self, address, *values):
        self.put(address, struct.pack(f"<{len(values)}I", *values))

    def i32(self, address, *values):
        self.put(address, struct.pack(f"<{len(values)}i", *values))

    def h16(self, address, *values):
        self.put(address, struct.pack(f"<{len(values)}h", *values))

    def read(self, address, size):
        out = bytearray(size)
        missing = set(range(size))
        for start, data in self.regions:
            lo = max(address, start)
            hi = min(address + size, start + len(data))
            for offset in [o for o in range(lo - address, hi - address) if o in missing]:
                out[offset] = data[address + offset - start]
                missing.discard(offset)
            if not missing:
                return bytes(out)
        raise OSError(f"unmapped read {address:#x}+{size:#x}")

    def pointer(self, address):
        return struct.unpack("<I", self.read(address, 4))[0]


def make_game(memory):
    """A Game whose process reads are served by FakeMemory."""
    game = macro.Game.__new__(macro.Game)
    game.base = memory.base
    game.read = memory.read
    game.pointer = memory.pointer
    return game


def actor_table(memory, root, actors, mask=3, table=0x100000, nodes=0x110000):
    """Lay out the client's actor hash table: buckets of (_,entry,next) nodes."""
    buckets = [0] * (mask + 1)
    for index, (bucket, actor) in enumerate(actors):
        node = nodes + index * 0x20
        entry = node + 0x10
        memory.u32(node, 0, entry, buckets[bucket])
        memory.u32(entry + 8, actor)
        buckets[bucket] = node
    memory.u32(root + 0x38, table, mask)
    memory.u32(table, *buckets)


def raw_actor(size, **fields):
    raw = bytearray(size)
    layout = {
        "vtable": (0, "<I"),
        "phase": (0x1C, "<i"),
        "ident": (0x38, "<H"),
        "kind": (0x3A, "<H"),
        "owner": (0x64, "<I"),
        "x": (0x6C, "<h"),
        "y": (0x6E, "<h"),
        "hp": (0x1C4, "<i"),
        "max_hp": (0x1F0, "<i"),
        "template": (0x1C0, "<H"),
    }
    for key, value in fields.items():
        if key == "bounds":
            struct.pack_into("<4h", raw, 0x84, *value)
        elif key == "ghost":
            raw[0x180] = value
        elif key == "name":
            text = value.encode("cp949")[:0x27]
            raw[0x3C : 0x3C + len(text)] = text
        elif key == "hidden":
            raw[0x184] = value
        else:
            offset, fmt = layout[key]
            struct.pack_into(fmt, raw, offset, value)
    return raw


class ActorTableTests(unittest.TestCase):
    ROOT = 0x200000
    SELF = 0x300000

    def test_other_characters_filters_kind_owner_self_and_offscreen(self):
        m = FakeMemory()
        players = {
            0x310000: raw_actor(0x90, kind=1, owner=self.ROOT, x=100, y=200),
            0x320000: raw_actor(0x90, kind=3, owner=self.ROOT, x=1, y=1),  # monster
            0x330000: raw_actor(0x90, kind=1, owner=0xDEAD, x=5, y=5),  # other map root
            0x340000: raw_actor(0x90, kind=1, owner=self.ROOT, x=-1, y=10),  # not placed
            0x350000: raw_actor(0x90, kind=1, owner=self.ROOT, x=7, y=8),
            self.SELF: raw_actor(0x90, kind=1, owner=self.ROOT, x=9, y=9),
        }
        for address, raw in players.items():
            m.put(address, raw)
        actor_table(
            m,
            self.ROOT,
            [(0, 0x310000), (0, 0x320000), (1, 0x330000), (2, 0x340000), (2, 0x350000), (3, self.SELF)],
        )
        result = make_game(m).other_characters(dict(root=self.ROOT, actor=self.SELF))
        self.assertEqual(sorted(result), [(7, 8), (100, 200)])

    def test_other_characters_rejects_invalid_table_mask(self):
        m = FakeMemory()
        m.u32(self.ROOT + 0x38, 0x100000, 6)
        with self.assertRaises(RuntimeError):
            make_game(m).other_characters(dict(root=self.ROOT, actor=self.SELF))

    def test_cyclic_bucket_chain_terminates(self):
        m = FakeMemory()
        m.put(0x310000, raw_actor(0x90, kind=1, owner=self.ROOT, x=3, y=4))
        node = 0x110000
        m.u32(node, 0, node + 0x10, node)
        m.u32(node + 0x18, 0x310000)
        m.u32(self.ROOT + 0x38, 0x100000, 0)
        m.u32(0x100000, node)
        self.assertEqual(make_game(m).other_characters(dict(root=self.ROOT, actor=self.SELF)), [(3, 4)])

    def ground(self, m, ghost_visible=0):
        m.put(self.SELF + 0x33DC, bytes([ghost_visible]))
        vt = BASE + 0x9DDC9C
        items = {
            0x310000: dict(
                vtable=vt, phase=0, owner=self.ROOT, ident=11, x=500, y=500, bounds=(-12, -15, 12, 6)
            ),
            0x320000: dict(
                vtable=vt, phase=0, owner=self.ROOT, ident=12, x=520, y=500, bounds=(0, 0, 0, 0)
            ),  # invalid bounds
            0x330000: dict(vtable=vt, phase=0, owner=self.ROOT, ident=13, x=900, y=900),  # far
            0x340000: dict(vtable=vt, phase=0, owner=self.ROOT, ident=14, x=500, y=510, ghost=1),
            0x350000: dict(vtable=vt, phase=0, owner=self.ROOT, ident=15, x=500, y=520, hidden=1),
            0x360000: dict(vtable=vt, phase=-1, owner=self.ROOT, ident=16, x=500, y=530),
            0x370000: dict(vtable=vt + 4, phase=0, owner=self.ROOT, ident=17, x=500, y=540),  # not an item
            0x380000: dict(vtable=vt, phase=0, owner=self.ROOT, ident=18, x=500, y=550),
        }  # no item record
        for address, fields in items.items():
            m.put(address, raw_actor(0x224, **fields))
            m.u32(address + 0x220, 0 if fields["ident"] == 18 else 0x900000 + fields["ident"])
        actor_table(m, self.ROOT, [(i % 4, a) for i, a in enumerate(items)])
        return dict(root=self.ROOT, actor=self.SELF, position=(500, 500))

    def test_ground_items_layout_radius_ghost_and_bounds(self):
        m = FakeMemory()
        state = self.ground(m)
        result = make_game(m).ground_items(state, radius=64)
        self.assertEqual(
            sorted((i["id"], i["position"], i["bounds"], i["ghost"]) for i in result),
            [(11, (500, 500), (-12, -15, 12, 6), False), (12, (520, 500), (-28, -48, 28, 16), False)],
        )
        self.assertEqual({i["actor"] for i in result}, {0x310000, 0x320000})

    def test_ground_items_carry_the_item_name(self):
        # Live 2026-12-06: dropped item actor +0x220 -> item, +0x24 -> template, +0x14 -> name.
        m = FakeMemory()
        state = self.ground(m)
        m.u32(0x900000 + 11 + 0x24, 0x910000)
        m.u32(0x910000, 2007)
        m.u32(0x910000 + 0x14, 0x920000)
        m.put(0x920000, "증정 핑크포션".encode("cp949") + bytes(0x80))
        names = {i["id"]: i["name"] for i in make_game(m).ground_items(state, radius=64)}
        self.assertEqual(names, {11: "증정 핑크포션", 12: ""})

    def test_ground_items_unbounded_radius_and_visible_ghosts(self):
        m = FakeMemory()
        state = self.ground(m, ghost_visible=1)
        ids = sorted(i["id"] for i in make_game(m).ground_items(state, radius=None))
        self.assertEqual(ids, [11, 12, 13, 14])

    def test_monsters_layout_and_filters(self):
        m = FakeMemory()
        m.put(self.SELF + 0x33DC, bytes([0]))
        vt = BASE + 0x9DC354
        vt2 = BASE + 0x9DC6A4
        mobs = {
            0x310000: dict(
                vtable=vt,
                phase=0,
                ident=1,
                kind=3,
                owner=self.ROOT,
                x=100,
                y=120,
                hp=50,
                max_hp=80,
                template=77,
                bounds=(-10, -40, 10, 5),
                name="코라퓨퓨 령",
            ),
            0x320000: dict(
                vtable=vt2, phase=2, ident=2, kind=3, owner=self.ROOT, x=-1, y=-1, hp=0, max_hp=80
            ),  # dead, unplaced
            0x330000: dict(
                vtable=vt, phase=0, ident=3, kind=3, owner=self.ROOT, x=-1, y=5, hp=10, max_hp=80
            ),  # alive, unplaced
            0x340000: dict(
                vtable=vt, phase=0, ident=4, kind=1, owner=self.ROOT, x=5, y=5, hp=10, max_hp=80
            ),  # not monster kind
            0x350000: dict(
                vtable=vt, phase=0, ident=5, kind=3, owner=self.ROOT, x=5, y=5, hp=10, max_hp=0
            ),  # invalid max hp
            0x360000: dict(
                vtable=vt, phase=0, ident=6, kind=3, owner=self.ROOT, x=6, y=6, hp=10, max_hp=80, ghost=1
            ),
            0x370000: dict(
                vtable=vt + 8, phase=0, ident=7, kind=3, owner=self.ROOT, x=7, y=7, hp=10, max_hp=80
            ),
        }
        for address, fields in mobs.items():
            m.put(address, raw_actor(0x1F4, **fields))
        actor_table(m, self.ROOT, [(i % 4, a) for i, a in enumerate(mobs)])
        result = {r["id"]: r for r in hunt.monsters(make_game(m), dict(root=self.ROOT, actor=self.SELF))}
        self.assertEqual(sorted(result), [1, 2, 6])
        self.assertEqual(
            result[1],
            dict(
                actor=0x310000,
                id=1,
                position=(100, 120),
                bounds=(-10, -40, 10, 5),
                hp=50,
                max_hp=80,
                phase=0,
                template=77,
                ghost=False,
                targetable=True,
                name="코라퓨퓨 령",
            ),
        )
        self.assertEqual(result[2]["name"], "")
        self.assertEqual(result[2]["bounds"], (-24, -64, 24, 8))
        self.assertFalse(result[6]["targetable"])
        self.assertFalse(hunt.living(result[6]))
        self.assertFalse(hunt.living(result[2]))
        self.assertTrue(hunt.living(result[1]))


class PortalAndCrazyTests(unittest.TestCase):
    ROOT = 0x200000
    WORLD = 0x500000

    def portals(self, m, records, count=None, vtable=BASE + 0x9CB164):
        table = 0x600000
        entries = []
        for index, record in enumerate(records):
            ptr = 0x610000 + index * 0x40
            m.i32(ptr, *record)
            entries += [ptr, 0, 0, 1]
        entries += [0, 0, 0, 0]  # trailing unoccupied slot
        m.u32(table, *entries)
        count = len(records) if count is None else count
        m.u32(self.WORLD + 0x18D8, vtable, table, len(records), count, 8)
        m.u32(self.ROOT + 0x1B88, 155)
        return dict(world=self.WORLD, root=self.ROOT, map_index=155)

    def test_portal_regions_keep_transfer_kinds_sorted(self):
        m = FakeMemory()
        state = self.portals(
            m,
            [
                (0, 1, 0, 300, 300, 340, 340, 0),
                (0, 0, 12, 100, 100, 140, 140, 0),
                (0, 9, 0, 1, 1, 2, 2, 0),
                (0, 5, 7, 9, 9, 9, 9, 0),
            ],
        )
        self.assertEqual(
            make_game(m).portal_regions(state), ((100, 100, 140, 140, 12), (300, 300, 340, 340, 0))
        )

    def test_portal_regions_reject_unknown_table(self):
        m = FakeMemory()
        state = self.portals(m, [(0, 1, 0, 1, 1, 2, 2, 0)], vtable=BASE + 4)
        with self.assertRaises(ValueError):
            make_game(m).portal_regions(state)

    def test_portal_regions_reject_inverted_rect_and_count_mismatch(self):
        m = FakeMemory()
        state = self.portals(m, [(0, 1, 0, 5, 5, 1, 1, 0)])
        with self.assertRaises(ValueError):
            make_game(m).portal_regions(state)
        m = FakeMemory()
        state = self.portals(m, [(0, 1, 0, 1, 1, 2, 2, 0)], count=2)
        with self.assertRaises(ValueError):
            make_game(m).portal_regions(state)

    def test_portal_regions_reject_map_change_during_read(self):
        m = FakeMemory()
        state = self.portals(m, [(0, 1, 0, 1, 1, 2, 2, 0)])
        m.u32(self.ROOT + 0x1B88, 156)
        with self.assertRaises(ValueError):
            make_game(m).portal_regions(state)

    def crazy(self, m, visible, active, remaining, vtable=BASE + 0x9F5D5C):
        m.u32(self.ROOT + 0x570, 0x700000)
        m.u32(0x700000 + 0x1C98, 0x710000)
        m.u32(0x710000, vtable)
        raw = bytearray(0x1C)
        raw[0] = visible
        raw[0x14] = active
        struct.pack_into("<i", raw, 0x18, remaining)
        m.put(0x710000 + 0x454, raw)

    def test_crazy_status_decodes_active_bonus(self):
        m = FakeMemory()
        self.crazy(m, 1, 1, 4500)
        self.assertEqual(
            make_game(m).crazy_status(self.ROOT),
            {"crazy_active": True, "crazy_remaining_ms": 4500, "gauge_visible": True},
        )
        m = FakeMemory()
        self.crazy(m, 0, 1, -5)
        self.assertEqual(
            make_game(m).crazy_status(self.ROOT),
            {"crazy_active": False, "crazy_remaining_ms": 0, "gauge_visible": False},
        )

    def test_crazy_status_without_control_and_with_bad_values(self):
        m = FakeMemory()
        m.u32(self.ROOT + 0x570, 0x700000)
        m.u32(0x700000 + 0x1C98, 0)
        self.assertEqual(
            make_game(m).crazy_status(self.ROOT),
            {"crazy_active": False, "crazy_remaining_ms": 0, "gauge_visible": False},
        )
        m = FakeMemory()
        self.crazy(m, 1, 1, 10, vtable=BASE)
        with self.assertRaises(RuntimeError):
            make_game(m).crazy_status(self.ROOT)
        m = FakeMemory()
        self.crazy(m, 1, 1, 3600001)
        with self.assertRaises(RuntimeError):
            make_game(m).crazy_status(self.ROOT)


def full_state_memory(
    phase=3, pressure=150.5, code=1, movement=2, mode_flags=0x02, band_param=True, life=420
):
    m = FakeMemory()
    root = 0x200000
    actor = 0x300000
    world = 0x500000
    m.u32(BASE + 0xCF2C60, root)
    m.u32(root + 0x568, actor)
    m.u32(root + 0x384, 0x520000)
    m.u32(0x520000, world)
    drill = bytearray(0x60)
    struct.pack_into("<II", drill, 0, BASE + 0x9CABFC, root)
    struct.pack_into("<I", drill, 0xC, 0x800000)
    struct.pack_into("<I", drill, 0x14, 0x810000 if band_param else 0)
    struct.pack_into("<i", drill, 0x24, phase)
    struct.pack_into("<f", drill, 0x28, pressure)
    struct.pack_into("<f", drill, 0x30, 60.0)
    m.put(actor + 0x67D4, drill)
    m.h16(0x810000 + 0x12, 64)
    m.u32(actor + 0x42B4, 0x820000)
    m.i32(0x820000 + 0x28, life)
    m.put(actor + 0x6790, struct.pack("<H", mode_flags))
    m.u32(actor, 0x830000)
    m.u32(0x830000 + 0x74, BASE + 0x2C8CD0)
    m.u32(actor + 0x508, 1)
    m.u32(actor + 0x4E8 + 16, code)
    m.u32(actor + 0x178, movement)
    m.put(actor + 0x3D3C, b"\0")
    m.u32(actor + 0x1C, 5)
    m.u32(root + 0x1B88, 155)
    m.h16(actor + 0x6C, 1000, 2000)
    m.h16(root + 0x560, 488, 1616)
    m.h16(actor + 0x84, -20, -66, 22, 6)
    m.i32(BASE + 0xCF9E50, 1024, 768)
    m.u32(root + 0x570, 0x700000)
    m.u32(0x700000 + 0x1C98, 0)
    return m


class StateTests(unittest.TestCase):
    def test_full_state_snapshot(self):
        state = make_game(full_state_memory()).state()
        self.assertEqual(
            state,
            {
                "world": 0x500000,
                "map_index": 155,
                "root": 0x200000,
                "actor": 0x300000,
                "position": (1000, 2000),
                "camera": (488, 1616),
                "actor_bounds": (-20, -66, 22, 6),
                "render": (1024, 768),
                "phase": 3,
                "pressure": 150.5,
                "progress": 15.0,
                "band": 64,
                "equipped_drill": 0x820000,
                "cached_drill": 0x800000,
                "life": 420,
                "drill_equipped": True,
                "drill_swap_pending": True,
                "drill_mode": True,
                "mode_flags": 2,
                "actor_phase": 2,
                "animation_code": 1,
                "actor_lifecycle": 5,
                "crazy_active": False,
                "crazy_remaining_ms": 0,
                "gauge_visible": False,
            },
        )

    def test_state_defaults_band_and_reports_unequipped_drill(self):
        m = full_state_memory(band_param=False, mode_flags=0x10)
        m.u32(0x300000 + 0x42B4, 0)
        state = make_game(m).state()
        self.assertEqual(
            (
                state["band"],
                state["drill_mode"],
                state["drill_equipped"],
                state["life"],
                state["drill_swap_pending"],
            ),
            (80, False, False, None, False),
        )

    def test_state_rejects_unexpected_layouts(self):
        for kwargs in (dict(phase=9), dict(pressure=float("nan")), dict(pressure=250.0)):
            with self.subTest(**kwargs), self.assertRaises(RuntimeError):
                make_game(full_state_memory(**kwargs)).state()
        m = full_state_memory()
        m.u32(0x300000 + 0x67D4, BASE)
        with self.assertRaises(RuntimeError):
            make_game(m).state()
        m = full_state_memory()
        m.u32(0x300000 + 0x508, 9)
        with self.assertRaises(RuntimeError):
            make_game(m).state()
        m = full_state_memory()
        m.u32(0x830000 + 0x74, 0)
        with self.assertRaises(RuntimeError):
            make_game(m).state()


class TerrainReadTests(unittest.TestCase):
    def layout(self, cells, width, height, sx=16, kind=1):
        m = FakeMemory()
        world = 0x500000
        table = 0x600000
        record = 0x610000
        grid = 0x620000
        m.u32(world + 0x18C4, 0, table, 1, 2, 4)
        m.u32(table, 0x699999, 0, 0, 1, record, 0, 0, 1)
        m.u32(0x699999, BASE + 0x9CB12C, 2, 0, 16, 16, width, height)  # non-collision layer is skipped
        m.u32(record, BASE + 0x9CB12C, kind, grid, sx, 16, width, height)
        m.put(grid, cells)
        return m, dict(world=world)

    def test_reads_collision_grid_and_flood_fills_from_player(self):
        cells = bytes([0, 0, 1, 0, 0, 1, 1, 0, 0, 0, 1, 0])
        m, state = self.layout(cells, 4, 3)
        state["position"] = (8, 8)
        terrain = make_game(m).terrain(state)
        self.assertEqual((terrain.width, terrain.height), (4, 3))
        self.assertEqual(terrain.reachable, {(0, 0), (1, 0), (0, 1), (0, 2), (1, 2)})

    def test_rejects_unexpected_grid(self):
        m, state = self.layout(bytes([0, 2, 0, 0]), 2, 2)
        state["position"] = (8, 8)
        with self.assertRaises(RuntimeError):
            make_game(m).terrain(state)
        m, state = self.layout(bytes(4), 2, 2, sx=8)
        state["position"] = (8, 8)
        with self.assertRaises(RuntimeError):
            make_game(m).terrain(state)

    def test_missing_collision_layer(self):
        m, state = self.layout(bytes(4), 2, 2, kind=2)
        state["position"] = (8, 8)
        with self.assertRaises(RuntimeError):
            make_game(m).terrain(state)


class HotbarTests(unittest.TestCase):
    def test_hotbar_reads_active_page_skills_and_item_stacks(self):
        m = FakeMemory()
        root = 0x200000
        m.u32(root + 0x570, 0x700000)
        m.u32(0x700000 + 0x1BEC, 0x710000)
        m.i32(0x710000 + 0x4D8, 1)
        m.h16(0x710000 + 0x4DC, 2)
        m.u32(0x710000 + 0x468 + (1 * 5 + 2) * 4, 0x720000)
        slots = [0] * 8
        slots[0] = 0x730000
        slots[3] = 0x740000
        m.u32(0x720000 + 0x1FC, *slots)
        skill = bytearray(0x20)
        struct.pack_into("<II", skill, 0, 0, 1004)
        struct.pack_into("<i", skill, 0x14, 1)
        m.put(0x730000 + 0x234, skill)
        item = bytearray(0x20)
        struct.pack_into("<II", item, 0, 0x750000, 0)
        struct.pack_into("<i", item, 0x14, 0)
        m.put(0x740000 + 0x234, item)
        m.u32(0x750000 + 0x24, 0x760000)
        m.i32(0x760000 + 0xC, 10)
        m.i32(0x750000 + 0x28, 37)
        page, result = hunt.hotbar(make_game(m), dict(root=root))
        self.assertEqual(page, (1, 2))
        self.assertEqual(
            result,
            [
                {"key": 0x70, "slot": 1, "skill": 1004, "item": 0},
                {"key": 0x73, "slot": 4, "skill": 0, "item": 0x750000, "category": 10, "count": 37},
            ],
        )

    def test_hotbar_rejects_invalid_page(self):
        m = FakeMemory()
        root = 0x200000
        m.u32(root + 0x570, 0x700000)
        m.u32(0x700000 + 0x1BEC, 0x710000)
        m.i32(0x710000 + 0x4D8, 2)
        m.h16(0x710000 + 0x4DC, 0)
        with self.assertRaises(RuntimeError):
            hunt.hotbar(make_game(m), dict(root=root))

    def test_vitals_validation(self):
        m = FakeMemory()
        m.i32(0x300000 + 0x1C4, 10, 20, 0, 0, 0, 30, 0, 0, 0, 0, 0, 15)
        self.assertEqual(
            hunt.vitals(make_game(m), dict(actor=0x300000)), dict(hp=10, mp=20, max_hp=15, max_mp=30)
        )
        m.i32(0x300000 + 0x1C4, 16, 20, 0, 0, 0, 30, 0, 0, 0, 0, 0, 15)
        with self.assertRaises(RuntimeError):
            hunt.vitals(make_game(m), dict(actor=0x300000))


class SkillBookTests(unittest.TestCase):
    def book(self):
        m = FakeMemory()
        actor = 0x300000
        head = bytearray(0x30)
        struct.pack_into("<I", head, 0, 0x400100)
        struct.pack_into("<I", head, 0x1C, 3)
        m.put(actor + 0x6680, head)
        entries = bytearray(3 * 20)
        struct.pack_into("<II", entries, 0, 0x400200, 1004)
        struct.pack_into("<II", entries, 40, 0x400300, 2111)
        m.put(0x400100, entries)

        def learned(address, key, level, param):
            raw = bytearray(0x1C)
            struct.pack_into("<I", raw, 8, key)
            struct.pack_into("<h", raw, 0xC, level)
            struct.pack_into("<I", raw, 0x18, param)
            m.put(address, raw)
            m.u32(param, key)

        learned(0x400200, 1004, 3, 0x401000)
        learned(0x400300, 2111, 0, 0x402000)
        meta = bytearray(0x78)
        struct.pack_into("<III", meta, 0, 1004, 2, 0x403000)
        struct.pack_into("<I", meta, 0x14, 0x404000)
        struct.pack_into("<I", meta, 0x48, 2)
        m.put(0x401000, meta)
        m.put(0x403000, "불굴의 투지".encode("cp949") + bytes(256))
        m.put(0x404000, b"desc\0" + bytes(2048))
        # Hash lookup for a slot-only skill (1003): table/mask, bucket -> node -> record.
        m.u32(BASE + 0xC97FE8 + 0x3EE0, 0x405000, 7)
        m.u32(0x405000, *[0] * 8)
        m.u32(0x405000 + (1003 & 7) * 4, 0x406000)
        m.u32(0x406000, 0, 0x407000, 0)
        m.u32(0x407000 + 0xB0, 1003)
        meta2 = bytearray(0x78)
        struct.pack_into("<III", meta2, 0, 1003, 3, 0)
        struct.pack_into("<I", meta2, 0x48, 0)
        m.put(0x407000 + 8, meta2)
        m.put(0x404000 + 2048, bytes(16))
        return game_skills.SkillBook(make_game(m)), actor

    def test_learned_skills_validate_level_and_param(self):
        book, actor = self.book()
        self.assertEqual(book.learned(actor), {1004: {"level": 3, "param": 0x401000}})

    def test_catalog_merges_learned_and_hotbar_slots(self):
        book, actor = self.book()
        result = book.catalog(
            dict(actor=actor), [dict(skill=1004, slot=1), dict(skill=1003, slot=2), dict(skill=0, slot=3)]
        )
        self.assertEqual(
            [(r["id"], r["name"], r["kind"], r["level"], r["slot"]) for r in result],
            [(1003, "", "buff", 0, 2), (1004, "불굴의 투지", "attack", 3, 1)],
        )
        self.assertEqual(result[1]["description"], "desc")
        self.assertEqual(result[1]["target_mode"], 2)
        self.assertEqual(book.metadata(1004)["name"], "불굴의 투지")  # served from cache

    def test_unknown_skill_metadata_falls_back(self):
        # Never show the raw id as a name.
        book, _ = self.book()
        self.assertEqual(
            book.metadata(9999),
            {
                "id": 9999,
                "name": "이름을 읽지 못한 스킬",
                "description": "",
                "kind": "unknown",
                "category": 0,
            },
        )

    def test_skill_name_read_once_survives_a_failed_read(self):
        book, actor = self.book()
        book.catalog(dict(actor=actor), [dict(skill=1004, slot=1)])
        later, _ = self.book()
        with patch.object(later, "metadata", side_effect=ValueError("스킬 ID 검증 실패")):
            result = later.catalog(dict(actor=actor), [dict(skill=1004, slot=1)])
        self.assertEqual([(r["id"], r["name"]) for r in result], [(1004, "불굴의 투지")])
        with patch.object(later, "metadata", side_effect=ValueError("스킬 ID 검증 실패")):
            result = later.catalog(dict(actor=actor), [dict(skill=7777, slot=2)])
        self.assertEqual({r["id"]: r["name"] for r in result}[7777], "이름을 읽지 못한 스킬")


class GameNameTests(unittest.TestCase):
    """Map and item names as the client shows them (live 2026-12-06)."""

    MAPS = 0x600000

    def map_memory(self):
        m = FakeMemory()
        m.u32(BASE + 0xC988F4, self.MAPS)
        for index, name in (
            (4, "고스트블루 입구"),
            (27, "고스트블루 필드1 - 북부"),
            (43, "고스트블루 타운 - 아쿠아리스"),
        ):
            record = bytearray(0x190)
            struct.pack_into("<I", record, 4, index)
            text = name.encode("cp949")
            record[0x14 : 0x14 + len(text)] = text
            m.put(self.MAPS + index * 0x190, record)
        m.put(self.MAPS + 5 * 0x190, bytes(0x60))  # empty slot
        return m

    def test_map_name_by_index(self):
        game = make_game(self.map_memory())
        self.assertEqual(game_names.map_name(game, 4), "고스트블루 입구")
        self.assertEqual(game_names.map_name(game, 27), "고스트블루 필드1 - 북부")
        self.assertEqual(game_names.map_name(game, 43), "고스트블루 타운 - 아쿠아리스")

    def test_map_name_rejects_wrong_record_or_missing_table(self):
        game = make_game(self.map_memory())
        self.assertIsNone(game_names.map_name(game, 5))  # record number does not match
        self.assertIsNone(game_names.map_name(game, 0))
        self.assertIsNone(game_names.map_name(game, -1))
        m = self.map_memory()
        m.u32(BASE + 0xC988F4, 0)
        self.assertIsNone(game_names.map_name(make_game(m), 4))

    def test_item_name_from_template(self):
        m = FakeMemory()
        m.u32(0x700000, 8008)
        m.u32(0x700000 + 0x14, 0x710000)
        m.put(0x710000, "카오스 드릴".encode("cp949") + bytes(0x80))
        game = make_game(m)
        self.assertEqual(game_names.item_name(game, 0x700000), "카오스 드릴")
        self.assertEqual(game_names.item_name(game, 0), "")


class SettingsPersistenceTests(unittest.TestCase):
    def test_hunt_settings_roundtrip_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hunt.json"
            with patch.object(skills, "SETTINGS", path):
                self.assertEqual(skills.load_settings(), skills.validate_settings(skills.DEFAULTS))
                saved = skills.save_settings(
                    dict(skills.DEFAULTS, hp_percent=45, skills={"1004": {"role": "attack", "range": 120}})
                )
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), saved)
                self.assertEqual(skills.load_settings(), saved)
                path.write_text("{broken", encoding="utf-8")
                self.assertEqual(skills.load_settings(), skills.validate_settings(skills.DEFAULTS))
                path.write_text(json.dumps({"hp_percent": 500}), encoding="utf-8")
                self.assertEqual(skills.load_settings(), skills.validate_settings(skills.DEFAULTS))

    def test_settings_validation_rejects_out_of_range_skill_fields(self):
        for override in (
            {"range": 10},
            {"interval": 0.1},
            {"animation": 11},
            {"cast": "x"},
            {"radius": 5},
            {"min_targets": 0},
            {"role": "x"},
        ):
            with self.subTest(**override), self.assertRaises(ValueError):
                skills.validate_settings({"skills": {"1": override}})


if __name__ == "__main__":
    unittest.main()
