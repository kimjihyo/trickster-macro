"""Watch the user's own keyboard / mouse so automation yields to manual play.

Low-level hooks only observe input; nothing is remapped or swallowed.

* ESC in the game (or in the helper's windows) stops auto-drill / auto-hunt.
* Enter (chat) and menu keys pause it so the user can type or open a window.
* A left/right click on the game's HUD (outside the world view and the
  overlay) pauses it.
"""

import ctypes as c
import os
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

ESC = 0x1B
ENTER = 0x0D
MODIFIERS = (0x10, 0x11, 0x12, 0x5B, 0x5C)  # Shift, Ctrl, Alt, left/right Win
# Inventory, map, character, skills, quests ... (I M C S K Q O T).
MENU_KEYS = {0x49: "I", 0x4D: "M", 0x43: "C", 0x53: "S", 0x4B: "K", 0x51: "Q", 0x4F: "O", 0x54: "T"}
GAME_EXE = "trickster.bin"


def should_pause_mouse(flags, game, overlay_hit, world_hit):
    """A physical click on the game outside the world view and the overlay."""
    return not flags & 1 and game and not overlay_hit and not world_hit


class KBD(c.Structure):
    _fields_ = [
        ("vkCode", w.DWORD),
        ("scanCode", w.DWORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("extra", c.c_size_t),
    ]


class MOUSEHOOK(c.Structure):
    _fields_ = [
        ("point", w.POINT),
        ("data", w.DWORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("extra", c.c_size_t),
    ]


class InputGuard:
    """Runs the hooks on its own thread and reports through two callbacks.

    ``stop(reason)`` ends the current run; ``pause(reason)`` asks the engine
    to yield to manual input.
    """

    def __init__(self, stop, pause, exclude_mouse_hwnd=None, allow_world_click=None, start=True):
        self.stop = stop
        self.pause = pause
        self.closed = False
        self.error = ""
        self.mouse_guard_installed = False
        self.exclude_mouse_hwnd = exclude_mouse_hwnd or (lambda: 0)
        self.allow_world_click = allow_world_click or (lambda x, y: False)
        self.last_input_reason = ""
        self.last_mouse_event = {}
        self.last_physical_input = 0
        self.cached_hwnd = None
        self.cached_owner = None
        self.cache_at = 0
        self.u = c.WinDLL("user32", use_last_error=True)
        self.k = c.WinDLL("kernel32", use_last_error=True)
        self.u.GetForegroundWindow.restype = w.HWND
        self.u.GetPropW.argtypes = [w.HWND, w.LPCWSTR]
        self.u.GetPropW.restype = w.HANDLE
        self.u.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
        self.u.GetAsyncKeyState.argtypes = [c.c_int]
        self.u.GetAsyncKeyState.restype = c.c_short
        self.k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        self.k.OpenProcess.restype = w.HANDLE
        self.k.CloseHandle.argtypes = [w.HANDLE]
        self.k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
        self.u.WindowFromPoint.argtypes = [w.POINT]
        self.u.WindowFromPoint.restype = w.HWND
        self.u.GetAncestor.argtypes = [w.HWND, w.UINT]
        self.u.GetAncestor.restype = w.HWND
        self.u.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
        self.u.IsWindowVisible.argtypes = [w.HWND]
        self.thread = None
        if start:
            self.thread = threading.Thread(target=self.run, name="input-guard", daemon=True)
            self.thread.start()

    def foreground_owner(self):
        """``'game'``, ``'helper'`` (this process) or ``None`` for the active window."""
        hwnd = self.u.GetForegroundWindow()
        now = time.monotonic()
        if hwnd == self.cached_hwnd and now < self.cache_at:
            return self.cached_owner
        self.cached_hwnd = hwnd
        self.cache_at = now + 0.2
        # Magpie publishes the original game's HWND on its scaled window.
        source = self.u.GetPropW(hwnd, "Magpie.SrcHWND") if hwnd else 0
        if source:
            hwnd = source
        pid = w.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, c.byref(pid))
        self.cached_owner = None
        if pid.value == os.getpid():
            self.cached_owner = "helper"
            return self.cached_owner
        handle = self.k.OpenProcess(0x1000, False, pid.value)
        if handle:
            try:
                name = c.create_unicode_buffer(32768)
                size = w.DWORD(len(name))
                if self.k.QueryFullProcessImageNameW(handle, 0, name, c.byref(size)):
                    if Path(name.value).name.lower() == GAME_EXE:
                        self.cached_owner = "game"
            finally:
                self.k.CloseHandle(handle)
        return self.cached_owner

    def game_foreground(self):
        return self.foreground_owner() == "game"

    def request_pause(self, reason):
        self.last_input_reason = reason
        self.pause(reason)

    def event(self, vk, down, injected):
        """Handle one key event. Never swallows input (always returns False)."""
        if injected or not down:
            return False
        owner = self.foreground_owner()
        if owner == "game":
            self.last_physical_input = time.monotonic()
        if vk == ESC and owner in ("game", "helper"):
            self.last_input_reason = "ESC"
            self.stop("ESC")
            return False
        if owner != "game":
            return False
        if vk == ENTER:
            self.request_pause("채팅 입력")
            return False
        modified = any(self.u.GetAsyncKeyState(v) & 0x8000 for v in MODIFIERS)
        if not modified and vk in MENU_KEYS:
            self.request_pause("메뉴 키 " + MENU_KEYS[vk])
        return False

    def mouse_event(self, point, flags):
        root = self.u.GetAncestor(self.u.WindowFromPoint(point), 2)
        excluded = self.exclude_mouse_hwnd()
        overlay_hit = bool(excluded and root == excluded)
        if excluded and self.u.IsWindowVisible(excluded):
            rect = w.RECT()
            if self.u.GetWindowRect(excluded, c.byref(rect)):
                overlay_hit = overlay_hit or (
                    rect.left <= point.x < rect.right and rect.top <= point.y < rect.bottom
                )
        game = self.game_foreground()
        world_hit = bool(game and self.allow_world_click(point.x, point.y))
        paused = should_pause_mouse(flags, game, overlay_hit, world_hit)
        self.last_mouse_event = {
            "root": root,
            "overlay_hit": overlay_hit,
            "world_hit": world_hit,
            "pause_requested": paused,
            "time": time.time(),
        }
        if game and not overlay_hit:
            self.last_physical_input = time.monotonic()
        if paused:
            self.request_pause("HUD 직접 클릭")

    def run(self):
        callback_type = c.WINFUNCTYPE(c.c_ssize_t, c.c_int, w.WPARAM, w.LPARAM)
        self.u.CallNextHookEx.argtypes = [w.HHOOK, c.c_int, w.WPARAM, w.LPARAM]
        self.u.CallNextHookEx.restype = c.c_ssize_t
        self.u.SetWindowsHookExW.argtypes = [c.c_int, callback_type, w.HINSTANCE, w.DWORD]
        self.u.SetWindowsHookExW.restype = w.HHOOK
        self.u.UnhookWindowsHookEx.argtypes = [w.HHOOK]
        self.u.PeekMessageW.argtypes = [c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]
        self.k.GetModuleHandleW.argtypes = [w.LPCWSTR]
        self.k.GetModuleHandleW.restype = w.HMODULE

        def keyboard_callback(code, msg, ptr):
            if code >= 0:
                key = c.cast(ptr, c.POINTER(KBD)).contents
                try:
                    self.event(key.vkCode, msg in (0x100, 0x104), bool(key.flags & 0x10))
                except Exception as exc:
                    self.error = str(exc)
            return self.u.CallNextHookEx(None, code, msg, ptr)

        def mouse_callback(code, msg, ptr):
            if code >= 0 and msg in (0x201, 0x204):
                event = c.cast(ptr, c.POINTER(MOUSEHOOK)).contents
                if not event.flags & 1:
                    try:
                        self.mouse_event(event.point, event.flags)
                    except Exception as exc:
                        self.error = str(exc)
            return self.u.CallNextHookEx(None, code, msg, ptr)

        self.keyboard_callback = callback_type(keyboard_callback)
        self.mouse_callback = callback_type(mouse_callback)
        module = self.k.GetModuleHandleW(None)
        hook = self.u.SetWindowsHookExW(13, self.keyboard_callback, module, 0)
        if not hook:
            self.error = str(c.WinError(c.get_last_error()))
            return
        mouse_hook = self.u.SetWindowsHookExW(14, self.mouse_callback, module, 0)
        self.mouse_guard_installed = bool(mouse_hook)
        try:
            msg = w.MSG()
            while not self.closed:
                while self.u.PeekMessageW(c.byref(msg), None, 0, 0, 1):
                    self.u.TranslateMessage(c.byref(msg))
                    self.u.DispatchMessageW(c.byref(msg))
                time.sleep(0.01)
        finally:
            self.u.UnhookWindowsHookEx(hook)
            if mouse_hook:
                self.u.UnhookWindowsHookEx(mouse_hook)

    def close(self):
        self.closed = True
        if self.thread:
            self.thread.join(timeout=1)
