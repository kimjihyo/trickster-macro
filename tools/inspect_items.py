"""Read-only diagnostic: find drill item objects and what references them.

Usage (administrator):  python tools/inspect_items.py [out.json]
Starts from the equipped drill (actor+0x42B4), then scans committed private
memory for objects with the same item vtable and the same item category,
and for 4-byte references to each match (inventory slot arrays, UI cells).
Only ReadProcessMemory is used.
"""

import ctypes as c
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trickster_helper.game.client import Game  # noqa: E402
from trickster_helper.paths import LOG_DIR  # noqa: E402
from trickster_helper.win32.api import MBI, k  # noqa: E402
from trickster_helper.win32.process import find_game  # noqa: E402

CHUNK = 1024 * 1024


def regions(game):
    address = 0
    region = MBI()
    while address < 0x100000000 and k.VirtualQueryEx(game.handle, address, c.byref(region), c.sizeof(region)):
        base = region.BaseAddress or 0
        size = region.RegionSize
        if not size:
            break
        if (
            region.State == 0x1000
            and region.Type == 0x20000
            and not region.Protect & 0x101
            and size <= 256 * CHUNK
        ):
            yield base, size
        address = base + size


def find_dwords(game, values):
    """Addresses (4-aligned) whose 32-bit value is in ``values``."""
    needles = {struct.pack("<I", v): v for v in values}
    hits = {v: [] for v in values}
    for base, size in regions(game):
        for start in range(base, base + size, CHUNK):
            try:
                data = game.read(start, min(CHUNK, base + size - start))
            except OSError:
                continue
            for needle, value in needles.items():
                offset = data.find(needle)
                while offset >= 0:
                    if (start + offset) % 4 == 0 and len(hits[value]) < 4096:
                        hits[value].append(start + offset)
                    offset = data.find(needle, offset + 1)
    return hits


def text(game, ptr, size=64):
    if not ptr:
        return ""
    try:
        return game.read(ptr, size).split(bytes(1), 1)[0].decode("cp949", "replace")
    except OSError:
        return "?"


def item_info(game, item):
    raw = game.read(item, 0x40)
    param = struct.unpack_from("<I", raw, 0x24)[0]
    info = dict(
        address=hex(item), vtable_rva=hex(struct.unpack_from("<I", raw)[0] - game.base), param=hex(param)
    )
    info["dwords"] = [hex(v) for v in struct.unpack_from("<16I", raw)]
    if param:
        p = game.read(param, 0x40)
        info["param_id"] = struct.unpack_from("<I", p)[0]
        info["category"] = struct.unpack_from("<i", p, 0xC)[0]
        info["param_dwords"] = [hex(v) for v in struct.unpack_from("<16I", p)]
        info["name_guess"] = [
            text(game, v) for v in struct.unpack_from("<16I", p) if 0x10000 < v < 0x7FFF0000
        ][:6]
    info["life_or_count"] = struct.unpack_from("<i", raw, 0x28)[0]
    return info


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else LOG_DIR / "items-inspect.json"
    _, pid = find_game()
    game = Game(pid)
    try:
        state = game.state()
        actor = state["actor"]
        equipped = game.pointer(actor + 0x42B4)
        report = dict(map=state["map_index"], equipped=hex(equipped), life=state.get("life"))
        if not equipped:
            report["error"] = "드릴이 장착되어 있지 않습니다."
        else:
            first = item_info(game, equipped)
            report["equipped_item"] = first
            vtable = game.pointer(equipped)
            candidates = find_dwords(game, [vtable])[vtable]
            drills = []
            for address in candidates:
                try:
                    info = item_info(game, address)
                except OSError, struct.error:
                    continue
                if info.get("category") == first.get("category"):
                    drills.append(info)
            report["same_category_items"] = drills
            refs = find_dwords(game, [int(d["address"], 16) for d in drills][:64])
            report["references"] = {
                hex(item): [
                    dict(at=hex(ref), near=[hex(v) for v in struct.unpack("<8I", game.read(ref - 16, 32))])
                    for ref in found[:12]
                ]
                for item, found in refs.items()
            }
            report["actor_offset_of_refs"] = {
                hex(item): [hex(ref - actor) for ref in found if 0 <= ref - actor < 0x10000]
                for item, found in refs.items()
            }
    finally:
        game.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
