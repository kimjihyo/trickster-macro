"""Find the inventory window in UI memory by toggling it once with the I key.

Usage (administrator, game in the foreground):
    python tools/calibrate_inventory.py [out.json] [--prompt]

Shows a prompt, waits (up to 90 s) for the game window to be in front,
then snapshots the UI manager (root+0x570) and every object it points to,
taps I (open), snapshots again and saves a screenshot of the game window,
taps I (close) and snapshots a third time. Fields that differ open vs. both
closed snapshots are reported. The only input sent is the two I key taps;
nothing is written to game memory. The screenshot stays in the local log
folder (inventory-open.png) for working out the window layout.
"""

import json
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trickster_helper.game.client import Game  # noqa: E402
from trickster_helper.paths import LOG_DIR  # noqa: E402
from trickster_helper.win32.api import u  # noqa: E402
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


def screenshot(mouse, state, path):
    """Save the game's client area (as shown on screen, Magpie-scaled or not)."""
    from PIL import ImageGrab

    rw, rh = state["render"]
    left, top = mouse.screen_point((state["camera"][0], state["camera"][1]), state)
    right, bottom = mouse.screen_point((state["camera"][0] + rw, state["camera"][1] + rh), state)
    ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True).save(path)
    return dict(path=str(path), screen=(left, top, right, bottom), render=(rw, rh))


def dump_object(game, ptr, size, depth):
    """Signed 32-bit fields (and 16-bit pairs) of a UI object plus its child objects."""
    data = game.read(ptr, size)
    ints = {hex(o): struct.unpack_from("<i", data, o)[0] for o in range(0, size, 4)}
    shorts = {hex(o): struct.unpack_from("<hh", data, o) for o in range(0, size, 4)}
    out = dict(
        ptr=hex(ptr), vtable_rva=hex(struct.unpack_from("<I", data)[0] - game.base), ints=ints, shorts=shorts
    )
    if depth:
        children = {}
        for o in range(4, size, 4):
            child = struct.unpack_from("<I", data, o)[0]
            if 0x10000 < child < 0xFFFF0000 and child != ptr:
                try:
                    vt = game.pointer(child)
                except OSError:
                    continue
                if game.base <= vt < game.base + 0x1959000 and len(children) < 48:
                    children[hex(o)] = dump_object(game, child, 0x100, depth - 1)
        out["children"] = children
    return out


ITEM_VTABLE_RVA = 0x9CB56C  # vtable of the equipped drill item object


def item_summary(game, item):
    raw = game.read(item, 0x40)
    param = struct.unpack_from("<I", raw, 0x24)[0]
    p = game.read(param, 0x100) if param else b""
    name_ptrs = [v for v in struct.unpack_from("<64I", p) if 0x10000 < v < 0xFFFF0000][:2] if p else []
    names = []
    for v in name_ptrs:
        try:
            names.append(game.read(v, 48).split(bytes(1), 1)[0].decode("cp949", "replace"))
        except OSError:
            names.append("?")
    return dict(
        item=hex(item),
        param_id=struct.unpack_from("<I", p)[0] if p else None,
        category=struct.unpack_from("<i", p, 0xC)[0] if p else None,
        life_or_count=struct.unpack_from("<i", raw, 0x28)[0],
        item_ints=list(struct.unpack_from("<16i", raw)),
        param_ints=list(struct.unpack_from("<64i", p)) if p else [],
        names=names,
    )


def find_items(game, root, state, depth=3, span=0x800):
    """Paths (offset chains) from the inventory window to item objects."""
    item_vtable = game.base + ITEM_VTABLE_RVA
    found = []
    seen = set()

    def walk(ptr, path, level):
        if ptr in seen or len(found) >= 200:
            return
        seen.add(ptr)
        try:
            data = game.read(ptr, span if level == 0 else 0x400)
        except OSError:
            return
        for o in range(0, len(data) - 3, 4):
            child = struct.unpack_from("<I", data, o)[0]
            if not 0x10000 < child < 0xFFFF0000 or child == ptr:
                continue
            try:
                vt = game.pointer(child)
            except OSError:
                continue
            route = path + [hex(o)]
            if vt == item_vtable:
                found.append(dict(path=route, **item_summary(game, child)))
            elif level < depth and game.base <= vt < game.base + 0x1959000:
                walk(child, route, level + 1)
            elif level < depth and 0x10000 < vt < 0xFFFF0000:
                # pointer to an array of object pointers
                try:
                    first = game.pointer(vt)
                except OSError:
                    continue
                if first == item_vtable:
                    found.append(dict(path=route + ["*"], **item_summary(game, vt)))

    walk(root, [], 0)
    equipped = game.pointer(state["actor"] + 0x42B4)
    return dict(equipped=item_summary(game, equipped) if equipped else None, found=found)


def focus_game(mouse, hwnd):
    """Bring the game (or its Magpie window) to the front with the user's consent."""
    target = mouse.scaled_window() or hwnd
    u.ShowWindow(target, 9)  # SW_RESTORE
    u.SetForegroundWindow(target)


def wait_for_game(mouse, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if mouse.foreground():
            time.sleep(1.0)  # let the click that focused the game settle
            return mouse.foreground()
        time.sleep(0.2)
    return False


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
    u.SetProcessDPIAware()  # screen coordinates in physical pixels, like the helper
    hwnd, pid = find_game()
    game = Game(pid)
    mouse = Mouse(hwnd)
    report = {}
    try:
        if "--prompt" in sys.argv:
            u.MessageBoxW(
                None,
                "인벤토리 위치 조사\n\n확인을 누른 뒤 게임 창을 클릭하고 몇 초간 손을 떼 주세요.\n"
                "I 키로 인벤토리를 잠깐 열었다 닫고 화면을 저장합니다.",
                "Trickster 도우미 조사",
                0x40040,
            )
        else:
            focus_game(mouse, hwnd)
        if not wait_for_game(mouse, 90 if "--prompt" in sys.argv else 3):
            report["error"] = "90초 안에 게임 창이 앞으로 오지 않아 I 키를 보내지 않았습니다."
        else:
            state = game.state()
            manager = game.pointer(state["root"] + 0x570)
            report.update(map=state["map_index"], manager=hex(manager), render=state["render"])
            closed_table, closed = snapshot(game, manager)
            mouse.tap_key(I_KEY)
            time.sleep(0.8)
            open_table, opened = snapshot(game, manager)
            window = struct.unpack_from("<I", open_table, 0x41C)[0]
            if window:
                report["inventory_window"] = dump_object(game, window, 0x800, depth=1)
                report["item_paths"] = find_items(game, window, state)
            try:
                report["screenshot"] = screenshot(mouse, game.state(), out.with_name("inventory-open.png"))
            except Exception as exc:  # diagnostics only: keep the memory diff
                report["screenshot_error"] = str(exc)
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
    except Exception:
        import traceback

        report["exception"] = traceback.format_exc()
    finally:
        game.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=repr), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
