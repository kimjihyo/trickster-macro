"""Monsters in the client's actor table and live-target re-reads."""

import struct

MONSTER_VTABLES = {0x9DC354, 0x9DC6A4}  # Monster and NonResidentMonster primary vtables.


def monsters(game, state):
    table, mask = struct.unpack("<II", game.read(state["root"] + 0x38, 8))
    if not table or mask > 4095 or (mask + 1) & mask:
        raise RuntimeError("몬스터 테이블 검증 실패")
    buckets = struct.unpack("<" + str(mask + 1) + "I", game.read(table, (mask + 1) * 4))
    seen = set()
    out = []
    ghost_enabled = None
    for node in buckets:
        while node and node not in seen and len(seen) < 2048:
            seen.add(node)
            try:
                _, entry, next_node = struct.unpack("<III", game.read(node, 12))
                actor = game.pointer(entry + 8)
                if actor and game.pointer(actor) - game.base in MONSTER_VTABLES:
                    raw = game.read(actor, 0x1F4)
                    phase = struct.unpack_from("<i", raw, 0x1C)[0]
                    ident, kind = struct.unpack_from("<HH", raw, 0x38)
                    owner = struct.unpack_from("<I", raw, 0x64)[0]
                    x, y = struct.unpack_from("<hh", raw, 0x6C)
                    hp = struct.unpack_from("<i", raw, 0x1C4)[0]
                    maximum = struct.unpack_from("<i", raw, 0x1F0)[0]
                    ghost = bool(raw[0x180])
                    if ghost and ghost_enabled is None:
                        ghost_enabled = bool(game.read(state["actor"] + 0x33DC, 1)[0])
                    if (
                        kind == 3
                        and owner == state["root"]
                        and ((x >= 0 and y >= 0) or hp <= 0)
                        and 0 < maximum < 10000000
                    ):
                        bounds = struct.unpack_from("<4h", raw, 0x84)
                        if not (
                            -256 <= bounds[0] < bounds[2] <= 256 and -256 <= bounds[1] < bounds[3] <= 256
                        ):
                            bounds = (-24, -64, 24, 8)
                        out.append(
                            dict(
                                actor=actor,
                                id=ident,
                                position=(x, y),
                                bounds=bounds,
                                hp=hp,
                                max_hp=maximum,
                                phase=phase,
                                template=struct.unpack_from("<H", raw, 0x1C0)[0],
                                ghost=ghost,
                                targetable=not ghost or bool(ghost_enabled),
                            )
                        )
                node = next_node
            except OSError, struct.error:
                break
    return out


def living(m):
    return m["hp"] > 0 and m["phase"] >= 0 and m.get("targetable", True)


def live_target_snapshot(game, state, target):
    try:
        raw = game.read(target["actor"], 0x1F4)
        vtable = struct.unpack_from("<I", raw)[0]
        ident, kind = struct.unpack_from("<HH", raw, 0x38)
        owner = struct.unpack_from("<I", raw, 0x64)[0]
        hp = struct.unpack_from("<i", raw, 0x1C4)[0]
        position = struct.unpack_from("<hh", raw, 0x6C)
        if (
            vtable - game.base not in MONSTER_VTABLES
            or ident != target["id"]
            or kind != 3
            or owner != state["root"]
            or hp <= 0
            or min(position) < 0
        ):
            return None
        ghost = bool(raw[0x180])
        if ghost and not game.read(state["actor"] + 0x33DC, 1)[0]:
            return None
        return dict(
            target,
            hp=hp,
            position=position,
            phase=struct.unpack_from("<i", raw, 0x1C)[0],
            ghost=ghost,
            targetable=True,
        )
    except OSError, struct.error:
        return None


def dead_target_snapshot(game, state, target):
    """Recover a verified death snapshot when the actor left the active hash."""
    try:
        raw = game.read(target["actor"], 0x1F4)
        vtable = struct.unpack_from("<I", raw)[0]
        ident, kind = struct.unpack_from("<HH", raw, 0x38)
        owner = struct.unpack_from("<I", raw, 0x64)[0]
        hp = struct.unpack_from("<i", raw, 0x1C4)[0]
        if (
            vtable - game.base not in MONSTER_VTABLES
            or ident != target["id"]
            or kind != 3
            or owner != state["root"]
            or hp != 0
        ):
            return None
        return dict(target, hp=0)
    except OSError, struct.error, AttributeError:
        return None
