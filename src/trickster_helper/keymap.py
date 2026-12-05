"""Configurable, game-only one-to-one keyboard remapping. No screen capture."""

import ctypes as c
import json
import threading
import time
import tkinter as tk
from ctypes import wintypes as w
from pathlib import Path
from tkinter import messagebox, ttk

from trickster_helper.paths import APP_DIR

PATH = APP_DIR / "trickster_keymap.json"
RESERVED = {0x0D, 0x1B, 0x79, 0x7B}


def keyname(vk):
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    return {
        0x20: "Space",
        0x09: "Tab",
        0x08: "Backspace",
        0x2D: "Insert",
        0x2E: "Delete",
        0x24: "Home",
        0x23: "End",
        0x21: "PageUp",
        0x22: "PageDown",
        0x25: "Left",
        0x26: "Up",
        0x27: "Right",
        0x28: "Down",
    }.get(vk, f"VK {vk:02X}")


def validate(rows):
    result = {}
    for src, dst in rows:
        if not isinstance(src, int) or not isinstance(dst, int) or not 1 <= src <= 254 or not 1 <= dst <= 254:
            raise ValueError("지원하지 않는 키입니다.")
        if src in RESERVED or dst in RESERVED:
            raise ValueError("Enter, Esc, F10, F12는 채팅 및 제어용 예약 키입니다.")
        if src in result:
            raise ValueError(f"{keyname(src)} 키가 중복됩니다.")
        if src in (0x10, 0x11, 0x12) or dst in (0x10, 0x11, 0x12):
            raise ValueError("Ctrl, Alt, Shift 단독 지정은 지원하지 않습니다.")
        result[src] = dst
    return result


def should_pause_mouse(flags, game, overlay_hit, world_hit):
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


class KI(c.Structure):
    _fields_ = [
        ("vk", w.WORD),
        ("scan", w.WORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("extra", c.c_size_t),
    ]


class MI(c.Structure):
    _fields_ = [
        ("dx", w.LONG),
        ("dy", w.LONG),
        ("data", w.DWORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("extra", c.c_size_t),
    ]


class IU(c.Union):
    _fields_ = [("ki", KI), ("mi", MI)]


class IN(c.Structure):
    _fields_ = [("type", w.DWORD), ("data", IU)]


class KeyMapper:
    def __init__(self, pause, exclude_mouse_hwnd=None, allow_world_click=None):
        self.pause = pause
        self.enabled = False
        self.closed = False
        self.held = {}
        self.rules = {}
        self.error = ""
        self.count = 0
        self.mouse_guard_installed = False
        self.u = c.WinDLL("user32", use_last_error=True)
        self.k = c.WinDLL("kernel32", use_last_error=True)
        self.u.SendInput.argtypes = [w.UINT, c.POINTER(IN), c.c_int]
        self.u.SendInput.restype = w.UINT
        self.u.GetForegroundWindow.restype = w.HWND
        self.u.GetPropW.argtypes = [w.HWND, w.LPCWSTR]
        self.u.GetPropW.restype = w.HANDLE
        self.u.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
        self.k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        self.k.OpenProcess.restype = w.HANDLE
        self.k.CloseHandle.argtypes = [w.HANDLE]
        self.k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
        self.cached_hwnd = None
        self.cached_game = False
        self.cache_at = 0
        self.exclude_mouse_hwnd = exclude_mouse_hwnd or (lambda: 0)
        self.allow_world_click = allow_world_click or (lambda x, y: False)
        self.last_input_reason = ""
        self.last_mouse_event = {}
        self.u.WindowFromPoint.argtypes = [w.POINT]
        self.u.WindowFromPoint.restype = w.HWND
        self.u.GetAncestor.argtypes = [w.HWND, w.UINT]
        self.u.GetAncestor.restype = w.HWND
        self.u.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
        self.u.IsWindowVisible.argtypes = [w.HWND]
        try:
            if PATH.exists():
                self.rules = validate(json.loads(PATH.read_text(encoding="utf-8"))["mappings"])
        except OSError, ValueError, KeyError, TypeError:
            self.error = "저장된 키 설정을 불러오지 못했습니다."
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def game_foreground(self):
        hwnd = self.u.GetForegroundWindow()
        now = time.monotonic()
        if hwnd == self.cached_hwnd and now < self.cache_at:
            return self.cached_game
        self.cached_hwnd = hwnd
        self.cache_at = now + 0.2
        # Magpie publishes the original game's HWND on its scaled window.
        source = self.u.GetPropW(hwnd, "Magpie.SrcHWND") if hwnd else 0
        if source:
            hwnd = source
        pid = w.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, c.byref(pid))
        handle = self.k.OpenProcess(0x1000, False, pid.value)
        self.cached_game = False
        if handle:
            try:
                name = c.create_unicode_buffer(32768)
                size = w.DWORD(len(name))
                if self.k.QueryFullProcessImageNameW(handle, 0, name, c.byref(size)):
                    self.cached_game = Path(name.value).name.lower() == "trickster.bin"
            finally:
                self.k.CloseHandle(handle)
        return self.cached_game

    def send(self, vk, up=False):
        inp = IN(type=1)
        inp.data.ki = KI(0, self.u.MapVirtualKeyW(vk, 0), 0x8 | (2 if up else 0), 0, 0x54524B4D)
        if vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E):
            inp.data.ki.flags |= 1
        if self.u.SendInput(1, c.byref(inp), c.sizeof(inp)) != 1:
            raise c.WinError(c.get_last_error())

    def release(self):
        failed = set()
        for dst in set(self.held.values()):
            try:
                self.send(dst, True)
            except OSError:
                failed.add(dst)
        self.held = {src: dst for src, dst in self.held.items() if dst in failed}

    def set_enabled(self, value):
        self.release()
        self.enabled = bool(value) and not self.error

    def save(self, rows):
        rules = validate(rows)
        data = json.dumps({"mappings": list(rules.items())}, ensure_ascii=False, indent=2)
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(data, encoding="utf-8")
        tmp.replace(PATH)
        self.set_enabled(False)
        self.rules = rules

    def request_pause(self, reason):
        self.last_input_reason = reason
        self.pause()

    def event(self, vk, down, injected):
        if injected:
            return False
        game = self.game_foreground()
        if game and down:
            self.last_physical_input = time.monotonic()
        if vk == 0x7B and game:
            if down and not self.toggle_held:
                self.set_enabled(not self.enabled)
            self.toggle_held = down
            return True
        if vk == 0x7B and not down:
            self.toggle_held = False
        if down and game and vk in (0x0D, 0x1B):
            self.set_enabled(False)
            self.request_pause("채팅 / Esc 입력")
            return False
        modified = any(self.u.GetAsyncKeyState(v) & 0x8000 for v in (0x10, 0x11, 0x12, 0x5B, 0x5C))
        effective = self.rules.get(vk, vk) if self.enabled and not modified else vk
        if down and game and not modified and effective in (0x49, 0x4D, 0x43, 0x53, 0x4B, 0x51, 0x4F, 0x54):
            self.request_pause("메뉴 키 " + keyname(effective))
        if not down and vk in self.held:
            self.send(self.held.pop(vk), True)
            return True
        if not down:
            return False
        if not game or not self.enabled:
            return False
        if modified:
            return False
        dst = self.rules.get(vk)
        if dst is None or dst == vk:
            return False
        if down:
            self.send(dst)
            self.held[vk] = dst
            self.count += 1
        return True

    def run(self):
        self.toggle_held = False
        callback_type = c.WINFUNCTYPE(c.c_ssize_t, c.c_int, w.WPARAM, w.LPARAM)
        self.u.CallNextHookEx.argtypes = [w.HHOOK, c.c_int, w.WPARAM, w.LPARAM]
        self.u.CallNextHookEx.restype = c.c_ssize_t
        self.u.SetWindowsHookExW.argtypes = [c.c_int, callback_type, w.HINSTANCE, w.DWORD]
        self.u.SetWindowsHookExW.restype = w.HHOOK
        self.u.UnhookWindowsHookEx.argtypes = [w.HHOOK]
        self.k.GetModuleHandleW.argtypes = [w.LPCWSTR]
        self.k.GetModuleHandleW.restype = w.HMODULE

        def callback(code, msg, ptr):
            if code >= 0:
                key = c.cast(ptr, c.POINTER(KBD)).contents
                try:
                    if self.event(key.vkCode, msg in (0x100, 0x104), bool(key.flags & 0x10)):
                        return 1
                except Exception as exc:
                    self.error = str(exc)
                    self.set_enabled(False)
            return self.u.CallNextHookEx(None, code, msg, ptr)

        self.callback = callback_type(callback)
        hook = self.u.SetWindowsHookExW(13, self.callback, self.k.GetModuleHandleW(None), 0)
        if not hook:
            self.error = str(c.WinError(c.get_last_error()))
            return

        def mouse_callback(code, msg, ptr):
            if code >= 0 and msg in (0x201, 0x204):
                event = c.cast(ptr, c.POINTER(MOUSEHOOK)).contents
                if not event.flags & 1:
                    root = self.u.GetAncestor(self.u.WindowFromPoint(event.point), 2)
                    excluded = self.exclude_mouse_hwnd()
                    overlay_hit = bool(excluded and root == excluded)
                    if excluded and self.u.IsWindowVisible(excluded):
                        rect = w.RECT()
                        if self.u.GetWindowRect(excluded, c.byref(rect)):
                            overlay_hit = (
                                overlay_hit
                                or rect.left <= event.point.x < rect.right
                                and rect.top <= event.point.y < rect.bottom
                            )
                    game = self.game_foreground()
                    world_hit = bool(game and self.allow_world_click(event.point.x, event.point.y))
                    paused = should_pause_mouse(event.flags, game, overlay_hit, world_hit)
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
            return self.u.CallNextHookEx(None, code, msg, ptr)

        self.mouse_callback = callback_type(mouse_callback)
        mouse_hook = self.u.SetWindowsHookExW(14, self.mouse_callback, self.k.GetModuleHandleW(None), 0)
        self.mouse_guard_installed = bool(mouse_hook)
        try:
            msg = w.MSG()
            while not self.closed:
                while self.u.PeekMessageW(c.byref(msg), None, 0, 0, 1):
                    self.u.TranslateMessage(c.byref(msg))
                    self.u.DispatchMessageW(c.byref(msg))
                if self.held and (not self.enabled or not self.game_foreground()):
                    self.release()
                time.sleep(0.01)
        finally:
            self.release()
            self.u.UnhookWindowsHookEx(hook)
            if mouse_hook:
                self.u.UnhookWindowsHookEx(mouse_hook)

    def close(self):
        self.closed = True
        self.set_enabled(False)
        self.thread.join(timeout=1)


def show_editor(parent, mapper):
    if getattr(mapper, "editor", None) and mapper.editor.winfo_exists():
        mapper.editor.lift()
        return
    win = tk.Toplevel(parent)
    mapper.editor = win
    win.title("트릭스터 키 설정")
    win.geometry("570x550")
    frame = ttk.Frame(win, padding=15)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="트릭스터에서 누를 키 → 게임에 전달할 키", font=("Malgun Gothic", 12, "bold")).pack(
        anchor="w"
    )
    ttk.Label(frame, text="예: 1 → F1, Q → F3. Ctrl/Alt/Shift 조합은 원래대로 전달합니다.").pack(
        anchor="w", pady=6
    )
    tree = ttk.Treeview(frame, columns=("source", "target"), show="headings", height=9)
    tree.heading("source", text="내가 누를 키")
    tree.heading("target", text="게임에 전달할 키")
    tree.pack(fill="both", expand=True)
    rows = dict(mapper.rules)

    def refresh():
        tree.delete(*tree.get_children())
        for src, dst in rows.items():
            tree.insert("", "end", iid=str(src), values=(keyname(src), keyname(dst)))

    refresh()

    def capture(title, done):
        dialog = tk.Toplevel(win)
        dialog.title(title)
        dialog.geometry("350x120")
        dialog.transient(win)
        ttk.Label(dialog, text=title + "\n원하는 키를 한 번 누르세요. Esc는 취소.", padding=20).pack()
        dialog.grab_set()
        dialog.focus_force()

        def pressed(event):
            if event.keycode == 0x1B:
                dialog.destroy()
                return "break"
            if event.keycode in (0x10, 0x11, 0x12):
                return "break"
            vk = event.keycode
            dialog.destroy()
            win.after(100, lambda: done(vk))
            return "break"

        dialog.bind("<KeyPress>", pressed)

    def add():
        mapper.set_enabled(False)

        def source(src):
            def target(dst):
                try:
                    validate([(src, dst)])
                except ValueError as exc:
                    messagebox.showerror("키 설정", str(exc), parent=win)
                    return
                rows[src] = dst
                refresh()

            capture("게임에 전달할 키", target)

        capture("내가 누를 키", source)

    buttons = ttk.Frame(frame)
    buttons.pack(fill="x", pady=8)
    ttk.Button(buttons, text="키 추가 / 변경", command=add).pack(side="left")

    def remove():
        for item in tree.selection():
            rows.pop(int(item), None)
        refresh()

    ttk.Button(buttons, text="선택 해제", command=remove).pack(side="left", padx=6)

    def numbers():
        rows.update({0x31 + i: 0x70 + i for i in range(9)})
        rows.update({0x70 + i: 0x31 + i for i in range(9)})
        refresh()

    ttk.Button(buttons, text="1~9 ↔ F1~F9", command=numbers).pack(side="left")

    def save():
        try:
            mapper.save(list(rows.items()))
        except (ValueError, OSError) as exc:
            messagebox.showerror("키 설정", str(exc), parent=win)
            return
        messagebox.showinfo("키 설정", "저장했습니다. 게임에서 F12로 켜세요.", parent=win)

    ttk.Button(frame, text="설정 저장", command=save).pack(fill="x", pady=6)
    status = tk.StringVar()
    ttk.Label(frame, textvariable=status, wraplength=530).pack(anchor="w", pady=6)
    ttk.Label(
        frame,
        text="F12: 키 재지정 켜기/끄기\nEnter 또는 Esc: 재지정 해제 + 매크로 일시정지\n채팅 후 다시 F12를 눌러 켜세요. 채팅창을 마우스로 열 때는 먼저 꺼주세요.\nEnter, Esc, F10, F12는 예약 키입니다.",
        wraplength=530,
    ).pack(anchor="w")

    def poll():
        if not win.winfo_exists():
            return
        status.set(
            "오류: " + mapper.error
            if mapper.error
            else ("키 재지정 ON" if mapper.enabled else "키 재지정 OFF")
            + f" · 저장된 설정 {len(mapper.rules)}개"
        )
        win.after(200, poll)

    poll()
