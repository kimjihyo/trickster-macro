import json,traceback
from pathlib import Path
try:
    import ctypes as c
    from ctypes import wintypes as w
    import sys, time, json
    from pathlib import Path
    
    root = Path(r"C:\Users\Jihyo\Documents\Codex\2026-11-21\tr")
    
    u = c.WinDLL("user32", use_last_error=True)
    u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    u.PostMessageW.restype = w.BOOL
    u.GetForegroundWindow.restype = w.HWND
    h=853604
    pid_value=w.DWORD()
    u.GetWindowThreadProcessId(h,c.byref(pid_value))
    pid=pid_value.value
    if pid != 12008: raise RuntimeError("target process changed")
    log = root / "outputs" / "trickster_drill_macro_status.json"
    def state():
        for _ in range(12):
            try:
                s = json.loads(log.read_text(encoding="utf8"))
                if 0 <= time.time() - s["time"] < 1.5:
                    return s
            except (ValueError, OSError):
                pass
            time.sleep(.04)
        raise RuntimeError("stale telemetry")
    def cursor():
        q = w.POINT()
        if not u.GetCursorPos(c.byref(q)): raise c.WinError(c.get_last_error())
        return [q.x, q.y]
    def check(s):
        if (s["running"] or s["drill_mode"] or s["gauge_visible"] or s["mouse_held"] or s["map_index"] != 219
            or s["camera"] != [1320,1944] or s["position"] != [1832,2328] or s["render"] != [1024,768]):
            raise RuntimeError("scene changed before trial")
    expected = u.GetForegroundWindow()
    for _ in range(240):
        expected=u.GetForegroundWindow()
        if expected==198986: break
        time.sleep(.125)
    if expected != 198986 or u.IsIconic(h): raise RuntimeError("Notepad is not foreground or game minimized")
    r = w.RECT()
    if not u.GetClientRect(h, c.byref(r)): raise c.WinError(c.get_last_error())
    start = cursor()
    for _ in range(8):
        check(state())
        if u.GetForegroundWindow() != expected or cursor() != start: raise RuntimeError("input changed before trial")
        time.sleep(.12)
    # Empty floor selected from the current screen; render units to client units.
    x,y = round(416*r.right/1024), round(384*r.bottom/768)
    lp = (y << 16) | x
    result = {"foreground":"Notepad","subject_pid":pid,"map_index":219,"start":[1832,2328],"goal":[1736,2328],"client_size":[r.right,r.bottom],"client_click":[x,y],"messages":[]}
    def post(name,msg,key):
        c.set_last_error(0)
        ok = u.PostMessageW(h,msg,key,lp)
        result["messages"].append([name,bool(ok),c.get_last_error()])
        return bool(ok)
    if post("move",0x200,0):
        time.sleep(.07)
        check(state())
        if u.GetForegroundWindow() == expected and cursor()==start and post("left_down",0x201,1):
            time.sleep(.09)
            post("left_up",0x202,0)
    samples=[]; focus_ok=True; cursor_ok=True; still_idle=True
    for _ in range(32):
        s=state();samples.append((s["time"],s["position"],s["actor_phase"],s["phase"]))
        focus_ok &= u.GetForegroundWindow()==expected
        cursor_ok &= cursor()==start
        still_idle &= not s["running"] and s["map_index"]==219
        time.sleep(.125)
    result.update(sample_count=len({s[0] for s in samples}),positions=sorted({tuple(s[1]) for s in samples}),focus_held=focus_ok,cursor_held=cursor_ok,helper_idle=still_idle,elapsed_s=round(samples[-1][0]-samples[0][0],2),actor_phases=sorted({s[2] for s in samples}))
    print(json.dumps(result))
    (root/"work"/"background-floor-click-equal-integrity.json").write_text(json.dumps(result,indent=2),encoding="utf8")
    
except Exception:
    Path(r"C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\work\background-floor-click-error.txt").write_text(traceback.format_exc(),encoding="utf8")

