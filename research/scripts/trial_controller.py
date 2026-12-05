import sys,json,time,ctypes as c,traceback,math
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,Mouse,INPUT,u,find_game
cmd=base/'work/testing-command.json';response=base/'work/testing-response.json';status=base/'outputs/trickster_drill_macro_status.json'
seen=None;deadline=time.monotonic()+1200

def read_status():
 for _ in range(10):
  try:return json.loads(status.read_text(encoding='utf-8'))
  except (OSError,ValueError):time.sleep(.03)
 raise RuntimeError('No helper status')

def focus(hwnd):
 u.SetForegroundWindow.argtypes=[c.c_void_p];u.SetForegroundWindow.restype=c.c_int
 u.SetForegroundWindow(hwnd);time.sleep(.15)
 if not Mouse(hwnd).foreground():raise RuntimeError('Game not foreground; no input sent')

def chord(keys):
 held=[]
 try:
  for key in keys:
   inp=INPUT(type=1);inp.ki.wScan=u.MapVirtualKeyW(key,0);inp.ki.dwFlags=8
   if u.SendInput(1,c.byref(inp),c.sizeof(INPUT))!=1:raise c.WinError(c.get_last_error())
   held.append(key)
  time.sleep(.05)
 finally:
  for key in reversed(held):
   inp=INPUT(type=1);inp.ki.wScan=u.MapVirtualKeyW(key,0);inp.ki.dwFlags=10;u.SendInput(1,c.byref(inp),c.sizeof(INPUT))

while time.monotonic()<deadline:
 try:
  q=json.loads(cmd.read_text(encoding='utf-8'))
  if q['id']==seen:time.sleep(.05);continue
  seen=q['id'];action=q['action'];result={'id':seen,'ok':False}
  if action=='exit':break
  hwnd,pid=find_game();s=read_status()
  if action=='trial':
   if s.get('running') or s.get('mode')!='hunt':raise RuntimeError('Trial requires paused hunting mode')
   focus(hwnd);chord([0x11,0x12,0x78]);result.update(ok=True,action=action)
  elif action=='pause':
   if s.get('running'):focus(hwnd);Mouse(hwnd).tap_key(0x79)
   result.update(ok=True,action=action)
  elif action in ('snapshot','probe','approach'):
   g=Game(pid)
   try:
    st=g.state();items=g.ground_items(st,radius=None)
    near=sorted(items,key=lambda i:math.dist(i['position'],st['position']))[:20]
    for item in near:
     item['distance']=math.dist(item['position'],st['position']);item['raw']=g.read(item['actor'],0x224).hex()
    result.update(ok=True,state=st,items=near)
    if action=='approach':
     if s.get('running') or not near:raise RuntimeError('Approach requires paused helper and a drop')
     focus(hwnd)
     from trickster_helper.loot import LootApproach,pickup_ground_safe
     target=near[0];terrain=g.terrain(st);nav=LootApproach(time.monotonic());moves=[];stop=time.monotonic()+12
     while time.monotonic()<stop:
      ss=g.state();drops=g.ground_items(ss,radius=None)
      target=next((i for i in drops if i['actor']==target['actor'] and i['id']==target['id']),None)
      if target is None:break
      act,point=nav.step(time.monotonic(),ss,target,terrain,g.other_characters(ss),close=True,drops=drops)
      if act=='ready':break
      if act=='blocked':raise RuntimeError(nav.failure_reason or 'Blocked safe ground')
      if act=='move':
       def resolve():
        latest=g.state()
        if not pickup_ground_safe(point,drops):return None,None
        return point,latest
       Mouse(hwnd).click_tracked(resolve,predict=False);moves.append(point)
      time.sleep(.04)
     time.sleep(.2);ss=g.state();result.update(final_state=ss,moves=moves,final_items=g.ground_items(ss,radius=64))
    if action=='probe':
     if s.get('running') or not near or near[0]['distance']>32:raise RuntimeError('Probe requires paused helper and nearby drop')
     focus(hwnd);samples=[]
     for _ in range(3):
      Mouse(hwnd).tap_key(0x5a);time.sleep(.4);ss=g.state();samples.append(dict(state=ss,items=g.ground_items(ss,radius=64)))
     result['samples']=samples
   finally:g.close()
  else:raise RuntimeError('Unknown bounded test action')
 except FileNotFoundError:time.sleep(.05);continue
 except Exception:result={'id':seen,'ok':False,'error':traceback.format_exc()}
 try:
  tmp=response.with_suffix('.tmp');tmp.write_text(json.dumps(result,ensure_ascii=True),encoding='utf-8');tmp.replace(response)
 except OSError:pass
 time.sleep(.05)
