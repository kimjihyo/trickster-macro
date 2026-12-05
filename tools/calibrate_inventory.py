"""Find the inventory window in UI memory by toggling it once with the I key.

Usage (administrator, game in the foreground):
    python tools/calibrate_inventory.py [out.json]

Snapshots the UI manager (root+0x570) and every object it points to, taps I
(open), snapshots again, taps I (close) and snapshots a third time. Fields
that differ open vs. both closed snapshots are reported. The only input sent
is the two I key taps; nothing is written to game memory.
"""

import json
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trickster_helper.game.client import Game  # noqa: E402
from trickster_helper.paths import LOG_DIR  # noqa: E402
from trickster_helper.win32.input import Mouse  # noqa: E402
from trickster_helper.win32.process import find_game  # noqa: E402

MANAGER_SPAN = 0x2400
OBJECT_SPAN = 0x600
I_KEY = 0x49


def snapshot(game, manager):
    table = game.read(manager, MANAGER_SPAN)
    objects = {}
    for offset in range(0, MANAGER_SPAN, 4):
        ptr = struct.unpack_from("<I", table, offset)[0]
        if 0x10000 < ptr < 0xFFFF0000 and ptr not in objects:
            try:
                data = game.read(ptr, OBJECT_SPAN)
                vtable = struct.unpack_from("<I", data)[0]
                if game.base <= vtable < game.base + 0x1959000:
                    objects[ptr] = (offset, data)
            except OSError:
                continue
    return table, objects


def diff_ints(a, b, c=None):
    """Offsets where a != b (and, if given, b != c and a == c)."""
    out = []
    for offset in range(0, min(len(a), len(b)) - 3, 4):
        va, vb = struct.unpack_from("<i", a, offset)[0], struct.unpack_from("<i", b, offset)[0]
        if va == vb:
            continue
        if c is not None and struct.unpack_from("<i", c, offset)[0] != va:
            continue
        out.append((hex(offset), va, vb))
    return out


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else LOG_DIR / "inventory-calibration.json"
    hwnd, pid = find_game()
    game = Game(pid)
    mouse = Mouse(hwnd)
    report = {}
    try:
        if not mouse.foreground():
            report["error"] = "게임 창이 전경이 아니어서 I 키를 보내지 않았습니다."
        else:
            state = game.state()
            manager = game.pointer(state["root"] + 0x570)
            report.update(map=state["map_index"], manager=hex(manager), render=state["render"])
            closed_table, closed = snapshot(game, manager)
            mouse.tap_key(I_KEY)
            time.sleep(0.8)
            open_table, opened = snapshot(game, manager)
            mouse.tap_key(I_KEY)
            time.sleep(0.8)
            again_table, again = snapshot(game, manager)
            report["manager_changes"] = diff_ints(closed_table, open_table, again_table)
            report["new_objects_when_open"] = [
                dict(
                    at=hex(offset),
                    ptr=hex(ptr),
                    vtable_rva=hex(struct.unpack_from("<I", data)[0] - game.base),
                )
                for ptr, (offset, data) in opened.items()
                if ptr not in closed
            ]
            changed = []
            for ptr, (offset, data) in opened.items():
                if ptr in closed and ptr in again:
                    fields = diff_ints(closed[ptr][1], data, again[ptr][1])
                    if fields:
                        changed.append(
                            dict(
                                manager_offset=hex(offset),
                                ptr=hex(ptr),
                                vtable_rva=hex(struct.unpack_from("<I", data)[0] - game.base),
                                fields=fields[:40],
                            )
                        )
            report["objects_toggled"] = changed
    finally:
        game.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
