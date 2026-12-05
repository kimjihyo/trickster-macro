"""Read-only diagnostic: terrain layers and every actor near the player.

Usage (administrator):  python tools/inspect_world.py [radius_px] [out.json]
Writes a JSON report (default: %LOCALAPPDATA%/TricksterHelper/logs/world-inspect.json).
Nothing is written to the game; only ReadProcessMemory is used.
"""

import json
import math
import struct
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trickster_helper.game.actors import scan_actor_table  # noqa: E402
from trickster_helper.game.client import Game  # noqa: E402
from trickster_helper.paths import LOG_DIR  # noqa: E402
from trickster_helper.win32.process import find_game  # noqa: E402


def terrain_layers(game, state):
    header = game.read(state["world"] + 0x18C4, 20)
    table, last, count, capacity = struct.unpack_from("<4I", header, 4)
    layers = []
    entries = game.read(table, (last + 1) * 16)
    for i in range(last + 1):
        ptr, _, _, valid = struct.unpack_from("<4I", entries, i * 16)
        if not valid & 255:
            continue
        vtable, kind, grid, sx, sy, width, height = struct.unpack("<7I", game.read(ptr, 28))
        layer = dict(index=i, ptr=ptr, vtable_rva=vtable - game.base, kind=kind, sx=sx, sy=sy, width=width, height=height)
        if 0 < width <= 4096 and 0 < height <= 4096 and grid:
            try:
                cells = game.read(grid, width * height)
                layer["values"] = dict(Counter(cells).most_common(12))
                px, py = state["position"]
                if sx and sy:
                    tx, ty = px // sx, py // sy
                    window = []
                    for y in range(ty - 6, ty + 7):
                        row = ""
                        for x in range(tx - 12, tx + 13):
                            if 0 <= x < width and 0 <= y < height:
                                v = cells[y * width + x]
                                row += "@" if (x, y) == (tx, ty) else (".0123456789abcdef"[v + 1] if v < 16 else "#")
                            else:
                                row += " "
                        window.append(row)
                    layer["around_player"] = window
            except OSError as exc:
                layer["error"] = str(exc)
        layers.append(layer)
    return dict(count=count, capacity=capacity, layers=layers)


_CLASS_NAMES = {}


def class_name(game, vtable, cache=_CLASS_NAMES):
    """MSVC x86 RTTI: vtable[-1] -> CompleteObjectLocator -> TypeDescriptor name."""
    if vtable not in cache:
        try:
            locator = game.pointer(vtable - 4)
            descriptor = game.pointer(locator + 0xC)
            cache[vtable] = game.read(descriptor + 8, 96).split(bytes(1), 1)[0].decode("ascii", "replace")
        except OSError, struct.error:
            cache[vtable] = "?"
    return cache[vtable]


def rtti_names(game, needle):
    """Class names in the client image that contain ``needle`` (case-insensitive)."""
    import re

    pattern = re.compile(rb"\.\?AV[A-Za-z0-9_@]*" + re.escape(needle.encode()) + rb"[A-Za-z0-9_@]*@@", re.I)
    found = set()
    for start in range(game.base, game.base + 0x1959000, 0x100000):
        try:
            chunk = game.read(start, 0x100040)
        except OSError:
            continue
        found.update(m.group().decode() for m in pattern.finditer(chunk))
    return sorted(found)


def collision_grid(game, state):
    """The walkable layer as hex, so routing can be replayed offline."""
    terrain = game.terrain(state)
    return dict(width=terrain.width, height=terrain.height, cells=bytes(terrain.cells).hex())


def actors_near(game, state, radius):
    out = []
    px, py = state["position"]

    def visit(actor):
        raw = game.read(actor, 0x224)
        vtable = struct.unpack_from("<I", raw)[0]
        x, y = struct.unpack_from("<hh", raw, 0x6C)
        if radius and math.hypot(x - px, y - py) > radius:
            return
        out.append(
            dict(
                actor=actor,
                vtable_rva=hex(vtable - game.base),
                cls=class_name(game, vtable),
                kind=struct.unpack_from("<H", raw, 0x3A)[0],
                ident=struct.unpack_from("<H", raw, 0x38)[0],
                owner_is_root=struct.unpack_from("<I", raw, 0x64)[0] == state["root"],
                phase=struct.unpack_from("<i", raw, 0x1C)[0],
                position=(x, y),
                distance=round(math.hypot(x - px, y - py)),
                bounds=struct.unpack_from("<4h", raw, 0x84),
                ghost=raw[0x180],
                hidden=raw[0x184],
                hp=struct.unpack_from("<i", raw, 0x1C4)[0],
                template=struct.unpack_from("<H", raw, 0x1C0)[0],
            )
        )

    scan_actor_table(game, state["root"], "액터 테이블", visit)
    return sorted(out, key=lambda a: a["distance"])


def main():
    radius = int(sys.argv[1]) if len(sys.argv) > 1 else 600
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else LOG_DIR / "world-inspect.json"
    _, pid = find_game()
    game = Game(pid)
    try:
        state = game.state()
        actors = actors_near(game, state, radius)
        report = dict(
            map_index=state["map_index"],
            position=state["position"],
            camera=state["camera"],
            terrain=terrain_layers(game, state),
            portals=game.portal_regions(state),
            collision=collision_grid(game, state),
            actor_kinds=Counter(f"{a['cls']} {a['vtable_rva']} kind={a['kind']}" for a in actors).most_common(),
            npc_classes=rtti_names(game, "npc"),
            actors=actors,
        )
    finally:
        game.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
