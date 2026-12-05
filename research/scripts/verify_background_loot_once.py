from pathlib import Path
import ctypes as c,json,time,math,sys
from ctypes import wintypes as w
base=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(base/"outputs"))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.hunter import living,monsters
from trickster_helper.loot import pickup_ground_safe,ground_outside_self
from trickster_helper.navigation.geometry import safe_point,clear_of_players
u=c.WinDLL("user32",use_last_error=True)
u.PostMessageW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM]
u.GetForegroundWindow.restype=w.HWND
log=base/"outputs/trickster_drill_macro_status.json"
def status():
    for _ in range(8):
        try:return json.loads(log.read_text(encoding="utf8"))
        except ValueError:time.sleep(.02)
    raise ValueError("missing status")
def mouse_pos():
    p=w.POINT();u.GetCursorPos(c.byref(p));return p.x,p.y
def read():
    s=g.state();v=status()
    if u.GetForegroundWindow()!=fg or mouse_pos()!=start_cursor or v["running"] or v["last_stop"]!=stop or s["map_index"]!=9 or u.IsIconic(h) or time.time()-v["time"]>1.5:raise RuntimeError("foreground/cursor/scene changed")
    if any(math.dist(p,s["position"])<120 for p in g.other_characters(s)):raise RuntimeError("another character nearby")
    return s
def post(msg,wp,lp):
    if not u.PostMessageW(h,msg,wp,lp):raise c.WinError(c.get_last_error())
def trial():
    s=read()
    drops=g.ground_items(s,radius=170)
    known={(3384,472),(3384,488)}
    targets=[i for i in drops if i["position"] in known]
    if not targets:return "prior drops no longer present"
    possible=[]
    for item in targets:
        x,y=item["position"]
        for dx in range(-32,33,8):
            for dy in range(-32,33,8):
                p=(x+dx,y+dy)
                if math.hypot(dx,dy)>32:continue
                if not pickup_ground_safe(p,drops) or not ground_outside_self(p,s):continue
                if not clear_of_players(p,g.other_characters(s)):continue
                if not safe_point(p[0]-s["camera"][0],p[1]-s["camera"][1],*s["render"]):continue
                possible.append((math.hypot(dx,dy),math.dist(s["position"],p),p))
    ids={i["actor"] for i in targets}
    result["initial_drops"]=[list(i["position"]) for i in targets]
    if all(math.dist(i["position"],s["position"])>30 for i in targets):
        if not possible:return "no visible adjacent floor"
        mobs=[m for m in monsters(g,s) if living(m)]
        possible=[t for t in possible if all(not(abs(t[2][0]-m["position"][0])<36 and -72<t[2][1]-m["position"][1]<24) for m in mobs)]
        if not possible:return "floor occupied"
        _,_,p=min(possible)
        s=read();x,y=p[0]-s["camera"][0],p[1]-s["camera"][1]
        rect=w.RECT();u.GetClientRect(h,c.byref(rect))
        lp=round(x*rect.right/s["render"][0])|(round(y*rect.bottom/s["render"][1])<<16)
        result["floor"]=p
        post(0x200,0,lp);time.sleep(.06);post(0x201,1,lp);time.sleep(.075);post(0x202,0,lp)
        time.sleep(1.3)
    for _ in range(3):
        s=read();near=[i for i in g.ground_items(s,radius=64) if i["actor"] in ids]
        if not near: return "prior drops no longer present"
        distances=[round(math.dist(i["position"],s["position"]),1) for i in near]
        result.setdefault("distances",[]).append(distances)
        if min(distances)>32:return "outside pickup range"
        k=1|(u.MapVirtualKeyW(0x5a,0)<<16)
        post(0x100,0x5a,k);time.sleep(.095);post(0x101,0x5a,k|0xc0000000);result["z_count"]+=1
        time.sleep(.6)
        current={i["actor"] for i in g.ground_items(read(),radius=128)}
        if any(i["actor"] not in current for i in near):return "ground drop removed after Z; bag not measured"
    return "ground drops still present after three Z inputs"
g=None;result={"z_count":0}
try:
    h,pid=find_game();g=Game(pid);fg=u.GetForegroundWindow()
    n=c.create_unicode_buffer(128);u.GetClassNameW(fg,n,128)
    if n.value!="Notepad":raise RuntimeError("Notepad not active")
    start_cursor=mouse_pos();stop=status()["last_stop"]
    result["outcome"]=trial()
except Exception as exc:result["error"]=str(exc)
finally:
    if g:g.close()
    (base/"work"/("background-loot-%d.json"%time.time_ns())).write_text(json.dumps(result,indent=2),encoding="utf8")
