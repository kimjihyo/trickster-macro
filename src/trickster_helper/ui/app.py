"""Main helper window."""

import ctypes as c
import json
import queue
import sys
import threading
import tkinter as tk
import traceback
from ctypes import wintypes as w
from tkinter import ttk

from trickster_helper.engine import LOG, Engine
from trickster_helper.keymap import KeyMapper, show_editor
from trickster_helper.ui.hunt_editor import show_hunt_editor
from trickster_helper.ui.overlay import GameOverlay
from trickster_helper.win32.api import k, u


def main():
    if not c.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("관리자 권한으로 실행하세요.")
    k.CreateMutexW.argtypes = [c.c_void_p, w.BOOL, w.LPCWSTR]
    k.CreateMutexW.restype = w.HANDLE
    mutex = k.CreateMutexW(None, True, "Local\\TricksterMemoryDrillMacro")
    if not mutex:
        raise c.WinError(c.get_last_error())
    if c.get_last_error() == 183:
        k.CloseHandle(mutex)
        return
    u.SetProcessDPIAware()
    root = tk.Tk()
    root.title("Trickster 자동 사냥 / 드릴 — 메모리 기반")
    root.geometry("680x610")
    events = queue.Queue()
    engine = Engine(events)
    worker = threading.Thread(target=engine.run, daemon=True)
    if "--drill" in sys.argv:
        engine.mode = "drill"
    if engine.mode == "drill" and "--continue-drill" in sys.argv:
        engine.commands.put(("activity", ("drill", None)))
    keymapper = KeyMapper(
        lambda: engine.commands.put(("manual_pause", None)),
        lambda: engine.overlay_hwnd,
        lambda x, y: bool(
            hasattr(engine, "mouse")
            and engine.last_state
            and engine.mouse.is_world_screen((x, y), engine.last_state)
        ),
    )
    engine.keymapper = keymapper
    if "--keys-on" in sys.argv:
        keymapper.set_enabled(True)
    frame = ttk.Frame(root, padding=14)
    frame.pack(fill="both", expand=True)
    ttk.Label(
        frame, text="자동 사냥 / 드릴 · 회복약 · 스킬 · 자동 줍기", font=("Malgun Gothic", 15, "bold")
    ).pack(anchor="w")
    ttk.Label(frame, text="게임에서 Ctrl+Alt+F9로 3회 확인 / Ctrl+Alt+F8 연속 실행 · F10 정지").pack(
        anchor="w", pady=8
    )
    modes = ttk.Combobox(frame, values=["자동 사냥", "자동 드릴"], state="readonly", width=18)
    modes.current(1 if engine.mode == "drill" else 0)
    modes.pack(anchor="w", pady=4)
    modes.bind(
        "<<ComboboxSelected>>",
        lambda event: engine.commands.put(("mode", "hunt" if modes.current() == 0 else "drill")),
    )
    ttk.Button(frame, text="키 설정 — 원하는 키로 변경", command=lambda: show_editor(root, keymapper)).pack(
        anchor="w", pady=4
    )
    ttk.Button(
        frame, text="사냥 설정 — 동선 / 공격 / 버프", command=lambda: show_hunt_editor(root, engine)
    ).pack(anchor="w", pady=3)
    overlay = GameOverlay(root, engine)
    ttk.Button(frame, text="인게임 토글 패널 표시", command=lambda: overlay.set_visible(True)).pack(
        anchor="w", pady=3
    )
    row = ttk.Frame(frame)
    row.pack(fill="x")
    ttk.Label(row, text="발굴 간격 (픽셀)").pack(side="left")
    spacing = tk.IntVar(value=32)
    ttk.Spinbox(row, from_=16, to=128, increment=16, textvariable=spacing, width=5).pack(side="left", padx=8)
    ttk.Button(
        row,
        text="지도 읽기 / 경로 준비",
        command=lambda: engine.commands.put(("prepare", max(16, min(128, spacing.get())))),
    ).pack(side="left")
    ttk.Button(row, text="정지 (F10)", command=lambda: engine.commands.put(("pause", None))).pack(
        side="right"
    )
    message = tk.StringVar(value="연결 중…")
    ttk.Label(frame, textvariable=message, wraplength=645).pack(fill="x", pady=9)
    metrics = tk.StringVar()
    ttk.Label(frame, textvariable=metrics).pack(anchor="w")
    canvas = tk.Canvas(frame, width=640, height=350, bg="#101820", highlightthickness=0)
    canvas.pack(fill="both", expand=True, pady=8)
    ttk.Label(
        frame,
        text="Ctrl+Alt+F8 시작/일시정지 · Ctrl+Alt+F9 3회 시범 · F10 긴급정지 · 다른 창 전환 시 자동 정지\n지도 변경 시 정지합니다. 현재 위치에서 걸어서 갈 수 있는 영역만 순회합니다.",
    ).pack(anchor="w")
    terrain = None
    drawscale = 1

    def poll():
        nonlocal terrain, drawscale
        while not events.empty():
            kind, value = events.get()
            if kind in ("message", "error"):
                message.set(value)
            elif kind == "open_hunt_settings":
                show_hunt_editor(root, engine)
            elif kind == "mode":
                modes.current(1 if value == "drill" else 0)
            elif kind == "terrain":
                terrain, targets, pos = value
                drawscale = min(640 / terrain.width, 340 / terrain.height)
                canvas.delete("all")
                # Run-length rendering keeps the map preview lightweight.
                for y in range(terrain.height):
                    rowcells = terrain.cells[y * terrain.width : (y + 1) * terrain.width]
                    start = None
                    for x in range(terrain.width + 1):
                        open_ = x < terrain.width and rowcells[x] == 0
                        if open_ and start is None:
                            start = x
                        elif not open_ and start is not None:
                            canvas.create_rectangle(
                                start * drawscale,
                                y * drawscale,
                                x * drawscale,
                                (y + 1) * drawscale,
                                fill="#284956",
                                outline="",
                            )
                            start = None
                for x, y in targets[:: max(1, len(targets) // 1500)]:
                    canvas.create_rectangle(
                        x * drawscale,
                        y * drawscale,
                        x * drawscale + 1,
                        y * drawscale + 1,
                        fill="#37b7b2",
                        outline="",
                    )
            elif kind == "state":
                overlay.update(value)
                if "position" not in value:
                    continue
                if not value["running"] and value.get("last_stop"):
                    message.set(value["last_stop"]["message"])
                mode = (
                    f"크레이지 {value['crazy_remaining_ms'] / 1000:.1f}초"
                    if value["crazy_active"]
                    else f"일반 게이지 {value['pressure']:.1f}/200"
                )
                metrics.set(
                    f"순회 확인 {value['surveyed_sites']:,}/{value['target_count']:,}곳 · 보류 {value['skipped']:,}곳 · 수집 {value['pickups']} · {mode}"
                )
                if value.get("mode") == "hunt":
                    h = value.get("health", {})
                    metrics.set(
                        f"사냥 {value['hunt_kills']}마리 · 수집 {value['pickups']} · 몬스터 {value.get('hunt_visible_monsters', 0)} · HP {h.get('hp', '?')}/{h.get('max_hp', '?')} · MP {h.get('mp', '?')}/{h.get('max_mp', '?')}"
                    )
                if terrain:
                    canvas.delete("hunt")
                    if value.get("mode") == "hunt":
                        points = [value["position"]] + [m["position"] for m in value.get("hunt_route", [])]
                        if len(points) > 1:
                            canvas.create_line(
                                *[v / 16 * drawscale for p in points for v in p],
                                fill="#ed91cf",
                                width=2,
                                dash=(4, 3),
                                tags="hunt",
                            )
                        for m in value.get("hunt_route", []):
                            hx, hy = (v / 16 * drawscale for v in m["position"])
                            canvas.create_oval(
                                hx - 3, hy - 3, hx + 3, hy + 3, fill="#f17879", outline="", tags="hunt"
                            )
                    canvas.delete("player")
                    x, y = value["position"]
                    x = x / 16 * drawscale
                    y = y / 16 * drawscale
                    canvas.create_oval(
                        x - 4, y - 4, x + 4, y + 4, fill="#ffcc58", outline="white", tags="player"
                    )
        root.after(60, poll)

    def close():
        keymapper.close()
        engine.commands.put(("close", None))
        engine.closed = True
        # Allow the worker's finally block to release any held mouse button.
        root.after(150, root.destroy)

    root.protocol("WM_DELETE_WINDOW", close)
    worker.start()
    poll()
    if "--keys" in sys.argv:
        root.after(250, lambda: show_editor(root, keymapper))
    if "--hunt-settings" in sys.argv:
        root.after(250, lambda: show_hunt_editor(root, engine))
    try:
        root.mainloop()
    finally:
        keymapper.close()
        engine.closed = True
        worker.join(timeout=2)
        k.CloseHandle(mutex)


def run():
    """Entry point: record start-up failures where the status file is read."""
    try:
        main()
    except Exception:
        LOG.write_text(
            json.dumps({"running": False, "error": traceback.format_exc()}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
