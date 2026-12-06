"""Monsters in the client's actor table and live-target re-reads."""

import struct

MONSTER_VTABLES = {0x9DC354, 0x9DC6A4}  # Monster and NonResidentMonster primary vtables.


def scan_actor_table(game, root, label, visit):
    """Call ``visit(actor)`` for every actor in the client's actor hash table.

    The table at ``root+0x38`` is ``(buckets, mask)``; each bucket is a chain of
    ``(_, entry, next)`` nodes with the actor pointer at ``entry+8``. A read
    error ends only the current chain, a cycle or 2048 nodes end the walk.
    """
    table, mask = struct.unpack("<II", game.read(root + 0x38, 8))
    if not table or mask > 4095 or (mask + 1) & mask:
        raise RuntimeError(f"{label} 검증 실패")
    buckets = struct.unpack(f"<{mask + 1}I", game.read(table, (mask + 1) * 4))
    seen = set()
    for node in buckets:
        while node and node not in seen and len(seen) < 2048:
            seen.add(node)
            try:
                _, entry, node = struct.unpack("<III", game.read(node, 12))
                actor = game.pointer(entry + 8)
                if actor:
                    visit(actor)
            except OSError, struct.error:
                break


def checked_bounds(raw, default):
    """Actor hit box relative to its feet, or ``default`` when implausible."""
    bounds = struct.unpack_from("<4h", raw, 0x84)
    if -256 <= bounds[0] < bounds[2] <= 256 and -256 <= bounds[1] < bounds[3] <= 256:
        return bounds
    return default


def ghost_selectable(game, state):
    """Whether the player can currently see/select ghost actors."""
    return bool(game.read(state["actor"] + 0x33DC, 1)[0])


def monsters(game, state):
    out = []
    ghost_enabled = None

    def visit(actor):
        nonlocal ghost_enabled
        if game.pointer(actor) - game.base not in MONSTER_VTABLES:
            return
        raw = game.read(actor, 0x1F4)
        phase = struct.unpack_from("<i", raw, 0x1C)[0]
        ident, kind = struct.unpack_from("<HH", raw, 0x38)
        owner = struct.unpack_from("<I", raw, 0x64)[0]
        x, y = struct.unpack_from("<hh", raw, 0x6C)
        hp = struct.unpack_from("<i", raw, 0x1C4)[0]
        maximum = struct.unpack_from("<i", raw, 0x1F0)[0]
        ghost = bool(raw[0x180])
        if ghost and ghost_enabled is None:
            ghost_enabled = ghost_selectable(game, state)
        if (
            kind == 3
            and owner == state["root"]
            and ((x >= 0 and y >= 0) or hp <= 0)
            and 0 < maximum < 10000000
        ):
            out.append(
                dict(
                    actor=actor,
                    id=ident,
                    position=(x, y),
                    bounds=checked_bounds(raw, (-24, -64, 24, 8)),
                    hp=hp,
                    max_hp=maximum,
                    phase=phase,
                    template=struct.unpack_from("<H", raw, 0x1C0)[0],
                    ghost=ghost,
                    targetable=not ghost or bool(ghost_enabled),
                    # Live 2026-12-06: CP949 name at +0x3C, e.g. "코라퓨퓨", "코라퓨퓨 령".
                    name=raw[0x3C:0x64].split(bytes(1), 1)[0].decode("cp949", "replace").strip(),
                )
            )

    scan_actor_table(game, state["root"], "몬스터 테이블", visit)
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
