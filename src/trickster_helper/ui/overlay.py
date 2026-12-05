"""Non-activating in-game controls. Does not capture the screen."""

import ctypes as c
import tkinter as tk
from ctypes import wintypes as w

from trickster_helper.win32.api import u

OVERLAY_SIZE = (650, 92)
CLICK_ZONE_TOP = 155  # render px; first row the helper may click (geometry.safe_point)


def overlay_origin(left, right, top, bottom, render_height):
    """Screen position for the panel: centred, ending just above the click zone.

    The panel is a separate window; anything under it never reaches the game,
    so it must not cover ground the helper clicks (it used to sit across it).
    """
    width, height = OVERLAY_SIZE
    zone_top = top + round(CLICK_ZONE_TOP * (bottom - top) / render_height)
    return round((left + right - width) / 2), max(top, zone_top - height - 4)


class GameOverlay:
    def __init__(self, parent, engine):
        self.e = engine
        self.visible = True
        self.last_bounds = None
        self.snapshot = {}
        self.u = c.WinDLL("user32", use_last_error=True)
        self.u.GetParent.argtypes = [w.HWND]
        self.u.GetParent.restype = w.HWND
        self.u.SetWindowLongPtrW.argtypes = [w.HWND, c.c_int, c.c_ssize_t]
        self.u.SetWindowLongPtrW.restype = c.c_ssize_t
        self.u.GetWindowLongPtrW.argtypes = [w.HWND, c.c_int]
        self.u.GetWindowLongPtrW.restype = c.c_ssize_t
        self.u.CallWindowProcW.argtypes = [c.c_void_p, w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.u.CallWindowProcW.restype = c.c_ssize_t
        self.u.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg="#17252b")
        self.win.geometry("650x92")
        top = tk.Frame(self.win, bg="#17252b")
        top.pack(fill="x", padx=5, pady=(5, 2))
        self.label = tk.Label(top, text="Trickster · 정지", fg="#e6ecef", bg="#17252b", anchor="w")
        self.label.pack(side="left", fill="x", expand=True)
        tk.Button(top, text="숨기기", command=lambda: self.set_visible(False), takefocus=False).pack(
            side="right"
        )
        row = tk.Frame(self.win, bg="#17252b")
        row.pack(fill="x", padx=5, pady=2)

        def button(text, command):
            b = tk.Button(row, text=text, command=command, takefocus=False, padx=7, pady=4)
            b.pack(side="left", padx=2)
            return b

        self.drill = button("드릴 시작", lambda: self.activity("drill"))
        self.hunt = button("사냥 시작", lambda: self.activity("hunt"))
        button("3회 시범", lambda: self.activity(self.e.mode, 3))
        button("사냥 설정", lambda: self.e.events.put(("open_hunt_settings", None)))
        button("긴급정지", lambda: self.e.commands.put(("emergency", None)))
        self.win.update_idletasks()
        self.hwnd = self.u.GetParent(self.win.winfo_id()) or self.win.winfo_id()
        self.e.overlay_hwnd = self.hwnd
        style = self.u.GetWindowLongPtrW(self.hwnd, -20)
        self.u.SetWindowLongPtrW(self.hwnd, -20, style | 0x08000000 | 0x80)
        callback_type = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        def proc(hwnd, msg, wp, lp):
            if msg == 0x21:
                return 3  # MA_NOACTIVATE: clicks do not steal game focus.
            return self.u.CallWindowProcW(self.old_proc, hwnd, msg, wp, lp)

        self.proc = callback_type(proc)
        self.old_proc = self.u.SetWindowLongPtrW(self.hwnd, -4, c.cast(self.proc, c.c_void_p).value)
        self.win.after(120, self.poll)

    def activity(self, mode, trial=None):
        self.e.commands.put(("activity", (mode, trial)))

    def set_visible(self, value):
        self.visible = bool(value)
        if not self.visible:
            self.win.withdraw()

    def update(self, state):
        self.snapshot = state

    def poll(self):
        try:
            self._poll()
            self.e.overlay_info = {
                "enabled": self.visible,
                "visible": bool(self.win.winfo_viewable()),
                "error": "",
            }
        except tk.TclError:
            return
        except Exception as exc:
            self.e.overlay_info = {"enabled": self.visible, "visible": False, "error": str(exc)}
            if self.win.winfo_exists():
                self.win.after(500, self.poll)

    def _poll(self):
        if not self.win.winfo_exists():
            return
        e = self.e
        s = self.snapshot
        if self.visible and hasattr(e, "mouse") and e.mouse.foreground():
            if not self.win.winfo_viewable():
                self.win.deiconify()
            scaled = e.mouse.scaled_window()
            # Use the same validated Win32 functions as the macro.
            if scaled:
                left = c.c_ssize_t(u.GetPropW(scaled, "Magpie.DestLeft") or 0).value
                right = c.c_ssize_t(u.GetPropW(scaled, "Magpie.DestRight") or 0).value
                top = c.c_ssize_t(u.GetPropW(scaled, "Magpie.DestTop") or 0).value
                bottom = c.c_ssize_t(u.GetPropW(scaled, "Magpie.DestBottom") or 0).value
            else:
                rect = w.RECT()
                origin = w.POINT(0, 0)
                u.GetClientRect(e.hwnd, c.byref(rect))
                u.ClientToScreen(e.hwnd, c.byref(origin))
                left, right, top, bottom = origin.x, origin.x + rect.right, origin.y, origin.y + rect.bottom
            render_height = (getattr(e, "last_state", None) or {}).get("render", (0, 768))[1] or 768
            x, y = overlay_origin(left, right, top, bottom, render_height)
            self.u.SetWindowPos(self.hwnd, w.HWND(-1), x, y, 650, 92, 0x10 | 0x40)
            self.drill.configure(text="드릴 정지" if e.running and e.mode == "drill" else "드릴 시작")
            self.hunt.configure(text="사냥 정지" if e.running and e.mode == "hunt" else "사냥 시작")
            rate = s.get("completions_per_minute", 0)
            self.label.configure(
                text=f"{'드릴' if e.mode == 'drill' else '사냥'} · {'실행 중' if e.running else '정지'} · 분당 {rate:g}회 · 수집 {s.get('pickups', 0)}"
            )
            if e.running and e.mode == "hunt":
                self.label.configure(
                    text=f"사냥 · {s.get('hunt_stage', '')} · 분당 {rate:g}마리 · 수집 {s.get('pickups', 0)}"
                )
            if e.running and e.mode == "drill":
                if e.portal_escape is not None:
                    self.label.configure(text="드릴 · 순회 영역으로 복귀 중")
                elif s.get("drill_wait_reason"):
                    self.label.configure(text="드릴 · " + s["drill_wait_reason"][:52])
            if not e.running and s.get("last_stop"):
                self.label.configure(text=s["last_stop"]["message"][:62])
        elif self.win.winfo_viewable():
            self.win.withdraw()
        self.win.after(120, self.poll)
