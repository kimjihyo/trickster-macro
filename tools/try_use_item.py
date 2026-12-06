"""Live check of inventory clicks: use a consumable from the 사용 tab.

Usage (administrator):
    python tools/try_use_item.py --name "500 겔더 쿠폰" --count 5
Shows a prompt; click the game window and keep hands off. Then: I key (open
inventory, unless already open) → 사용 tab click → double-click the named
item ``--count`` times, each confirmed by its stack count dropping in memory
→ I key (close, if this tool opened it). Stops at the first use that does not
land and saves a capture. Memory is only read.
Result: %LOCALAPPDATA%/TricksterHelper/logs/try-use-item.json (+ .png)
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from calibrate_inventory import screenshot  # noqa: E402

from trickster_helper.drill.swap import I_KEY  # noqa: E402
from trickster_helper.game.client import Game  # noqa: E402
from trickster_helper.game.inventory import USE_TAB, slot_center, tab_point  # noqa: E402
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


def key(name):
    return "".join(name.split())


def matching(inv, name):
    return [s for s in inv["slots"] if key(s.get("name", "")) == key(name)]


def total(game, root, name):
    inv = game.inventory(root)
    return sum(s["life"] for s in matching(inv, name)) if inv["open"] else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="500 겔더 쿠폰")
    ap.add_argument("--count", type=int, default=5)
    args = ap.parse_args()
    u.SetProcessDPIAware()
    hwnd, pid = find_game()
    game = Game(pid)
    mouse = Mouse(hwnd)
    out = LOG_DIR / "try-use-item.json"
    report = dict(name=args.name, count=args.count, uses=[])
    try:
        u.MessageBoxW(
            None,
            f"아이템 사용 확인: {args.name} {args.count}개\n\n"
            "확인을 누른 뒤 게임 창을 클릭하고 몇 초간 손을 떼 주세요.\n"
            "인벤토리를 열고 사용 탭에서 그 아이템을 더블클릭합니다.",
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
        inv = game.inventory(root)
        report["rect"] = inv["rect"]
        report["tab_point"] = tab_point(inv, USE_TAB)
        report["tab_click"] = mouse.click_ui(tab_point(inv, USE_TAB), inv["rect"], state)
        time.sleep(0.4)
        inv = game.inventory(root)
        report["slots"] = [
            {k: s[k] for k in ("index", "id", "name", "kind", "life", "category", "visible")}
            for s in inv["slots"]
        ]
        report["kinds"] = sorted({s["kind"] for s in inv["slots"]})
        report["before"] = screenshot(mouse, state, out.with_suffix(".before.png"))
        for n in range(args.count):
            inv = game.inventory(root)
            slots = [s for s in matching(inv, args.name) if s["visible"]]
            if not slots:
                report["stopped"] = "보이는 칸에서 아이템을 찾지 못했습니다"
                break
            slot = slots[0]
            have = sum(s["life"] for s in matching(inv, args.name))
            point = slot_center(inv, slot["index"])
            clicked = mouse.click_ui(point, inv["rect"], state, double=True)
            used = clicked and wait(lambda h=have: (total(game, root, args.name) or 0) < h, 2.0)
            report["uses"].append(
                dict(
                    n=n + 1,
                    index=slot["index"],
                    point=point,
                    before=have,
                    clicked=clicked,
                    used=used,
                    after=total(game, root, args.name),
                    refusal=None if clicked else mouse.last_refusal,
                )
            )
            if not used:
                report["stopped"] = "사용이 확인되지 않았습니다"
                report["failure"] = screenshot(mouse, game.state(), out.with_suffix(".failure.png"))
                break
            time.sleep(0.25)
        report["after"] = screenshot(mouse, game.state(), out.with_suffix(".after.png"))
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
    print(json.dumps({k: v for k, v in report.items() if k != "slots"}, ensure_ascii=False, default=repr))


if __name__ == "__main__":
    main()
