"""One bounded test of documented window messages with live result observations."""
import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import sys
import time

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "outputs"))
from trickster_helper.engine import Game, PressureController, find_game
from trickster_helper.navigation.geometry import safe_point, clear_of_players
from trickster_helper.hunt.hunter import monsters

ui = c.WinDLL("user32", use_last_error=True)
ui.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
ui.PostMessageW.restype = w.BOOL
ui.GetForegroundWindow.restype = w.HWND
result = {"messages": [], "keys": [], "gauge": [], "focus_held": True}
log = BASE / "outputs/trickster_drill_macro_status.json"
held = False

def active_check():
    hwnd = ui.GetForegroundWindow()
    name = c.create_unicode_buffer(128)
    ui.GetClassNameW(hwnd, name, len(name))
    if name.value != "Notepad" or hwnd != note or ui.IsIconic(game_window):
        result["focus_held"] = False
        raise RuntimeError("foreground changed or game minimized")
    for _ in range(6):
        try:
            status = json.loads(log.read_text(encoding="utf-8"))
            break
        except ValueError:
            time.sleep(.01)
    else:
        raise RuntimeError("status unreadable")
    if status["running"] or time.time()-status["time"] > 1.5 or status.get("last_stop")!=initial_stop:
        raise RuntimeError("helper state changed")
    q=w.POINT()
    if not ui.GetCursorPos(c.byref(q)) or [q.x,q.y] != initial_cursor:
        raise RuntimeError("physical cursor changed")
    s = game.state()
    if s["map_index"] != first["map_index"] or s["actor"] != first["actor"]:
        raise RuntimeError("scene changed")
    return s

def send(msg, param, value):
    if not ui.PostMessageW(game_window, msg, param, value):
        raise c.WinError(c.get_last_error())
    result["messages"].append(msg)

def tap_d():
    active_check()
    scan = ui.MapVirtualKeyW(ord("D"), 0)
    data = 1 | (scan << 16)
    send(0x100, ord("D"), data)
    time.sleep(.09)
    send(0x101, ord("D"), data | 0xc0000000)

def mouse(down):
    global held
    send(0x201 if down else 0x202, int(down), click_lparam)
    held = down

def test_gauge():
    global click_lparam
    s = active_check()
    attached = "--current-gauge" in sys.argv and s["gauge_visible"]
    terrain = game.terrain(s)
    x,y = s["position"]
    players=game.other_characters(s)
    items=game.ground_items(s, radius=130)
    mobs=monsters(game,s)
    tile_x, tile_y=x//16, y//16
    goals=[((tile_x+offset)*16+8,tile_y*16+8) for offset in (-3,3,-2,2)]
    rw,rh=s["render"]
    for target in goals:
        px,py=target[0]-s["camera"][0],target[1]-s["camera"][1]
        if not (28 <= abs(target[0]-x) <= 90 and abs(target[1]-y) <= 16 and safe_point(px,py,rw,rh)):
            continue
        if not all(terrain.walkable((tx,tile_y)) for tx in range(min(tile_x,target[0]//16),max(tile_x,target[0]//16)+1)) or not clear_of_players(target,players):
            continue
        occupants=[m["position"] for m in mobs] + [i["position"] for i in items]
        if any(abs(target[0]-ox)<36 and -80<target[1]-oy<28 for ox,oy in occupants):
            continue
        break
    else:
        return "no clear short floor path"
    if attached:
        target=s["position"]
        px,py=target[0]-s["camera"][0],target[1]-s["camera"][1]
        if not safe_point(px,py,rw,rh):return "current gauge cursor outside safe area"
    rect=w.RECT()
    if not ui.GetClientRect(game_window,c.byref(rect)): raise c.WinError(c.get_last_error())
    s_now=active_check()
    if s_now["camera"]!=s["camera"] or s_now["position"]!=s["position"]:
        return "scene moved during floor selection"
    cursor_local=w.POINT(*initial_cursor)
    ui.ScreenToClient(game_window,c.byref(cursor_local))
    result["comparison"]={"camera":s["camera"],"render":s["render"],"size":[rect.right,rect.bottom],
                          "message_render":[px,py],"physical_cursor_render":[round(cursor_local.x*rw/rect.right),round(cursor_local.y*rh/rect.bottom)]}
    click_lparam=(round(py*rect.bottom/rh)<<16) | round(px*rect.right/rw)
    result["drill_target"]=target
    start=active_check()
    if not attached:
        send(0x200,0,click_lparam)
        mouse(True)
        time.sleep(.09)
        mouse(False)
    controller=PressureController()
    began=False
    retried=False
    visited=[]
    result["path"]=visited
    end=time.monotonic()+14
    while time.monotonic()<end:
        s=active_check()
        if not visited or visited[-1]!=s["position"]:visited.append(s["position"])
        row=[s["phase"],round(s["pressure"],1),round(s["progress"],1),s["life"],s["gauge_visible"]]
        if not result["gauge"] or row!=result["gauge"][-1]:result["gauge"].append(row)
        if s["gauge_visible"] or 2<=s["phase"]<=6:
            began=True
            want=controller.update(s["phase"],s["pressure"],s["band"])
            if want!=held: mouse(want)
        elif began or s["life"]!=start["life"]:
            return "gauge closed" if began else "durability changed without visible gauge"
        elif not retried and s["position"]==target and s["phase"]==0 and time.monotonic()>end-12.8:
            px,py=target[0]-s["camera"][0],target[1]-s["camera"][1]
            if safe_point(px,py,rw,rh):
                click_lparam=(round(py*rect.bottom/rh)<<16) | round(px*rect.right/rw)
                send(0x200,0,click_lparam)
                mouse(True)
                time.sleep(.09)
                mouse(False)
            retried=True
        time.sleep(.06)
    return "no gauge seen" if not began else "gauge still open at end of bounded trial"

game=None
try:
    game_window,pid=find_game()
    game=Game(pid)
    note=ui.GetForegroundWindow()
    pt=w.POINT()
    ui.GetCursorPos(c.byref(pt))
    initial_cursor=[pt.x,pt.y]
    first=game.state()
    initial_stop=json.loads(log.read_text(encoding="utf-8"))["last_stop"]
    active_check()
    if not first["drill_equipped"] or not first["life"] or first["life"]<=0:
        raise RuntimeError("drill exhausted or unequipped")
    if first["gauge_visible"] and "--current-gauge" not in sys.argv:raise RuntimeError("gauge already open")
    initial_mode=first["drill_mode"]
    result.update(start_life=first["life"],start_mode=initial_mode,start_position=first["position"])
    previous_drops={i["actor"] for i in game.ground_items(first, radius=160)}
    if "--gauge-only" in sys.argv:
        if not initial_mode:raise RuntimeError("manual drill mode is off")
    else:
        tap_d()
        for _ in range(35):
            s=active_check()
            result["keys"].append(bool(s["drill_mode"]))
            time.sleep(.05)
        if initial_mode and not active_check()["drill_mode"]:
            tap_d()
            time.sleep(.6)
    if active_check()["drill_mode"]:
        result["gauge_result"]=test_gauge()
    else:result["gauge_result"]="D did not enter drill mode"
    if held:mouse(False)
    s=active_check()
    result.update(end_life=s["life"],end_position=s["position"])
    if result.get("gauge_result")=="gauge closed":
        for _ in range(12):
            s=active_check()
            fresh=[i for i in game.ground_items(s,radius=32) if i["actor"] not in previous_drops]
            if fresh:break
            time.sleep(.1)
        if fresh and not game.other_characters(s):
            prior={i["actor"] for i in fresh}
            scan=ui.MapVirtualKeyW(ord("Z"),0)
            data=1|(scan<<16)
            send(0x100,ord("Z"),data)
            time.sleep(.09)
            send(0x101,ord("Z"),data|0xc0000000)
            time.sleep(.6)
            s=active_check()
            remaining={i["actor"] for i in game.ground_items(s,radius=64)}
            result["pickup"]={"fresh_nearby_before":len(prior),"disappeared_after_Z":len(prior-remaining),"bag_count_verified":False}
        else:
            result["pickup"]="no isolated new drop within pickup range"
    if not initial_mode and s["drill_mode"] and not s["gauge_visible"]:
        tap_d()
        time.sleep(.5)
    result["final_mode"]=active_check()["drill_mode"]
except Exception as exc:
    result["error"]=str(exc)
finally:
    if held:
        try:mouse(False)
        except OSError:pass
    if game:game.close()
    path=BASE/"work"/("background-drill-mode-%d.json"%time.time_ns())
    path.write_text(json.dumps(result,indent=2),encoding="utf-8")
