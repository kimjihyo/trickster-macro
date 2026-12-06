"""Live research: how the inventory scrolls (read-only memory, ordinary input).

Usage (administrator):  python tools/probe_inventory_scroll.py
Shows a prompt; click the game window and keep hands off. Opens the
inventory, counts every tab, then on the first tab with more items than
visible cells scrolls the grid with the mouse wheel and records which grid
fields and slot indexes change. Scrolls back and restores the 사용 tab.
Result: %LOCALAPPDATA%/TricksterHelper/logs/probe-inventory-scroll.json (+ .png)
"""

import json
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from calibrate_inventory import screenshot  # noqa: E402

from trickster_helper.drill.swap import I_KEY  # noqa: E402
from trickster_helper.game.client import Game  # noqa: E402
from trickster_helper.game.inventory import TABS, USE_TAB, find_grid, tab_point  # noqa: E402
from trickster_helper.paths import LOG_DIR  # noqa: E402
from trickster_helper.win32.api import u  # noqa: E402
from trickster_helper.win32.input import Mouse  # noqa: E402
from trickster_helper.win32.process import find_game  # noqa: E402


def wait(predicate, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def window_of(game, root):
    holder = game.pointer(game.pointer(root + 0x570) + 0x1BFC)
    return game.pointer(holder + 0x4C8)


def dump(game, root, inv):
    window = window_of(game, root)
    grid = find_grid(game, window)
    return dict(
        grid=grid,
        grid_raw=game.read(grid, 0x400).hex(),
        window_raw=game.read(window, 0x200).hex(),
        indexes=[s["index"] for s in inv["slots"]],
        names=[s["name"] for s in inv["slots"]],
    )


def diff(a, b):
    out = {}
    for key in ("grid_raw", "window_raw"):
        x, y = bytes.fromhex(a[key]), bytes.fromhex(b[key])
        out[key] = {
            hex(o): [struct.unpack_from("<i", x, o)[0], struct.unpack_from("<i", y, o)[0]]
            for o in range(0, len(x), 4)
            if x[o : o + 4] != y[o : o + 4]
        }
    return out


def main():
    u.SetProcessDPIAware()
    hwnd, pid = find_game()
    game = Game(pid)
    mouse = Mouse(hwnd)
    out = LOG_DIR / "probe-inventory-scroll.json"
    report = dict(tabs={})
    try:
        u.MessageBoxW(
            None,
            "인벤토리 스크롤 조사\n\n확인을 누른 뒤 게임 창을 클릭하고 10초쯤 손을 떼 주세요.\n"
            "인벤토리 탭을 하나씩 누르고, 아이템이 많은 탭에서 휠을 굴려 봅니다.",
            "Trickster 도우미 조사",
            0x40040,
        )
        if not wait(mouse.foreground, 90):
            raise RuntimeError("90초 안에 게임 창이 앞으로 오지 않았습니다.")
        time.sleep(1.0)
        state = game.state()
        root = state["root"]
        inv = game.inventory(root)
        report["was_open"] = inv["open"]
        if not inv["open"]:
            mouse.tap_key(I_KEY)
            report["opened"] = wait(lambda: game.inventory(root)["open"], 1.5)
            time.sleep(0.2)
        overflow = None
        for name, tab in TABS.items():
            inv = game.inventory(root)
            mouse.click_ui(tab_point(inv, tab), inv["rect"], state)
            time.sleep(0.45)
            inv = game.inventory(root)
            _, _, columns, rows, _ = inv["grid"]
            top = max((s["index"] for s in inv["slots"]), default=-1)
            report["tabs"][name] = dict(
                count=len(inv["slots"]), max_index=top, visible=columns * rows, total_rows=inv["total_rows"]
            )
            if overflow is None and top >= columns * rows:
                overflow = name
        report["overflow_tab"] = overflow
        if overflow:
            inv = game.inventory(root)
            mouse.click_ui(tab_point(inv, TABS[overflow]), inv["rect"], state)
            time.sleep(0.45)
            inv = game.inventory(root)
            x, y, _, _ = inv["rect"]
            gx, gy, columns, rows, cell = inv["grid"]
            center = (x + gx + columns * cell // 2, y + gy + rows * cell // 2)
            steps = [dict(label="start", **dump(game, root, inv))]
            screenshot(mouse, state, out.with_suffix(".start.png"))
            for label, notches in (("down1", 1), ("down2", 1), ("down5", 3), ("back", -5)):
                mouse.wheel_ui(center, inv["rect"], state, notches)
                time.sleep(0.45)
                inv = game.inventory(root)
                steps.append(dict(label=label, **dump(game, root, inv)))
                if label == "down1":
                    screenshot(mouse, state, out.with_suffix(".down1.png"))
            report["steps"] = [dict(label=s["label"], indexes=s["indexes"], names=s["names"]) for s in steps]
            report["diffs"] = {
                f"{a['label']}->{b['label']}": diff(a, b) for a, b in zip(steps, steps[1:], strict=False)
            }
        inv = game.inventory(root)
        mouse.click_ui(tab_point(inv, USE_TAB), inv["rect"], state)
        time.sleep(0.2)
        if not report["was_open"]:
            mouse.tap_key(I_KEY)
            report["closed"] = wait(lambda: not game.inventory(root)["open"], 1.5)
    except Exception:
        import traceback

        report["exception"] = traceback.format_exc()
    finally:
        game.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=repr), encoding="utf-8")
    print(json.dumps({k: report.get(k) for k in ("tabs", "overflow_tab", "exception")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
