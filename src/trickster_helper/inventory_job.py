"""Inventory requests from the app or MCP: list a tab, or use an item N times.

Runs inside the engine loop like the drill swap, one step per tick, and
pauses hunting/drilling while it works (the activity resumes afterwards):
I key (open, unless open) → tab click → find the item by name (spaces
ignored) → wheel it into view → double-click → confirm the stack shrank in
memory → repeat → I key (close, if this job opened it). Memory is only read.

``status`` is a plain dict the daemon serves as ``GET /jobs/<id>``.
"""

import ctypes
import struct
import time

from trickster_helper.game.inventory import (
    TABS,
    grid_center,
    named,
    quantities,
    rows_to_show,
    similar_names,
    slot_center,
    tab_point,
)
from trickster_helper.logs import log

I_KEY = 0x49
TAB_KINDS = {"use": "use", "drill": "drill"}  # tabs whose items can be told apart by kind
MAX_USES = 100


def double_click_seconds():
    try:
        return ctypes.windll.user32.GetDoubleClickTime() / 1000
    except AttributeError, OSError:
        return 0.5


def stacks(slots):
    return {s["index"]: (s["id"], s["life"]) for s in slots}


class InventoryJob:
    SETTLE = 0.15
    OPEN_TIMEOUT = 1.5
    TAB_SETTLE = 0.45
    TAB_TRIES = 2
    SCROLL_SETTLE = 0.3
    MAX_SCROLLS = 4
    USE_TIMEOUT = 1.2  # per double-click; a stack that does not shrink is retried
    USE_TRIES = 3
    # Live 2026-12-06: double-clicks 0.3 s apart were partly taken as single
    # clicks. A single click picks the item up onto the cursor, so the stack
    # vanished from the grid (read as "all used") and the next click moved or
    # used another item (a return wing teleported the character). Keep each
    # double-click clear of the previous one by more than the double-click time.
    USE_GAP = max(0.6, double_click_seconds() + 0.15)
    # A read that does not fit "target -1, everything else unchanged" must
    # hold this long before it counts (the list can be mid-update).
    ANOMALY_HOLD = 0.3
    CLOSE_TIMEOUT = 1.5

    def __init__(self, engine, job_id, kind, *, tab="use", name=None, count=0):
        if tab not in TABS:
            raise ValueError(f"알 수 없는 인벤토리 탭: {tab}")
        self.engine = engine
        self.kind = kind
        self.tab = tab
        self.name = name
        self.count = count
        self.stage = "open"
        self.opened_here = False
        self.key_sent = False
        self.tab_clicks = 0
        self.scrolls = 0
        self.pending = None  # after a double-click: slot, point, stacks before, deadline, tries
        self.anomaly_since = None
        self.missing_since = None
        self.last_use_at = -1e9
        self.ran_out = False
        self.place = None
        self.next_at = 0
        self.deadline = 0
        self.status = dict(
            id=job_id,
            kind=kind,
            tab=tab,
            name=name,
            requested=count,
            state="running",
            stage="인벤토리 여는 중",
            used=0,
            started=time.time(),
        )

    @property
    def active(self):
        return self.status["state"] == "running"

    def start(self, state, now):
        e = self.engine
        e.mouse.button(False)
        e.controller.held = False
        self.place = (state.get("world"), state.get("map_index"))
        self.deadline = now + self.OPEN_TIMEOUT
        e.trace("inventory_job", stage="start", **{k: self.status[k] for k in ("id", "kind", "tab", "name")})

    def cancel(self, reason):
        if self.active:
            self.begin_close(time.monotonic(), reason)

    def tick(self, state, now):
        try:
            inv = self.engine.game.inventory(state["root"])
        except (OSError, ValueError, RuntimeError, struct.error) as exc:
            self.status["failed"] = True
            self.finish(f"인벤토리 읽기 실패 · {exc}")
            return
        if self.place and (state.get("world"), state.get("map_index")) != self.place:
            # Nothing in a use job moves the character to another map: some
            # other item (a return wing) was used. Stop before clicking more.
            self.status["failed"] = True
            self.finish("맵이 바뀌어 중단했습니다 (다른 아이템이 사용됐을 수 있습니다)")
            return
        if self.stage in ("tab", "work") and not inv["open"]:
            self.status["failed"] = True
            self.finish("인벤토리가 닫혔습니다")
            return
        if now < self.next_at:
            return
        getattr(self, "stage_" + self.stage)(state, inv, now)

    # -- stages -------------------------------------------------------------

    def stage_open(self, state, inv, now):
        if inv["open"]:
            self.stage = "tab"
            self.status["stage"] = "탭 선택 중"
            self.stage_tab(state, inv, now)
        elif not self.key_sent:
            self.engine.mouse.tap_key(I_KEY)
            self.key_sent = True
            self.opened_here = True
            self.next_at = now + self.SETTLE
        elif now >= self.deadline:
            self.status["failed"] = True
            self.finish("인벤토리가 열리지 않았습니다")

    def on_tab(self, inv):
        kind = TAB_KINDS.get(self.tab)
        return bool(inv["slots"]) and all(s["kind"] == kind for s in inv["slots"]) if kind else False

    def stage_tab(self, state, inv, now):
        if self.tab_clicks and (self.on_tab(inv) or self.tab not in TAB_KINDS or not inv["slots"]):
            # Tabs without a telltale item kind (and empty tabs) are taken as
            # selected once the click has settled.
            self.stage = "work"
            self.stage_work(state, inv, now)
            return
        if self.tab_clicks >= self.TAB_TRIES:
            self.fail(now, f"{self.tab} 탭으로 바뀌지 않았습니다")
            return
        if not self.click(tab_point(inv, TABS[self.tab]), inv, state, now):
            return
        self.tab_clicks += 1
        self.next_at = now + self.TAB_SETTLE

    def stage_work(self, state, inv, now):
        if self.kind == "list":
            self.status["items"] = quantities(inv["slots"])
            self.begin_close(now, None)
            return
        self.status["stage"] = f"{self.name} 사용 중"
        if self.pending and not self.check_use(inv, state, now):
            return
        found = named(inv["slots"], self.name)
        self.status["remaining"] = sum(max(0, s["life"]) for s in found)
        if self.status["used"] >= self.count:
            self.begin_close(now, None)
            return
        if not found:
            # The list can be mid-update for a tick: only a lasting absence counts.
            if self.missing_since is None:
                self.missing_since = now
            if now - self.missing_since < self.ANOMALY_HOLD:
                return
            if self.status["used"]:
                self.ran_out = True
                self.begin_close(now, f"{self.name}이(가) 더 없습니다")
            else:
                self.status["candidates"] = similar_names(inv["slots"], self.name)
                self.fail(now, f"{self.tab} 탭에 '{self.name}'이(가) 없습니다")
            return
        self.missing_since = None
        self.use(found[0], inv, state, now, 1)

    def check_use(self, inv, state, now):
        """Judge the last double-click; True when the next one may go ahead.

        Only "the target stack shrank by exactly one and no other cell
        changed" counts as a use. Anything else stops the job instead of
        clicking on: a stack that vanished while more were left was picked
        up onto the cursor (put back in its cell), any other change means
        some other item was used or moved.
        """
        p = self.pending
        before, now_stacks = p["stacks"], stacks(inv["slots"])
        index = p["slot"]["index"]
        others = {k for k in set(before) | set(now_stacks) if k != index}
        target_was, target_is = before.get(index), now_stacks.get(index)
        if any(before.get(k) != now_stacks.get(k) for k in others):
            problem = "other"
        elif target_is == target_was:
            self.anomaly_since = None
            if now < p["deadline"]:
                return False
            if p["tries"] >= self.USE_TRIES:
                self.fail(
                    now, "사용이 확인되지 않았습니다 (쿨타임이거나 지금 쓸 수 없는 아이템일 수 있습니다)"
                )
                return False
            self.pending = None
            self.use(p["slot"], inv, state, now, p["tries"] + 1)
            return False
        elif (
            target_is is None
            and target_was[1] == 1
            or (target_is is not None and target_is == (target_was[0], target_was[1] - 1))
        ):
            self.anomaly_since = None
            self.pending = None
            self.status["used"] += 1
            log.info("아이템 사용: %s (%s/%s)", self.name, self.status["used"], self.count)
            return True
        else:
            problem = "held" if target_is is None else "count"
        if self.anomaly_since is None:
            self.anomaly_since = now
        if now - self.anomaly_since < self.ANOMALY_HOLD:
            return False
        self.engine.trace(
            "inventory_job",
            stage="anomaly",
            problem=problem,
            index=index,
            before=target_was,
            after=target_is,
            changed=sorted(k for k in others if before.get(k) != now_stacks.get(k))[:8],
        )
        if problem == "held":
            # The stack is on the cursor: drop it back into its (now empty) cell.
            self.engine.mouse.click_ui(p["point"], inv["rect"], state)
            self.fail(now, "아이템이 커서에 집혀 원래 칸에 내려놓고 중단했습니다")
        elif problem == "count":
            self.fail(now, "수량이 예상과 다르게 바뀌어 중단했습니다")
        else:
            self.fail(now, "다른 칸의 아이템이 바뀌어 중단했습니다 (다른 아이템이 사용됐을 수 있습니다)")
        return False

    def use(self, slot, inv, state, now, tries):
        notches = rows_to_show(inv, slot["index"])
        if notches:
            if self.scrolls >= self.MAX_SCROLLS:
                self.fail(now, "인벤토리를 스크롤해도 아이템이 보이지 않습니다")
                return
            if not self.engine.mouse.wheel_ui(grid_center(inv), inv["rect"], state, notches):
                self.fail(now, "인벤토리 스크롤이 거부되었습니다")
                return
            self.scrolls += 1
            self.next_at = now + self.SCROLL_SETTLE
            return
        self.scrolls = 0
        if now < self.last_use_at + self.USE_GAP:
            self.next_at = self.last_use_at + self.USE_GAP
            return
        point = slot_center(inv, slot["index"])
        if not self.click(point, inv, state, now, double=True):
            return
        self.last_use_at = now
        self.pending = dict(
            slot=slot, point=point, stacks=stacks(inv["slots"]), deadline=now + self.USE_TIMEOUT, tries=tries
        )
        self.next_at = now + self.SETTLE

    def begin_close(self, now, reason):
        self.stage = "close"
        self.status["stage"] = "인벤토리 닫는 중"
        self.reason = reason
        self.key_sent = False
        self.deadline = now + self.CLOSE_TIMEOUT
        self.next_at = 0

    def stage_close(self, state, inv, now):
        if not inv["open"] or not self.opened_here:
            self.finish(self.reason)
        elif not self.key_sent:
            self.engine.mouse.tap_key(I_KEY)
            self.key_sent = True
            self.next_at = now + self.SETTLE
        elif now >= self.deadline:
            self.finish(self.reason or "인벤토리가 닫히지 않았습니다")

    # -- helpers ------------------------------------------------------------

    def click(self, point, inv, state, now, *, double=False):
        if not self.engine.mouse.click_ui(point, inv["rect"], state, double=double):
            self.fail(now, "인벤토리 클릭이 거부되었습니다")
            return False
        return True

    def fail(self, now, reason):
        self.status["failed"] = True
        self.begin_close(now, reason)

    def finish(self, reason):
        s = self.status
        # Done only when the request was met, or the item simply ran out.
        failed = s.pop("failed", False) or (reason is not None and not self.ran_out)
        s["state"] = "failed" if failed else "done"
        s["stage"] = "끝"
        s["reason"] = reason
        s["finished"] = time.time()
        self.engine.trace("inventory_job", stage=s["state"], id=s["id"], used=s["used"], reason=reason)
        if failed:
            log.warning("인벤토리 작업 실패: %s", reason)
