"""Live check of the drill-swap steps without needing an empty drill.

Usage (administrator):  python tools/try_drill_swap.py [--equip]
Shows a prompt; click the game window and keep hands off. Then: I key (open
inventory, unless already open) → 드릴 tab click → reports the drill the
helper would pick → I key (close). With ``--equip`` it also double-clicks
that drill, which really swaps your equipped drill. Memory is only read.
Result: %LOCALAPPDATA%/TricksterHelper/logs/try-drill-swap.json
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trickster_helper.drill.swap import I_KEY  # noqa: E402
from trickster_helper.game.client import Game  # noqa: E402
from trickster_helper.game.inventory import best_drill, slot_center, tab_point  # noqa: E402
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


def main():
    u.SetProcessDPIAware()
    hwnd, pid = find_game()
    game = Game(pid)
    mouse = Mouse(hwnd)
    out = LOG_DIR / "try-drill-swap.json"
    report = dict(equip="--equip" in sys.argv)
    try:
        u.MessageBoxW(
            None,
            "드릴 교체 단계 확인\n\n확인을 누른 뒤 게임 창을 클릭하고 몇 초간 손을 떼 주세요.\n"
            "인벤토리를 열고 드릴 탭을 누른 뒤 닫습니다."
            + ("\n(--equip: 고른 드릴을 실제로 장착합니다)" if report["equip"] else ""),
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
        report["tab_point"] = tab_point(inv)
        report["tab_click"] = mouse.click_ui(tab_point(inv), inv["rect"], state)
        time.sleep(0.4)
        inv = game.inventory(root)
        report["slots"] = inv["slots"]
        report["all_drills"] = bool(inv["slots"]) and all(s["kind"] == "drill" for s in inv["slots"])
        best = best_drill(inv["slots"])
        report["best"] = best
        if best:
            report["best_point"] = slot_center(inv, best["index"])
        if report["equip"] and best:
            before = state["equipped_drill"]
            mouse.click_ui(slot_center(inv, best["index"]), inv["rect"], state, double=True)
            report["equipped_changed"] = wait(lambda: game.state()["equipped_drill"] != before, 2.0)
        time.sleep(0.2)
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
