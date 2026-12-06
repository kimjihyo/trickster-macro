"""What the minimap shows for the current map: NPC dots with names, and portals.

Live 2026-12-06 in 아쿠아리스 (details: docs/game-memory.md#미니맵):
- Dots: ``world+0x18EC`` is a ``cTable<sSpot*>``. A record is int32
  ``id, kind, dest, x, y``. Kind 4 is an NPC dot (red dots and shop icons).
- NPCs placed from the map's sign file (``data\\map\\sign\\*.nri``): the map
  record (see names.py) holds a pointer at +0x138 and a count at +0x13C. Each
  0xB4-byte record starts with ``(template, spot id)``.
- Template -> name: ``CharacterInfo`` nodes, allocated in blocks of 16 nodes
  (0x16C bytes each) and only chained inside a block. A node has the vtable
  RVA 0x9CC6D8 at +0, a link two nodes back at +0x4 and the next link at +0xC.
  A link L (= node+0xC) holds the next link at L, flag 1 at L+4, the template
  at L+8 and the CP949 name at L+0xC. A block's first node has no vtable and
  is only reached through the +0x4 link of the node two after it. They are
  found by scanning the heap for the vtable: about 5,900 monsters, pets and
  NPCs in some 6 s, so this runs once per game in the background.
- Some dots are server-spawned NPCs that are not in the sign file (6 of 25 in
  아쿠아리스). Their names come only from an NPC actor standing on the dot.
"""

import math
import struct

from trickster_helper.game import names as game_names
from trickster_helper.game.actors import scan_actor_table

SPOT_TABLE = 0x18EC
SPOT_VTABLE = 0x9CB16C
NPC_SPOT = 4
MAP_NPCS = 0x138
NPC_RECORD = 0xB4
MAX_NPCS = 1024
CHARACTER_VTABLE = 0x9CC6D8
MAX_TEMPLATE = 1000000
SCAN_CHUNK = 0x100000
NPC_KINDS = {2, 5, 14}  # Npc1, ShopNpc, SkillShopNpc
SAME_SPOT = 24  # px between an NPC's feet and its dot


def spots(game, world):
    """Every minimap dot: (id, kind, dest, x, y)."""
    header = game.read(world + SPOT_TABLE, 20)
    vtable, table, last, count, capacity = struct.unpack("<5I", header)
    if vtable != game.base + SPOT_VTABLE or count > capacity or capacity > 8192:
        raise ValueError("미니맵 지점 테이블 형식이 달라졌습니다.")
    out = []
    if count:
        if not table or last >= capacity or last + 1 < count:
            raise ValueError("미니맵 지점 목록이 올바르지 않습니다.")
        for ptr, _, _, valid in struct.iter_unpack("<4I", game.read(table, (last + 1) * 16)):
            if valid & 255 and ptr:
                out.append(struct.unpack("<5i", game.read(ptr, 20)))
    if len(out) != count:
        raise ValueError("미니맵 지점 목록이 변경 중입니다.")
    return out


def placed_npcs(game, index):
    """(template, spot id) of the NPCs the map's sign file places."""
    array = game.pointer(game.base + game_names.MAP_TABLE)
    if not array or not 0 < index < game_names.MAX_MAP:
        raise ValueError("맵 정보 표를 찾지 못했습니다.")
    raw = game.read(array + index * game_names.MAP_RECORD, MAP_NPCS + 8)
    number = struct.unpack_from("<I", raw, 4)[0]
    pointer, count = struct.unpack_from("<Ii", raw, MAP_NPCS)
    if number != index or not 0 <= count <= MAX_NPCS or (count and not pointer):
        raise ValueError("맵 NPC 목록이 올바르지 않습니다.")
    data = game.read(pointer, count * NPC_RECORD) if count else b""
    return [struct.unpack_from("<ii", data, i * NPC_RECORD) for i in range(count)]


MAP_COUNT = 1024  # map numbers to look through (the client registers about 800)


def npc_maps(game, names, count=MAP_COUNT):
    """Map number -> names of the NPCs its sign file places (every map, not only this one)."""
    array = game.pointer(game.base + game_names.MAP_TABLE)
    if not array:
        raise ValueError("맵 정보 표를 찾지 못했습니다.")
    out = {}
    for index in range(1, count):
        try:
            raw = game.read(array + index * game_names.MAP_RECORD, MAP_NPCS + 8)
            if struct.unpack_from("<I", raw, 4)[0] != index:
                continue
            pointer, total = struct.unpack_from("<Ii", raw, MAP_NPCS)
            if not pointer or not 0 < total <= MAX_NPCS:
                continue
            data = game.read(pointer, total * NPC_RECORD)
        except OSError, struct.error:
            continue
        found = []
        for i in range(total):
            name = names.get(struct.unpack_from("<i", data, i * NPC_RECORD)[0])
            if name and name not in found:
                found.append(name)
        if found:
            out[index] = found
    return out


def character_links(game):
    """Every CharacterInfo link: each node's own, plus its +0x4/+0xC neighbours."""
    needle = struct.pack("<I", game.base + CHARACTER_VTABLE)
    links = set()
    for base, size in game.private_regions():
        for start in range(base, base + size, SCAN_CHUNK):
            try:
                data = game.read(start, min(SCAN_CHUNK + 0x10, base + size - start))
            except OSError:
                continue
            offset = data.find(needle)
            while offset >= 0:
                if (start + offset) % 4 == 0 and offset + 0x10 <= len(data):
                    _, back, _, forward = struct.unpack_from("<4I", data, offset)
                    links.update((start + offset + 0xC, back, forward))
                offset = data.find(needle, offset + 1)
    links.discard(0)
    return links


def character_names(game):
    """Template -> name for every character the client knows (NPCs, monsters, pets)."""
    out = {}
    for link in character_links(game):
        try:
            raw = game.read(link, 0x2C)
        except OSError:
            continue
        if len(raw) < 0x2C:
            continue
        flag, template = struct.unpack_from("<2I", raw, 4)
        name = game_names.decode(raw[0xC:])
        if flag == 1 and 0 < template < MAX_TEMPLATE and name:
            out.setdefault(template, name)
    if not out:
        raise ValueError("캐릭터 이름 목록을 찾지 못했습니다.")
    return out


def visible_npcs(game, state):
    """NPC actors placed on this map near the player (the actor table only covers nearby ones)."""
    out = []

    def visit(actor):
        raw = game.read(actor, 0x1C4)
        kind = struct.unpack_from("<H", raw, 0x3A)[0]
        owner = struct.unpack_from("<I", raw, 0x64)[0]
        x, y = struct.unpack_from("<hh", raw, 0x6C)
        if kind not in NPC_KINDS or owner != state["root"] or x < 0 or y < 0:
            return
        name = game_names.decode(raw[0x3C:0x64])
        if name:
            out.append(dict(name=name, template=struct.unpack_from("<H", raw, 0x1C0)[0], position=(x, y)))

    scan_actor_table(game, state["root"], "NPC 목록", visit)
    return out


def nearest(npcs, position):
    best = min(npcs, key=lambda n: math.dist(n["position"], position), default=None)
    return best if best and math.dist(best["position"], position) <= SAME_SPOT else None


def read(game, state, names, previous=None):
    """The current map's NPC dots and portals.

    ``names`` is ``character_names(game)`` (read once per game). ``previous``
    is the last result for the same map: names seen on actors are kept after
    those NPCs leave the screen.
    """
    index = state["map_index"]
    placed = {spot: template for template, spot in placed_npcs(game, index)}
    visible = visible_npcs(game, state)
    known = {n["spot"]: n for n in (previous or {}).get("npcs", ()) if n.get("source") == "seen"}
    npcs = []
    for ident, kind, _, x, y in spots(game, state["world"]):
        if kind != NPC_SPOT:
            continue
        template = placed.get(ident)
        name = names.get(template) if template is not None else None
        source = "map" if name else None
        if not name:
            hit = nearest(visible, (x, y))
            if hit:
                name, template, source = hit["name"], hit["template"], "seen"
            elif ident in known:
                name, template, source = known[ident]["name"], known[ident]["template"], "seen"
        npcs.append(dict(spot=ident, name=name, template=template, position=(x, y), source=source))
    portals = [
        dict(
            destination=dest or None,
            destination_name=game_names.map_name(game, dest) if dest > 0 else None,
            area=(left, top, right, bottom),
            position=((left + right) // 2, (top + bottom) // 2),
        )
        for left, top, right, bottom, dest in game.portal_regions(state)
    ]
    return dict(
        map=index,
        map_name=game_names.map_name(game, index),
        npcs=sorted(npcs, key=lambda n: n["spot"]),
        portals=portals,
    )
