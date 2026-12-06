"""Bring the game window to the front from the background daemon.

The start button is clicked in the Electron client, so the daemon is not the
foreground process and a bare ``SetForegroundWindow`` is refused by the
foreground lock. Attaching our input queue to the current foreground
thread for the call lifts that restriction (the same thing Windows does
for the process that owns the focus). No keys are sent: an Alt tap would
also unlock it but puts the game into menu mode, which swallowed the next
key in earlier tests.
"""

import ctypes as c
from ctypes import wintypes as w

u = c.WinDLL("user32", use_last_error=True)
k = c.WinDLL("kernel32", use_last_error=True)
u.GetForegroundWindow.restype = w.HWND
u.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
u.GetWindowThreadProcessId.restype = w.DWORD
u.AttachThreadInput.argtypes = [w.DWORD, w.DWORD, w.BOOL]
u.AttachThreadInput.restype = w.BOOL
u.SetForegroundWindow.argtypes = [w.HWND]
u.BringWindowToTop.argtypes = [w.HWND]
u.SetFocus.argtypes = [w.HWND]
u.ShowWindow.argtypes = [w.HWND, c.c_int]
u.IsIconic.argtypes = [w.HWND]
k.GetCurrentThreadId.restype = w.DWORD

SW_RESTORE = 9


def bring_to_front(hwnd):
    """Ask Windows to activate ``hwnd``; returns whether the call was accepted."""
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, SW_RESTORE)
    if u.GetForegroundWindow() == hwnd:
        return True
    ours = k.GetCurrentThreadId()
    foreground = u.GetForegroundWindow()
    theirs = u.GetWindowThreadProcessId(foreground, None) if foreground else 0
    target = u.GetWindowThreadProcessId(hwnd, None)
    attached = []
    try:
        for thread in {theirs, target} - {0, ours}:
            if u.AttachThreadInput(ours, thread, True):
                attached.append(thread)
        u.BringWindowToTop(hwnd)
        ok = bool(u.SetForegroundWindow(hwnd))
        u.SetFocus(hwnd)
        return ok
    finally:
        for thread in attached:
            u.AttachThreadInput(ours, thread, False)
