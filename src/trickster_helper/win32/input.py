"""Ordinary mouse / keyboard input to the game window (SendInput only)."""

import ctypes as c
import time
from ctypes import wintypes as w

from trickster_helper.hunt.control import CursorIntercept
from trickster_helper.navigation.geometry import safe_point, travel_point
from trickster_helper.navigation.portal_escape import clear_walk
from trickster_helper.win32.api import INPUT, u


class Mouse:
    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.held = False
        self.release_pending = False
        self.right_release_pending = False
        self.release_keys = set()
        self.drill_map = None
        # Engine-provided rule: click_guard(world, state) -> refusal reason or None
        # (NPCs, pets, other players, portals).
        self.click_guard = None
        self.last_refusal = None

    def allowed_click(self, world, state):
        if self.drill_map is None:
            return True
        map_id, terrain = self.drill_map
        return state["map_index"] == map_id and terrain.drill_segment_clear(state["position"], world)

    def scaled_window(self):
        hwnd = u.FindWindowW("Window_Magpie_967EB565-6F73-4E94-AE53-00CC42592A22", None)
        return (
            hwnd
            if hwnd and u.IsWindowVisible(hwnd) and u.GetPropW(hwnd, "Magpie.SrcHWND") == self.hwnd
            else None
        )

    def foreground(self):
        foreground = u.GetForegroundWindow()
        return foreground == self.hwnd or bool(
            foreground and u.GetPropW(foreground, "Magpie.SrcHWND") == self.hwnd
        )

    def is_world_screen(self, point, state):
        x, y = point
        rect = w.RECT()
        origin = w.POINT(0, 0)
        if not u.GetClientRect(self.hwnd, c.byref(rect)) or rect.right <= 0 or rect.bottom <= 0:
            return False
        u.ClientToScreen(self.hwnd, c.byref(origin))
        scaled = self.scaled_window()
        if scaled:
            bounds = [
                c.c_ssize_t(u.GetPropW(scaled, "Magpie." + name) or 0).value
                for name in (
                    "SrcLeft",
                    "SrcTop",
                    "SrcRight",
                    "SrcBottom",
                    "DestLeft",
                    "DestTop",
                    "DestRight",
                    "DestBottom",
                )
            ]
            sl, st, sr, sb, dl, dt, dr, db = bounds
            if sr <= sl or sb <= st or dr <= dl or db <= dt:
                return False
            x = sl + (x - dl) * (sr - sl) / (dr - dl)
            y = st + (y - dt) * (sb - st) / (db - dt)
        rw, rh = state["render"]
        return safe_point((x - origin.x) * rw / rect.right, (y - origin.y) * rh / rect.bottom, rw, rh)

    def button(self, down):
        if down == self.held:
            return
        if down and not self.foreground():
            raise PermissionError("게임이 전경 창이 아닙니다.")
        inp = INPUT(type=0)
        inp.mi.dwFlags = 0x2 if down else 0x4
        if u.SendInput(1, c.byref(inp), c.sizeof(INPUT)) != 1:
            if not down:
                self.release_pending = True
                return
            raise c.WinError(c.get_last_error())
        self.held = down
        self.release_pending = False

    def flush_releases(self):
        if self.release_pending:
            self.button(False)
        if self.right_release_pending:
            inp = INPUT(type=0)
            inp.mi.dwFlags = 0x10
            if u.SendInput(1, c.byref(inp), c.sizeof(INPUT)) == 1:
                self.right_release_pending = False
        for key in list(self.release_keys):
            inp = INPUT(type=1)
            inp.ki.wScan = u.MapVirtualKeyW(key, 0)
            inp.ki.dwFlags = 0xA
            if u.SendInput(1, c.byref(inp), c.sizeof(INPUT)) == 1:
                self.release_keys.discard(key)

    def tap_key(self, vkey):
        if not self.foreground():
            raise PermissionError("게임이 전경 창이 아닙니다.")
        scan = u.MapVirtualKeyW(vkey, 0)
        down = INPUT(type=1)
        down.ki.wScan = scan
        down.ki.dwFlags = 0x8
        up = INPUT(type=1)
        up.ki.wScan = scan
        up.ki.dwFlags = 0x8 | 0x2
        try:
            if u.SendInput(1, c.byref(down), c.sizeof(INPUT)) != 1:
                raise c.WinError(c.get_last_error())
            time.sleep(0.10 if vkey == 0x5A else 0.045)
        finally:
            if u.SendInput(1, c.byref(up), c.sizeof(INPUT)) != 1:
                self.release_keys.add(vkey)
                raise c.WinError(c.get_last_error())

    def screen_point(self, world, state):
        """Desktop pixel for a world point (through Magpie scaling when active)."""
        rw, rh = state["render"]
        cx, cy = state["camera"]
        x, y = world[0] - cx, world[1] - cy
        rect = w.RECT()
        origin = w.POINT(0, 0)
        u.GetClientRect(self.hwnd, c.byref(rect))
        u.ClientToScreen(self.hwnd, c.byref(origin))
        screen_x = origin.x + round(x * rect.right / rw)
        screen_y = origin.y + round(y * rect.bottom / rh)
        scaled = self.scaled_window()
        if scaled:
            bounds = [
                int(c.c_ssize_t(u.GetPropW(scaled, "Magpie." + name) or 0).value)
                for name in (
                    "SrcLeft",
                    "SrcTop",
                    "SrcRight",
                    "SrcBottom",
                    "DestLeft",
                    "DestTop",
                    "DestRight",
                    "DestBottom",
                )
            ]
            sl, st, sr, sb, dl, dt, dr, db = bounds
            if sr > sl and sb > st and dr > dl and db > dt:
                screen_x = round(dl + (screen_x - sl) * (dr - dl) / (sr - sl))
                screen_y = round(dt + (screen_y - st) * (db - dt) / (sb - st))
        return screen_x, screen_y

    def covered(self, screen):
        """True when another window (the in-game overlay, the helper, any app)
        is on top of this desktop pixel, so a click would not reach the game."""
        top = u.GetAncestor(u.WindowFromPoint(w.POINT(*screen)), 2)  # GA_ROOT
        return top not in (self.hwnd, self.scaled_window())

    def blocked(self, world, state):
        """Refusal reason for a world click, or None when it may be sent."""
        reason = self.click_guard(world, state) if self.click_guard else None
        if reason is None and self.covered(self.screen_point(world, state)):
            reason = "다른 창(오버레이 등)에 가려진 지점"
        if reason:
            self.last_refusal = dict(reason=reason, point=tuple(world), time=time.time())
        return reason

    def move_to(self, world, state, *, travel=False):
        if not self.foreground():
            raise PermissionError("게임이 전경 창이 아닙니다.")
        rw, rh = state["render"]
        cx, cy = state["camera"]
        inside = travel_point if travel else safe_point
        if not inside(world[0] - cx, world[1] - cy, rw, rh):
            raise RuntimeError("클릭 지점이 게임 UI 또는 화면 바깥에 있습니다.")
        screen_x, screen_y = self.screen_point(world, state)
        self.button(False)
        if not u.SetCursorPos(screen_x, screen_y):
            raise c.WinError(c.get_last_error())

    def click(self, world, state, *, portal_exit=False, route_return=False, travel=False):
        if route_return:
            if not self.drill_map:
                return False
            map_id, terrain = self.drill_map
            origin = tuple(v // 16 for v in state["position"])
            if (
                map_id != state["map_index"]
                or state["drill_mode"]
                or origin in terrain.reachable
                or terrain.in_portal_margin(state["position"])
                or tuple(v // 16 for v in world) not in terrain.reachable
                or not clear_walk(terrain, state["position"], world, terrain.portals, leave_blocked_tile=True)
            ):
                return False
        elif portal_exit:
            if not self.drill_map:
                return False
            map_id, terrain = self.drill_map
            if (
                map_id != state["map_index"]
                or state["drill_mode"]
                or not terrain.in_portal_margin(state["position"])
                or not clear_walk(terrain.raw, state["position"], world, terrain.portals)
            ):
                return False
        elif not self.allowed_click(world, state):
            return False
        if self.blocked(world, state):
            return False
        self.move_to(world, state, travel=travel)
        self.button(True)
        time.sleep(0.045)
        self.button(False)
        return True

    def click_ui(self, point, bounds, state, *, double=False):
        """Click a game UI window (inventory) at a render-pixel ``point``.

        World clicks go through ``safe_point``, which excludes UI; this is the
        one path for UI clicks. The point must lie inside ``bounds`` (x, y,
        width, height of the window read from memory, 4 px margin) and on
        screen, the game must be in front and no other window may cover it.
        """
        if not self.point_at_ui(point, bounds, state):
            return False
        for press in range(2 if double else 1):
            if press:
                time.sleep(0.06)
            self.button(True)
            try:
                time.sleep(0.045)
            finally:
                self.button(False)
        return True

    def point_at_ui(self, point, bounds, state):
        """Move the cursor onto a UI window point; False (with a reason) if refused."""
        x, y = point
        left, top, width, height = bounds
        rw, rh = state["render"]
        if not (
            left + 4 <= x <= left + width - 4
            and top + 4 <= y <= top + height - 4
            and 0 <= x < rw
            and 0 <= y < rh
        ):
            self.last_refusal = dict(reason="UI 창 밖의 지점", point=tuple(point), time=time.time())
            return False
        if not self.foreground():
            raise PermissionError("게임이 전경 창이 아닙니다.")
        cx, cy = state["camera"]
        screen = self.screen_point((cx + x, cy + y), state)
        if self.covered(screen):
            self.last_refusal = dict(reason="다른 창에 가려진 UI 지점", point=tuple(point), time=time.time())
            return False
        self.button(False)
        if not u.SetCursorPos(*screen):
            raise c.WinError(c.get_last_error())
        time.sleep(0.03)
        return True

    def wheel_ui(self, point, bounds, state, notches):
        """Scroll a UI window: positive ``notches`` scroll down (toward later rows)."""
        if not notches or not self.point_at_ui(point, bounds, state):
            return False
        step = INPUT(type=0)
        step.mi.dwFlags = 0x0800  # MOUSEEVENTF_WHEEL
        step.mi.mouseData = (-120 if notches > 0 else 120) & 0xFFFFFFFF
        for index in range(abs(notches)):
            if index:
                time.sleep(0.06)
            if u.SendInput(1, c.byref(step), c.sizeof(INPUT)) != 1:
                raise c.WinError(c.get_last_error())
        return True

    def cancel_skill(self, state):
        # Right-click cancels ground targeting in this client (user confirmed).
        # Keep it over the same HUD-safe world area used for every other click.
        rw, rh = state["render"]
        cx, cy = state["camera"]
        point = (cx + (245 + rw - 340) / 2, cy + (155 + rh - 250) / 2)
        self.move_to(point, state)
        if not self.foreground():
            raise PermissionError("게임이 전경 창이 아닙니다.")
        down = INPUT(type=0)
        down.mi.dwFlags = 0x8
        up = INPUT(type=0)
        up.mi.dwFlags = 0x10
        try:
            if u.SendInput(1, c.byref(down), c.sizeof(INPUT)) != 1:
                raise c.WinError(c.get_last_error())
            time.sleep(0.045)
        finally:
            if u.SendInput(1, c.byref(up), c.sizeof(INPUT)) != 1:
                self.right_release_pending = True
                raise c.WinError(c.get_last_error())

    def click_tracked(self, resolve, predict=True):
        """Let mouse-over refresh, tracking the same actor through preparation."""
        predictor = CursorIntercept()
        latest = None
        started = time.perf_counter()
        for step in range(4):
            point, state = resolve()
            if point is None:
                return False
            aimed = predictor.sample(point, state["camera"], time.perf_counter()) if predict else point
            rw, rh = state["render"]
            cx, cy = state["camera"]
            if not safe_point(aimed[0] - cx, aimed[1] - cy, rw, rh):
                aimed = point
            if not self.allowed_click(aimed, state) or self.blocked(aimed, state):
                return False
            self.move_to(aimed, state)
            latest = (aimed, state)
            if step < 3:
                time.sleep(0.02)
        if not self.foreground():
            return False
        self.last_tracked_click = dict(
            point=latest[0],
            camera=latest[1]["camera"],
            samples=4,
            prepare_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        self.button(True)
        try:
            time.sleep(0.045)
        finally:
            self.button(False)
        return True
