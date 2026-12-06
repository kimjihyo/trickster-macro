"""Replace a worn-out drill from the inventory, the way the player does it.

I key (open) → 드릴 tab → double-click the drill with the highest item level
→ I key (close). Every step is confirmed from memory before the next one; a
step that does not land in time ends the attempt, closes the inventory and
hands back to the ordinary "waiting for a new drill" pause.
"""

import struct

from trickster_helper.game.inventory import best_drill, grid_center, rows_to_show, slot_center, tab_point
from trickster_helper.logs import log

I_KEY = 0x49
WAIT_TEXT = "드릴 수명이 없어 교체 대기 중"


class DrillSwap:
    SETTLE = 0.15  # let the UI redraw after each input
    OPEN_TIMEOUT = 1.5
    TAB_RETRY = 0.6
    SCROLL_SETTLE = 0.3
    MAX_SCROLLS = 3
    EQUIP_TIMEOUT = 2.0
    CLOSE_TIMEOUT = 1.5
    RETRY_AFTER = 30.0
    NO_DRILL_RETRY = 600.0

    def __init__(self, engine):
        self.engine = engine
        self.stage = "idle"
        self.retry_at = 0
        self.failed_for = None
        self.message = WAIT_TEXT
        self.swaps = 0
        self.last = None

    @property
    def active(self):
        return self.stage != "idle"

    def reset(self):
        self.stage = "idle"

    def start(self, state, now):
        """Begin a swap for the empty drill; False when none should be tried now."""
        if self.active:
            return True
        old = state.get("equipped_drill")
        if old == self.failed_for and now < self.retry_at:
            return False
        e = self.engine
        e.mouse.button(False)
        e.controller.held = False
        e.pending = None
        self.old = old
        self.stage = "open"
        self.key_sent = False
        self.tab_clicks = 0
        self.equip_clicks = 0
        self.scrolls = 0
        self.target = None
        self.next_at = now
        self.deadline = now + self.OPEN_TIMEOUT
        self.message = WAIT_TEXT
        e.notify("드릴 수명 소진 · 인벤토리에서 새 드릴로 교체 중")
        e.trace("drill_swap", stage="start", old=old)
        self.tick(state, now)
        return True

    def tick(self, state, now):
        e = self.engine
        try:
            inv = e.game.inventory(state["root"])
        except (OSError, ValueError, RuntimeError, struct.error) as exc:
            self.finish(now, f"인벤토리 읽기 실패 · {exc}")
            return
        if now < self.next_at:
            return
        if self.stage in ("tab", "pick", "equip") and not inv["open"]:
            # Closed under us (player, or the game): grid positions are gone.
            self.fail(now, "인벤토리가 닫혔습니다")
            self.finish(now, self.reason)
            return
        getattr(self, "stage_" + self.stage)(state, inv, now)

    def act(self, now):
        self.next_at = now + self.SETTLE

    def stage_open(self, state, inv, now):
        if inv["open"]:
            self.stage = "tab"
            self.stage_tab(state, inv, now)
        elif not self.key_sent:
            self.engine.mouse.tap_key(I_KEY)
            self.key_sent = True
            self.act(now)
        elif now >= self.deadline:
            self.finish(now, "인벤토리가 열리지 않았습니다")

    def stage_tab(self, state, inv, now):
        slots = inv["slots"]
        if slots and all(s["kind"] == "drill" for s in slots):
            self.stage = "pick"
            self.stage_pick(state, inv, now)
            return
        if self.tab_clicks and now < self.deadline:
            return
        if self.tab_clicks >= 2:
            if slots:
                self.fail(now, "드릴 탭으로 바뀌지 않았습니다")
            else:
                self.fail(now, "인벤토리에 교체할 드릴이 없습니다", no_drill=True)
            return
        if not self.click(tab_point(inv), inv, state, now):
            return
        self.tab_clicks += 1
        self.deadline = now + self.TAB_RETRY

    def stage_pick(self, state, inv, now):
        best = best_drill(inv["slots"])
        if best is None:
            self.fail(now, "인벤토리에 교체할 드릴이 없습니다(내구도 남은 드릴 없음)", no_drill=True)
            return
        self.target = best
        notches = rows_to_show(inv, best["index"])
        if notches:
            # Below (or above) the visible rows: wheel it into view, then re-read.
            if self.scrolls >= self.MAX_SCROLLS:
                self.fail(now, "인벤토리를 스크롤해도 드릴이 보이지 않습니다")
                return
            if not self.engine.mouse.wheel_ui(grid_center(inv), inv["rect"], state, notches):
                self.fail(now, "인벤토리 스크롤이 거부되었습니다")
                return
            self.scrolls += 1
            self.next_at = now + self.SCROLL_SETTLE
            return
        self.engine.trace(
            "drill_swap",
            stage="pick",
            id=best["id"],
            name=best.get("name", ""),
            level=best["level"],
            life=best["life"],
            index=best["index"],
        )
        if not self.click(slot_center(inv, best["index"]), inv, state, now, double=True):
            return
        self.equip_clicks += 1
        self.stage = "equip"
        self.deadline = now + self.EQUIP_TIMEOUT

    def stage_equip(self, state, inv, now):
        equipped = state.get("equipped_drill")
        if equipped and equipped != self.old and (state.get("life") or 0) > 0:
            self.swaps += 1
            name = self.target.get("name") or "이름을 읽지 못한 드릴"
            self.last = dict(
                id=self.target["id"], name=name, level=self.target["level"], life=state.get("life")
            )
            log.info("드릴 교체 완료: %s, 레벨 %s, 내구도 %s", name, self.target["level"], state["life"])
            self.engine.trace("drill_swap", stage="equipped", new=equipped, life=state.get("life"))
            self.begin_close(now, None)
            self.stage_close(state, inv, now)
        elif now >= self.deadline:
            if self.equip_clicks < 2 and inv["open"]:
                self.stage = "pick"
                self.stage_pick(state, inv, now)
            else:
                self.fail(now, "새 드릴 장착이 확인되지 않았습니다")

    def begin_close(self, now, reason):
        self.stage = "close"
        self.reason = reason
        self.key_sent = False
        self.deadline = now + self.CLOSE_TIMEOUT

    def stage_close(self, state, inv, now):
        if not inv["open"]:
            self.finish(now, self.reason)
        elif not self.key_sent:
            self.engine.mouse.tap_key(I_KEY)
            self.key_sent = True
            self.act(now)
        elif now >= self.deadline:
            self.finish(now, self.reason or "인벤토리가 닫히지 않았습니다")

    def click(self, point, inv, state, now, *, double=False):
        if not self.engine.mouse.click_ui(point, inv["rect"], state, double=double):
            self.fail(now, "인벤토리 클릭이 거부되었습니다")
            return False
        self.act(now)
        return True

    def fail(self, now, reason, *, no_drill=False):
        self.failed_for = self.old
        self.retry_at = now + (self.NO_DRILL_RETRY if no_drill else self.RETRY_AFTER)
        self.begin_close(now, reason)

    def finish(self, now, reason):
        e = self.engine
        self.stage = "idle"
        if reason is None:
            self.failed_for = None
            e.notify("새 드릴 장착 확인 · 드릴 순회 재개")
            return
        # Every failure waits (fail() may already have set a longer wait).
        self.failed_for = self.old
        self.retry_at = max(self.retry_at, now + self.RETRY_AFTER)
        self.message = f"{WAIT_TEXT} · {reason}"
        log.warning("드릴 자동 교체 실패: %s", reason)
        e.trace("drill_swap", stage="failed", reason=reason)
        e.wait_or_pause(self.message)
