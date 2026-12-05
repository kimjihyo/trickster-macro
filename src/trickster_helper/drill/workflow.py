"""Drill gauge control and drill-phase bookkeeping (pure logic)."""

import math
from collections import deque


class CompletionRate:
    """Completions in the last minute of the current run, including travel and loot."""

    def __init__(self):
        self.started = None
        self.previous = 0
        self.events = deque()
        self.rate = 0.0

    def start(self, now, count):
        self.started = now
        self.previous = count
        self.events.clear()
        self.rate = 0.0

    def sample(self, now, count):
        if self.started is None:
            return self.rate
        if count > self.previous:
            self.events.append((now, count - self.previous))
        self.previous = count
        while self.events and self.events[0][0] <= now - 60:
            self.events.popleft()
        elapsed = min(60, now - self.started)
        self.rate = round(60 * sum(delta for _, delta in self.events) / elapsed, 1) if elapsed > 0 else 0.0
        return self.rate


class PressureController:
    def __init__(self):
        self.held = False

    def update(self, phase, pressure, band):
        if phase not in range(2, 7):
            self.held = False
            return False
        band = min(180, max(12, band))
        lower = 200 - band
        low = lower + band * 0.30
        high = lower + band * 0.65
        if pressure >= high:
            self.held = False
        elif pressure <= low:
            self.held = True
        return self.held


def instant_mode(state):
    # The bonus can begin while the previous ordinary gauge is still visible.
    # Finish that gauge normally; only use clicks once the gauge disappears.
    return bool(state.get("crazy_active") and not state.get("gauge_visible"))


def instant_completed(pending, state, now):
    if not pending or not pending.get("crazy") or now - pending["time"] < 0.12:
        return False
    if state["phase"] != 0:
        return False
    life_before = pending.get("life")
    life_after = state.get("life")
    durability_used = life_before is not None and life_after is not None and life_after < life_before
    return bool(pending.get("seen_request") or durability_used or pending.get("drop_seen"))


def request_completed(pending, state, now):
    """Empty ground can return directly from request to idle without a gauge."""
    if not pending or state["phase"] != 0 or now - pending["time"] < 0.08:
        return False
    if math.dist(pending["point"], state["position"]) > 28:
        return False
    before, after = pending.get("life"), state.get("life")
    return bool(pending.get("seen_request") or (before is not None and after is not None and after < before))


def stale_gauge(state):
    """Gauge phase left behind after the drill was interrupted (e.g. a hit).

    A real gauge keeps drill mode on; the crazy bonus is the only gauge that
    runs hidden. With drill mode off, no visible gauge and no bonus, the
    client's phase 2-6 is a leftover and must not be gauged (holding the
    mouse with drill mode off walks the character toward the cursor).
    """
    return (
        2 <= state["phase"] <= 6
        and not state["drill_mode"]
        and not state.get("gauge_visible", False)
        and not state.get("crazy_active", False)
    )


def workflow_phase(state, pending, was_active):
    phase = state["phase"]
    if stale_gauge(state):
        return 0
    if (
        phase in (7, 8)
        and state.get("life") == 0
        and not state.get("gauge_visible")
        and state["actor_phase"] in (0, 1)
    ):
        return 0
    stale = (
        phase in (7, 8)
        and pending is None
        and not was_active
        and state["actor_phase"] in (0, 1)
        and not state.get("gauge_visible", False)
    )
    if stale and (not state["drill_mode"] or state.get("drill_swap_pending", False)):
        return 0
    return phase


class DrillModeGuard:
    """Debounce the game's mode bits and require acknowledgement of each D tap."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.off_since = None
        self.last_tap = None
        self.retries = 0

    def update(self, enabled, phase, actor_phase, now):
        if enabled or phase in range(1, 9):
            restored = enabled and self.retries > 0
            self.reset()
            return "restored" if restored else "ready"
        if self.off_since is None:
            self.off_since = now
        # The client's own D handler accepts only idle/walking characters.
        if actor_phase not in (0, 1):
            return "failed" if now - self.off_since > 10 else "wait"
        if now - self.off_since < 0.08:
            return "wait"
        if self.last_tap is not None and now - self.last_tap < 0.6:
            return "wait"
        if self.retries >= 3:
            return "failed"
        self.last_tap = now
        self.retries += 1
        return "tap"
