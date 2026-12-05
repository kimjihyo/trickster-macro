"""Bounded foreground-independent trial for one monster and its nearby drop."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import math,json,sys,time
base=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(base/"outputs"))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.hunter import monsters,living,vitals,hotbar,live_target_snapshot,dead_target_snapshot
from trickster_helper.hunt.skills import SkillBook,policy,load_settings,active_effect_skills
from trickster_helper.hunt.control import AimPolicy
from trickster_helper.navigation.geometry import safe_point,clear_of_players
from trickster_helper.loot import pickup_ground_safe,ground_outside_self
u=c.WinDLL("user32",use_last_error=True)
u.PostMessageW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM]
u.GetForegroundWindow.restype=w.HWND
result={"clicks":0,"keys":[],"hp_trace":[],"focus_held":True,"cursor_held":True}
log=base/"outputs"/"trickster_drill_macro_status.json"
def status():
    for _ in range(5):
        try:return json.loads(log.read_text(encoding="utf8"))
        except ValueError:time.sleep(.02)
    raise RuntimeError("missing status")
def state():
    s=g.state()
    rep=status()
    q=w.POINT();u.GetCursorPos(c.byref(q))
    if (q.x,q.y)!=cursor:
        result["cursor_held"]=False
        raise RuntimeError("work cursor changed")
    if u.GetForegroundWindow()!=fg:
        result["focus_held"]=False
        raise RuntimeError("work focus changed")
    if ui_class!="Notepad" or u.IsIconic(h) or s["drill_mode"] or rep["running"] or time.time()-rep["time"]>1.5 or rep["last_stop"]!=stop or s["map_index"]!=scene:
        raise RuntimeError("scene or helper state changed")
    health=vitals(g,s)
    if health["hp"]<=0:raise RuntimeError("player HP is zero")
    return s
def send(msg,wp,lp):
    if not u.PostMessageW(h,msg,wp,lp):raise c.WinError(c.get_last_error())
def key(vk):
    state()
    bits=1|(u.MapVirtualKeyW(vk,0)<<16)
    send(0x100,vk,bits);time.sleep(.09);send(0x101,vk,bits|0xc0000000)
    result["keys"].append(vk)
def coord(pt,s):
    x,y=pt[0]-s["camera"][0],pt[1]-s["camera"][1]
    if not safe_point(x,y,*s["render"]) or not clear_of_players(pt,g.other_characters(s)):return None
    return (round(y*r.bottom/s["render"][1])<<16)|round(x*r.right/s["render"][0])
def one_click(lp):
    send(0x200,0,lp);time.sleep(.035)
    send(0x201,1,lp);time.sleep(.065);send(0x202,0,lp)
    result["clicks"]+=1
def combat():
    s=state()
    _,slots=hotbar(g,s)
    health=vitals(g,s)
    potion=next((p for p in slots if p.get("category")==10 and p.get("count",0)>0),None)
    if potion and health["hp"]<health["max_hp"]*.65:
        key(potion["key"])
        time.sleep(.5)
        result["potion"]={"slot":potion["slot"],"before":potion["count"],"after":next((p.get("count",0) for p in hotbar(g,state())[1] if p["slot"]==potion["slot"]),0)}
    effects=active_effect_skills(g,s)
    skills=[policy(row,load_settings()) for row in SkillBook(g).catalog(s,slots)]
    buff=next((b for b in skills if b.get("enabled") and b.get("role")=="buff" and b.get("cast")=="instant" and b["id"] not in effects and b.get("slot") in range(1,9)),None)
    if buff:
        buff_key=0x70+buff["slot"]-1
        result["buff"]={"id":buff["id"],"name":buff.get("name"),"key":buff_key}
        key(buff_key)
        time.sleep(1.0)
        result["buff"]["applied"]=buff["id"] in active_effect_skills(g,state())
    aim=AimPolicy()
    s=state()
    candidates=[m for m in monsters(g,s) if living(m) and math.dist(m["position"],s["position"])<=380 and coord(aim.point(m),s) is not None and not any(math.dist(q,m["position"])<180 for q in g.other_characters(s))]
    if not candidates:
        result["outcome"]="no unobstructed trial monster"
        return
    target=min(candidates,key=lambda m:math.dist(m["position"],s["position"]))
    result["target_id"]=target["id"]
    result["initial_hp"]=target["hp"]
    existing={i["actor"] for i in g.ground_items(s,radius=640)}
    started=time.monotonic();last_click=0
    while time.monotonic()-started<13:
        s=state()
        if any(math.dist(q,s["position"])<180 for q in g.other_characters(s)):raise RuntimeError("another character nearby")
        m=live_target_snapshot(g,s,target)
        if m is None:
            result["death_verified"]=dead_target_snapshot(g,s,target) is not None
            break
        if not result["hp_trace"] or m["hp"]!=result["hp_trace"][-1]:result["hp_trace"].append(m["hp"])
        if result["clicks"]<3 and time.monotonic()-last_click>1.8:
            lp=coord(aim.point(m),s)
            if lp is not None:
                one_click(lp)
                last_click=time.monotonic()
        time.sleep(.12)
    result["damage_observed"]=any(v<target["hp"] for v in result["hp_trace"]) or bool(result.get("death_verified"))
    time.sleep(.4)
    if not result.get("death_verified"):
        result["pickup"]="no confirmed kill"
        return
    s=state()
    around=g.ground_items(s,radius=160)
    own=sorted((i for i in around if i["actor"] not in existing),key=lambda i:math.dist(i["position"],s["position"]))
    if own and math.dist(own[0]["position"],s["position"])>24:
        tx,ty=own[0]["position"]
        terrain=g.terrain(s)
        for dx,dy in [(0,24),(16,16),(-16,16),(16,0),(-16,0),(0,32)]:
            point=(tx+dx,ty+dy)
            if not pickup_ground_safe(point,around) or not ground_outside_self(point,s):continue
            if (point[0]//16,point[1]//16) not in terrain.reachable:continue
            if any(abs(point[0]-m["position"][0])<32 and -70<point[1]-m["position"][1]<20 for m in monsters(g,s) if living(m)):continue
            lp=coord(point,s)
            if lp is None:continue
            result["loot_approach"]=point
            one_click(lp)
            for _ in range(25):
                s=state()
                if math.dist(s["position"],(tx,ty))<=26:break
                time.sleep(.1)
            time.sleep(.4)
            break
    for _ in range(3):
        s=state()
        near=[i for i in g.ground_items(s,radius=32) if i["actor"] not in existing]
        if not near:break
        keys={i["actor"] for i in near}
        key(ord("Z"))
        time.sleep(.55)
        remaining={i["actor"] for i in g.ground_items(state(),radius=64)}
        result.setdefault("z_observations",[]).append([len(keys),len(keys-remaining)])
        if keys-remaining:break
    result["fresh_drop_distances"]=[round(math.dist(i["position"],s["position"])) for i in g.ground_items(s,radius=180) if i["actor"] not in existing]
g=None
try:
    h,p=find_game();g=Game(p)
    fg=u.GetForegroundWindow();name=c.create_unicode_buffer(128);u.GetClassNameW(fg,name,128);ui_class=name.value
    pt=w.POINT();u.GetCursorPos(c.byref(pt));cursor=(pt.x,pt.y)
    scene=g.state()["map_index"];stop=status()["last_stop"]
    r=w.RECT();u.GetClientRect(h,c.byref(r))
    combat()
except Exception as exc:result["error"]=repr(exc)
finally:
    if g:g.close()
    (base/"work"/("background-combat-%d.json"%time.time_ns())).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
