"""Player vitals, hotbar and animation phase decoding."""

import struct


def vitals(game, state):
    raw = game.read(state["actor"] + 0x1C4, 0x30)
    hp, mp = struct.unpack_from("<ii", raw)
    max_mp = struct.unpack_from("<i", raw, 0x14)[0]
    max_hp = struct.unpack_from("<i", raw, 0x2C)[0]
    if not (0 < max_hp < 10000000 and 0 < max_mp < 10000000 and 0 <= hp <= max_hp and 0 <= mp <= max_mp):
        raise RuntimeError("HP/MP 구조 검증 실패")
    return dict(hp=hp, mp=mp, max_hp=max_hp, max_mp=max_mp)


def hotbar(game, state):
    ui = game.pointer(state["root"] + 0x570)
    q = game.pointer(ui + 0x1BEC)
    layout = struct.unpack("<i", game.read(q + 0x4D8, 4))[0]
    page = struct.unpack("<h", game.read(q + 0x4DC, 2))[0]
    if not 0 <= layout < 2 or not 0 <= page < 5:
        raise RuntimeError("단축키 페이지 검증 실패")
    grid = game.pointer(q + 0x468 + (layout * 5 + page) * 4)
    slots = []
    for i in range(8):
        ptr = game.pointer(grid + 0x1FC + i * 4)
        if not ptr:
            continue
        raw = game.read(ptr + 0x234, 0x20)
        item, skill = struct.unpack_from("<II", raw)
        kind = struct.unpack_from("<i", raw, 0x14)[0]
        slot = {
            "key": 0x70 + i,
            "slot": i + 1,
            "skill": skill if kind == 1 else 0,
            "item": item if kind == 0 else 0,
        }
        if slot["item"]:
            param = game.pointer(item + 0x24)
            slot["category"] = struct.unpack("<i", game.read(param + 0xC, 4))[0]
            slot["count"] = struct.unpack("<i", game.read(item + 0x28, 4))[0]
        slots.append(slot)
    return (layout, page), slots


# Player::GetState at client VA 0x6c8cd0, including its walking/transform cases.
PLAYER_PHASES = (
    0,
    -1,
    5,
    6,
    3,
    4,
    10,
    9,
    11,
    12,
    13,
    14,
    15,
    16,
    17,
    18,
    19,
    20,
    21,
    22,
    23,
    24,
    25,
    26,
    27,
    28,
    2,
    29,
    30,
    31,
    -1,
    27,
    2,
    0,
    0,
    0,
    0,
    27,
    3,
)


def decode_player_phase(code, movement, transformed=False):
    if transformed:
        value = {1: -1, 4: 3, 7: 9, 26: 2}.get(code, 0)
    else:
        value = PLAYER_PHASES[code] if 0 <= code < len(PLAYER_PHASES) else 0
    return (2 if movement == 2 else 1) if value == -1 else value
