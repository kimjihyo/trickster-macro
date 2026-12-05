"""Read-only highlight overlay for this Trickster client build.

Shows only positions actually supplied to the game's item detector skill.
No process writes, injection, network requests, or automatic game input.
Run with administrator rights. Close with Ctrl+Alt+F10.
"""

import ctypes as c
from ctypes import wintypes as w
import json, struct, time, traceback
import tkinter as tk

from trickster_helper.paths import APP_DIR
from trickster_helper.win32.api import MBI, k, u
from trickster_helper.win32.process import DETECTOR_VTABLE_RVA, ROOT_RVA, SIZE_RVA, ProcessReader, find_game

HERE = APP_DIR
STATUS = HERE / "trickster_highlight_status.json"


class DetectorReader(ProcessReader):
    """Adds the item-detector scan used only by the highlight overlay."""

    def __init__(self, pid):
        super().__init__(pid)
        self.detectors = []
        self.cached_points = []
        self.cached_at = 0
        self.cached_world = None
        self.previous_timers = {}
        try:
            seed = json.loads((HERE / "trickster_detected_positions.json").read_text())
            if seed.get("pid") == pid and time.time() - seed["time"] < 180:
                self.cached_points = seed["coordinates"]
                self.cached_at = seed["time"]
                self.cached_world = seed["world"]
        except OSError, ValueError, KeyError:
            pass

    def pointer(self, address):
        return struct.unpack("<I", self.read(address, 4))[0]

    def scan(self):
        needle = struct.pack("<I", self.base + DETECTOR_VTABLE_RVA)
        found = []
        address = 0
        region = MBI()
        while address < 0x100000000 and k.VirtualQueryEx(
            self.handle, address, c.byref(region), c.sizeof(region)
        ):
            base = region.BaseAddress or 0
            if (
                region.State == 0x1000
                and region.Type == 0x20000
                and not region.Protect & 0x101
                and region.RegionSize <= 256 * 1024 * 1024
            ):
                for start in range(base, base + region.RegionSize, 1024 * 1024):
                    try:
                        data = self.read(start, min(1024 * 1024 + 3, base + region.RegionSize - start))
                    except OSError:
                        continue
                    offset = 0
                    while True:
                        offset = data.find(needle, offset)
                        if offset < 0:
                            break
                        if (start + offset) % 4 == 0:
                            found.append(start + offset)
                        offset += 1
            if not region.RegionSize:
                break
            address = base + region.RegionSize
        self.detectors = sorted(set(found))[:256]

    def snapshot(self):
        root = self.pointer(self.base + ROOT_RVA)
        world = self.pointer(self.pointer(root + 0x384))
        state = self.read(root + 0x560, 8)
        camera = struct.unpack_from("<hh", state)
        width, height = struct.unpack("<ii", self.read(self.base + SIZE_RVA, 8))
        if not (320 <= width <= 8192 and 240 <= height <= 8192):
            raise RuntimeError("Invalid render size")
        points = []
        fresh = False
        for address in self.detectors:
            try:
                obj = self.read(address, 0x370)
                if len(obj) != 0x370 or struct.unpack_from("<I", obj)[0] != self.base + DETECTOR_VTABLE_RVA:
                    continue
                count = struct.unpack_from("<i", obj, 0x1DC)[0]
                timer = struct.unpack_from("<i", obj, 0x1C0)[0]
                actor = struct.unpack_from("<I", obj, 0x19C)[0]
                previous = self.previous_timers.get(address, timer)
                self.previous_timers[address] = timer
                # A cast resets the countdown; the list remains allocated after
                # the visual effect has expired. Cache only a witnessed reset.
                if not (0 < count <= 50 and actor and 0 < timer <= 3600000):
                    continue
                if timer > previous or self.cached_world != world:
                    fresh = True
                for i in range(count):
                    x, y = struct.unpack_from("<hh", obj, 0x2A8 + 4 * i)
                    # Client offsets each detector effect by +10 pixels for its art.
                    points.append((x, y - 10))
            except OSError, struct.error:
                continue
        if points:
            self.cached_points = sorted(set(points))
            self.cached_at = time.time()
            self.cached_world = world
        if self.cached_world != world or time.time() - self.cached_at > 180:
            self.cached_points = []
        return {
            "camera": camera,
            "render_size": [width, height],
            "points": self.cached_points,
            "age_seconds": round(time.time() - self.cached_at, 1) if self.cached_points else None,
        }


def main():
    if not c.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Run this program as administrator")
    try:
        u.SetProcessDPIAware()
    except OSError:
        pass
    hwnd, pid = find_game()
    reader = DetectorReader(pid)
    reader.scan()
    root = tk.Tk()
    root.withdraw()
    root.overrideredirect(True)
    root.configure(bg="#010101")
    root.attributes("-topmost", True)
    root.attributes("-transparentcolor", "#010101")
    canvas = tk.Canvas(root, bg="#010101", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    root.update_idletasks()
    overlay = u.GetParent(root.winfo_id()) or root.winfo_id()
    style = u.GetWindowLongW(overlay, -20)
    u.SetWindowLongW(overlay, -20, style | 0x80000 | 0x20 | 0x8000000 | 0x80)
    started = time.time()
    last_scan = started
    last_status = 0

    def update():
        nonlocal last_scan, last_status
        try:
            if (
                not u.IsWindow(hwnd)
                or time.time() - started > 3600
                or all(u.GetAsyncKeyState(key) & 0x8000 for key in [0x11, 0x12, 0x79])
            ):
                reader.close()
                root.destroy()
                return
            if time.time() - last_scan > 45:
                reader.scan()
                last_scan = time.time()
            snapshot = reader.snapshot()
            now = time.time()
            if now - last_status >= 1:
                STATUS.write_text(
                    json.dumps(
                        {
                            "running": True,
                            "pid": pid,
                            "base": hex(reader.base),
                            "detector_objects": len(reader.detectors),
                            "time": now,
                            **snapshot,
                        },
                        indent=2,
                    )
                )
                last_status = now
            if u.GetForegroundWindow() != hwnd or u.IsIconic(hwnd):
                root.withdraw()
                root.after(150, update)
                return
            rect = w.RECT()
            origin = w.POINT(0, 0)
            u.GetClientRect(hwnd, c.byref(rect))
            u.ClientToScreen(hwnd, c.byref(origin))
            cw, ch = rect.right, rect.bottom
            root.geometry(f"{cw}x{ch}+{origin.x}+{origin.y}")
            root.deiconify()
            canvas.delete("all")
            rw, rh = snapshot["render_size"]
            cx, cy = snapshot["camera"]
            sx, sy = cw / rw, ch / rh
            visible = 0
            for wx, wy in snapshot["points"]:
                x, y = (wx - cx) * sx, (wy - cy) * sy
                if not (12 < x < cw - 12 and 12 < y < ch - 12):
                    continue
                visible += 1
                r = 7
                canvas.create_oval(x - r, y - r, x + r, y + r, outline="#101010", width=4)
                canvas.create_oval(x - r, y - r, x + r, y + r, outline="#ffe445", width=2)
                canvas.create_oval(x - 1, y - 1, x + 1, y + 1, fill="#ffe445", outline="")
            label = (
                f"탐지 스킬 수신 대기 · 종료 Ctrl+Alt+F10"
                if not snapshot["points"]
                else f"탐지 위치 {visible}개 · {int(snapshot['age_seconds'])}초 전 · 재탐지로 갱신"
            )
            canvas.create_rectangle(350, 3, 760, 30, fill="#19232b", outline="#ffe445")
            canvas.create_text(555, 16, fill="#ffe445", text=label, font=("Malgun Gothic", 10, "bold"))
            root.after(100, update)
        except Exception:
            STATUS.write_text(json.dumps({"running": False, "error": traceback.format_exc()}, indent=2))
            reader.close()
            root.destroy()

    update()
    root.mainloop()


def run():
    try:
        main()
    except Exception:
        STATUS.write_text(json.dumps({"running": False, "error": traceback.format_exc()}, indent=2))


if __name__ == "__main__":
    run()
