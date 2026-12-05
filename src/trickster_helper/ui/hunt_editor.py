"""Hunting settings embedded in the existing helper window."""

import tkinter as tk
from tkinter import messagebox, ttk

from trickster_helper.hunt.settings import load_settings, policy, save_settings

LABELS = {
    "unknown": "미확인",
    "attack": "공격",
    "buff": "버프",
    "heal": "회복",
    "passive": "패시브",
    "off": "사용 안 함",
    "auto": "자동 분류",
}
REVERSE = {v: k for k, v in LABELS.items()}
CAST_LABELS = {
    "auto": "자동 판별",
    "target": "몬스터 선택",
    "instant": "키만 누르기",
    "ground": "지면 지정",
    "self": "내 캐릭터 클릭",
}
CAST_REVERSE = {v: k for k, v in CAST_LABELS.items()}


def show_hunt_editor(parent, engine):
    try:
        _show_hunt_editor(parent, engine)
        engine.hunt_editor_error = ""
    except Exception as exc:
        engine.hunt_editor_error = str(exc)
        engine.notify("사냥 설정 창 오류: " + str(exc))


def _show_hunt_editor(parent, engine):
    old = getattr(engine, "hunt_editor", None)
    if old and old.winfo_exists():
        old.lift()
        return
    win = tk.Toplevel(parent)
    engine.hunt_editor = win
    win.title("자동 사냥 설정 — 동선 / 공격 / 버프")
    win.geometry("980x790")
    engine.hunt_editor_open = True

    def destroyed(event):
        if event.widget == win:
            engine.hunt_editor_open = False

    win.bind("<Destroy>", destroyed)
    frame = ttk.Frame(win, padding=14)
    frame.pack(fill="both", expand=True)
    settings = load_settings()
    catalog = {}
    seen = None
    ttk.Label(
        frame,
        text="몬스터 위치와 이동 가능한 최단 경로를 기준으로 사냥합니다.",
        font=("Malgun Gothic", 12, "bold"),
    ).pack(anchor="w")
    ttk.Label(
        frame,
        text="목표를 처치할 때까지 유지하며, 다음 대상까지의 이동 거리도 함께 고려합니다. 몬스터 정보가 없으면 넓은 간격으로 맵을 탐색합니다.",
        wraplength=890,
    ).pack(anchor="w", pady=5)
    general = ttk.Frame(frame)
    general.pack(fill="x", pady=5)
    basic = tk.BooleanVar(value=settings["basic_attack"])
    ttk.Checkbutton(general, text="기본 공격 함께 사용", variable=basic).pack(side="left")
    fields = {}
    for name, label in [
        ("hp_percent", "HP 약 사용 %"),
        ("mp_percent", "MP 약 사용 %"),
        ("mp_reserve_percent", "스킬용 MP 보존 %"),
    ]:
        ttk.Label(general, text=label).pack(side="left", padx=(10, 3))
        v = tk.DoubleVar(value=settings[name])
        fields[name] = v
        ttk.Spinbox(general, from_=0, to=100, increment=5, textvariable=v, width=5).pack(side="left")
    filterrow = ttk.Frame(frame)
    filterrow.pack(fill="x", pady=5)
    ttk.Label(filterrow, text="대상 최대 HP (0: 제한 없음)").pack(side="left")
    maximum = tk.IntVar(value=settings["max_monster_hp"])
    ttk.Spinbox(filterrow, from_=0, to=10000000, increment=1000, textvariable=maximum, width=10).pack(
        side="left", padx=5
    )
    weak = tk.BooleanVar(value=settings["prefer_weak"])
    ttk.Checkbutton(filterrow, text="HP 낮은 대상 우선", variable=weak).pack(side="left", padx=8)
    ttk.Button(
        filterrow,
        text="현재 스킬 정보 다시 읽기",
        command=lambda: engine.commands.put(("hunt_refresh", None)),
    ).pack(side="right")
    columns = ("slot", "name", "level", "kind", "role", "cast", "enabled", "interval", "range")
    tree = ttk.Treeview(frame, columns=columns, show="headings", height=10)
    tree.pack(fill="both", expand=True, pady=8)
    for key, title, width in zip(
        columns,
        ["게임 키", "스킬", "레벨", "읽은 분류", "사용 유형", "입력 방식", "사용", "간격(초)", "거리(px)"],
        [60, 145, 40, 60, 65, 110, 40, 70, 65],
        strict=True,
    ):
        tree.heading(key, text=title)
        tree.column(key, width=width, stretch=key == "name")
    detail = tk.StringVar(value="스킬 정보를 읽고 있습니다.")
    ttk.Label(frame, textvariable=detail, wraplength=885).pack(fill="x", pady=5)
    row = ttk.Frame(frame)
    row.pack(fill="x", pady=5)
    enabled = tk.BooleanVar(value=True)
    ttk.Checkbutton(row, text="사용", variable=enabled).pack(side="left")
    role = tk.StringVar(value="자동 분류")
    ttk.Combobox(
        row,
        textvariable=role,
        values=["자동 분류", "공격", "버프", "패시브", "사용 안 함"],
        state="readonly",
        width=11,
    ).pack(side="left", padx=6)
    interval = tk.DoubleVar(value=5)
    reach = tk.DoubleVar(value=80)
    for title, var, start, end, width in [("간격", interval, 0.5, 3600, 7), ("거리", reach, 24, 500, 6)]:
        ttk.Label(row, text=title).pack(side="left", padx=(7, 2))
        ttk.Spinbox(
            row, from_=start, to=end, increment=0.5 if title == "간격" else 1, textvariable=var, width=width
        ).pack(side="left")
    target = tk.StringVar(value="자동 판별")
    ttk.Combobox(
        row, textvariable=target, values=list(CAST_LABELS.values()), state="readonly", width=14
    ).pack(side="left", padx=6)
    extra = ttk.Frame(frame)
    extra.pack(fill="x", pady=3)
    animation = tk.DoubleVar(value=1.2)
    ttk.Label(extra, text="공격 동작 대기(초)").pack(side="left")
    ttk.Spinbox(extra, from_=0, to=10, increment=0.1, textvariable=animation, width=6).pack(
        side="left", padx=6
    )
    radius = tk.DoubleVar(value=96)
    minimum = tk.IntVar(value=1)
    ttk.Label(extra, text="범위 반경(px)").pack(side="left", padx=(12, 3))
    ttk.Spinbox(extra, from_=16, to=500, increment=8, textvariable=radius, width=6).pack(side="left")
    ttk.Label(extra, text="최소 대상 수").pack(side="left", padx=(12, 3))
    ttk.Spinbox(extra, from_=1, to=20, textvariable=minimum, width=4).pack(side="left")

    def refresh():
        selected = tree.selection()
        tree.delete(*tree.get_children())
        for key, meta in sorted(
            catalog.items(), key=lambda item: (item[1].get("slot") or float("inf"), item[0])
        ):
            p = policy(meta, settings)
            tree.insert(
                "",
                "end",
                iid=str(key),
                values=(
                    f"F{p['slot']}" if p["slot"] else "미등록",
                    p["name"],
                    p["level"],
                    LABELS.get(p["kind"], "미확인"),
                    LABELS.get(p["role"], "미확인"),
                    CAST_LABELS.get(p["cast"], "미확인"),
                    "ON" if p["enabled"] else "OFF",
                    p["interval"],
                    p["range"],
                ),
            )
        if selected and tree.exists(selected[0]):
            tree.selection_set(selected[0])

    def choose(event=None):
        selected = tree.selection()
        if not selected:
            return
        key = int(selected[0])
        meta = catalog[key]
        p = policy(meta, settings)
        override = settings["skills"].get(str(key), {})
        enabled.set(p["enabled"])
        role.set(LABELS.get(override.get("role", "auto"), "자동 분류"))
        interval.set(p["interval"])
        reach.set(p["range"])
        target.set(CAST_LABELS[override.get("cast", "auto")])
        animation.set(p["animation"])
        radius.set(p["radius"])
        minimum.set(p["min_targets"])
        detail.set(
            meta.get("description", "")
            + (" — 패시브는 자동 입력하지 않습니다." if meta["kind"] == "passive" else "")
        )

    tree.bind("<<TreeviewSelect>>", choose)

    def apply_row():
        selected = tree.selection()
        if not selected:
            return
        key = str(selected[0])
        settings["skills"][key] = {
            "enabled": enabled.get(),
            "role": REVERSE.get(role.get(), "auto"),
            "interval": interval.get(),
            "range": reach.get(),
            "animation": animation.get(),
            "cast": CAST_REVERSE.get(target.get(), "auto"),
            "radius": radius.get(),
            "min_targets": minimum.get(),
            "target": settings["skills"]
            .get(key, {})
            .get("target", "instant" if catalog[int(key)].get("target_mode") == 0 else "self"),
        }
        refresh()

    ttk.Button(row, text="선택 스킬 반영", command=apply_row).pack(side="right")
    ttk.Label(
        frame,
        text="사용 가능한 스킬은 게임 퀵슬롯 앞번호부터 시전합니다. 스킬 순서는 게임에서 배치를 바꿔 조절하세요.\n간격은 최소 사용 간격이며, 거리와 범위 반경은 실제 게임에 맞춰 조정하세요.\n패시브와 퀵슬롯 미등록 스킬은 자동 사용하지 않습니다.",
        wraplength=890,
    ).pack(anchor="w", pady=7)
    status = tk.StringVar()
    ttk.Label(frame, textvariable=status, wraplength=890).pack(anchor="w", pady=4)

    def save():
        try:
            apply_row()
            settings["basic_attack"] = basic.get()
            settings["prefer_weak"] = weak.get()
            settings["max_monster_hp"] = maximum.get()
            for key, value in fields.items():
                settings[key] = value.get()
            saved = save_settings(settings)
            engine.commands.put(("hunt_apply", saved))
        except (ValueError, tk.TclError, OSError) as exc:
            messagebox.showerror("사냥 설정", str(exc), parent=win)
            return
        status.set("저장했습니다. 사냥은 정지 상태입니다. 게임 오버레이에서 사냥 시작을 누르세요.")

    ttk.Button(frame, text="사냥 설정 저장", command=save).pack(fill="x", pady=4)

    def poll():
        nonlocal catalog, seen
        if not win.winfo_exists():
            return
        data = engine.hunter.skill_catalog
        stamp = tuple((s["id"], s.get("slot"), s.get("level")) for s in data)
        if stamp != seen:
            catalog = {s["id"]: s for s in data}
            seen = stamp
            refresh()
        slots = getattr(engine.hunter, "slots", [])
        hp = sum(s.get("count", 0) for s in slots if s.get("category") == 10)
        mp = sum(s.get("count", 0) for s in slots if s.get("category") == 11)
        if not engine.running:
            status.set(f"등록된 HP 회복약 {hp}개 · MP 회복약 {mp}개 / 현재 사냥 정지")
        win.after(400, poll)

    engine.commands.put(("hunt_refresh", None))
    poll()
