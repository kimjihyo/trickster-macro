"""Main helper window: start/stop buttons, settings, status and map preview."""

import ctypes as c
import os
import queue
import sys
import threading
import tkinter as tk
import traceback
from ctypes import wintypes as w
from tkinter import messagebox, ttk

from trickster_helper import __version__
from trickster_helper.engine import Engine
from trickster_helper.input_guard import InputGuard
from trickster_helper.logs import log, setup, write_status
from trickster_helper.paths import LOG_DIR, STATUS_FILE
from trickster_helper.ui.hunt_editor import show_hunt_editor
from trickster_helper.ui.overlay import GameOverlay
from trickster_helper.win32.api import k, u

MODE_NAMES = {"drill": "드릴", "hunt": "사냥"}


def single_instance():
    """Return a mutex handle, or None if another helper is already running."""
    k.CreateMutexW.argtypes = [c.c_void_p, w.BOOL, w.LPCWSTR]
    k.CreateMutexW.restype = w.HANDLE
    mutex = k.CreateMutexW(None, True, "Local\\TricksterMemoryDrillMacro")
    if not mutex:
        raise c.WinError(c.get_last_error())
    if c.get_last_error() == 183:
        k.CloseHandle(mutex)
        return None
    return mutex


def start_label(mode, state):
    running = state.get("running") and state.get("mode") == mode
    return f"자동 {MODE_NAMES[mode]} {'정지' if running else '시작'}"


def draw_terrain(canvas, terrain, targets):
    scale = min(640 / terrain.width, 340 / terrain.height)
    canvas.delete("all")
    # Run-length rendering keeps the map preview lightweight.
    for y in range(terrain.height):
        cells = terrain.cells[y * terrain.width : (y + 1) * terrain.width]
        start = None
        for x in range(terrain.width + 1):
            open_ = x < terrain.width and cells[x] == 0
            if open_ and start is None:
                start = x
            elif not open_ and start is not None:
                canvas.create_rectangle(
                    start * scale, y * scale, x * scale, (y + 1) * scale, fill="#284956", outline=""
                )
                start = None
    for x, y in targets[:: max(1, len(targets) // 1500)]:
        canvas.create_rectangle(
            x * scale, y * scale, x * scale + 1, y * scale + 1, fill="#37b7b2", outline=""
        )
    return scale


def draw_positions(canvas, state, scale):
    canvas.delete("hunt")
    if state.get("mode") == "hunt":
        points = [state["position"]] + [m["position"] for m in state.get("hunt_route", [])]
        if len(points) > 1:
            canvas.create_line(
                *[v / 16 * scale for p in points for v in p],
                fill="#ed91cf",
                width=2,
                dash=(4, 3),
                tags="hunt",
            )
        for m in state.get("hunt_route", []):
            hx, hy = (v / 16 * scale for v in m["position"])
            canvas.create_oval(hx - 3, hy - 3, hx + 3, hy + 3, fill="#f17879", outline="", tags="hunt")
    canvas.delete("player")
    x, y = (v / 16 * scale for v in state["position"])
    canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill="#ffcc58", outline="white", tags="player")


def metrics_text(state):
    if state.get("mode") == "hunt":
        h = state.get("health", {})
        return (
            f"사냥 {state['hunt_kills']}마리 · 수집 {state['pickups']} · 몬스터 {state.get('hunt_visible_monsters', 0)}"
            f" · HP {h.get('hp', '?')}/{h.get('max_hp', '?')} · MP {h.get('mp', '?')}/{h.get('max_mp', '?')}"
        )
    gauge = (
        f"크레이지 {state['crazy_remaining_ms'] / 1000:.1f}초"
        if state["crazy_active"]
        else f"일반 게이지 {state['pressure']:.1f}/200"
    )
    return (
        f"순회 확인 {state['surveyed_sites']:,}/{state['target_count']:,}곳 · 보류 {state['skipped']:,}곳"
        f" · 수집 {state['pickups']} · {gauge}"
    )


def open_log_folder():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    os.startfile(LOG_DIR)


def main():
    if not c.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("관리자 권한으로 실행하세요.")
    mutex = single_instance()
    if mutex is None:
        log.info("이미 실행 중인 도우미가 있어 종료합니다.")
        return
    u.SetProcessDPIAware()
    root = tk.Tk()
    root.title(f"Trickster 자동 사냥 / 드릴 v{__version__}")
    root.geometry("680x640")
    events = queue.Queue()
    engine = Engine(events)
    worker = threading.Thread(target=engine.run, name="engine", daemon=True)
    if "--drill" in sys.argv:
        engine.mode = "drill"
    if engine.mode == "drill" and "--continue-drill" in sys.argv:
        engine.commands.put(("activity", ("drill", None)))
    guard = InputGuard(
        stop=lambda reason: engine.commands.put(("stop", reason)),
        pause=lambda reason: engine.commands.put(("manual_pause", reason)),
        exclude_mouse_hwnd=lambda: engine.overlay_hwnd,
        allow_world_click=lambda x, y: bool(
            hasattr(engine, "mouse")
            and engine.last_state
            and engine.mouse.is_world_screen((x, y), engine.last_state)
        ),
    )
    engine.input_guard = guard

    frame = ttk.Frame(root, padding=14)
    frame.pack(fill="both", expand=True)
    ttk.Label(
        frame, text="자동 사냥 / 드릴 · 회복약 · 스킬 · 자동 줍기", font=("Malgun Gothic", 15, "bold")
    ).pack(anchor="w")
    ttk.Label(frame, text="게임에서 ESC를 누르면 자동 사냥 / 드릴이 종료됩니다.").pack(
        anchor="w", pady=(6, 8)
    )

    controls = ttk.Frame(frame)
    controls.pack(fill="x", pady=4)

    def activity(mode, trial=None):
        engine.commands.put(("activity", (mode, trial)))

    drill_button = ttk.Button(
        controls, text=start_label("drill", {}), command=lambda: activity("drill"), width=16
    )
    drill_button.pack(side="left")
    hunt_button = ttk.Button(
        controls, text=start_label("hunt", {}), command=lambda: activity("hunt"), width=16
    )
    hunt_button.pack(side="left", padx=6)
    ttk.Button(controls, text="3회 시범", command=lambda: activity(engine.mode, 3)).pack(side="left")
    ttk.Button(controls, text="정지", command=lambda: engine.commands.put(("pause", None))).pack(side="right")

    tools = ttk.Frame(frame)
    tools.pack(fill="x", pady=4)
    modes = ttk.Combobox(tools, values=["자동 사냥", "자동 드릴"], state="readonly", width=12)
    modes.current(1 if engine.mode == "drill" else 0)
    modes.pack(side="left")
    modes.bind(
        "<<ComboboxSelected>>",
        lambda event: engine.commands.put(("mode", "hunt" if modes.current() == 0 else "drill")),
    )
    ttk.Button(tools, text="사냥 설정", command=lambda: show_hunt_editor(root, engine)).pack(
        side="left", padx=6
    )
    overlay = GameOverlay(root, engine)
    ttk.Button(tools, text="인게임 패널 표시", command=lambda: overlay.set_visible(True)).pack(side="left")
    ttk.Button(tools, text="로그 폴더 열기", command=open_log_folder).pack(side="right")

    row = ttk.Frame(frame)
    row.pack(fill="x", pady=4)
    ttk.Label(row, text="발굴 간격 (픽셀)").pack(side="left")
    spacing = tk.IntVar(value=32)
    ttk.Spinbox(row, from_=16, to=128, increment=16, textvariable=spacing, width=5).pack(side="left", padx=8)
    ttk.Button(
        row,
        text="지도 읽기 / 경로 준비",
        command=lambda: engine.commands.put(("prepare", max(16, min(128, spacing.get())))),
    ).pack(side="left")

    message = tk.StringVar(value="연결 중…")
    ttk.Label(frame, textvariable=message, wraplength=645).pack(fill="x", pady=9)
    metrics = tk.StringVar()
    ttk.Label(frame, textvariable=metrics).pack(anchor="w")
    canvas = tk.Canvas(frame, width=640, height=350, bg="#101820", highlightthickness=0)
    canvas.pack(fill="both", expand=True, pady=8)
    ttk.Label(
        frame,
        text="다른 창으로 전환하면 자동으로 멈춥니다. 지도가 바뀌면 새 지도에서 이어갑니다.\n"
        "현재 위치에서 걸어서 갈 수 있는 영역만 순회합니다. 문제 신고 시 [로그 폴더 열기]의 파일을 보내 주세요.",
    ).pack(anchor="w")
    scale = None

    def poll():
        nonlocal scale
        while not events.empty():
            kind, value = events.get()
            if kind in ("message", "error"):
                message.set(value)
            elif kind == "open_hunt_settings":
                show_hunt_editor(root, engine)
            elif kind == "mode":
                modes.current(1 if value == "drill" else 0)
            elif kind == "terrain":
                terrain, targets, _ = value
                scale = draw_terrain(canvas, terrain, targets)
            elif kind == "state":
                overlay.update(value)
                drill_button.configure(text=start_label("drill", value))
                hunt_button.configure(text=start_label("hunt", value))
                if "position" not in value:
                    continue
                if not value["running"] and value.get("last_stop"):
                    message.set(value["last_stop"]["message"])
                metrics.set(metrics_text(value))
                if scale:
                    draw_positions(canvas, value, scale)
        root.after(60, poll)

    def close():
        guard.close()
        engine.commands.put(("close", None))
        engine.closed = True
        # Allow the worker's finally block to release any held mouse button.
        root.after(150, root.destroy)

    root.protocol("WM_DELETE_WINDOW", close)
    worker.start()
    poll()
    if "--hunt-settings" in sys.argv:
        root.after(250, lambda: show_hunt_editor(root, engine))
    try:
        root.mainloop()
    finally:
        guard.close()
        engine.closed = True
        worker.join(timeout=2)
        k.CloseHandle(mutex)
        log.info("도우미 종료")


def run():
    """Entry point. Start-up failures go to the log and a message box (no console in the exe)."""
    setup("helper")
    try:
        main()
    except Exception as exc:
        log.exception("시작 실패")
        write_status(STATUS_FILE, {"running": False, "error": traceback.format_exc()})
        try:
            messagebox.showerror("Trickster 도우미", f"{exc}\n\n로그: {LOG_DIR}")
        except tk.TclError:
            pass
