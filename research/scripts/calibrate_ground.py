import sys,time,json,math,traceback
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,Mouse,find_game,u
from trickster_helper.hunt.hunter import vitals
from trickster_helper.loot import pickup_ground_safe
from trickster_helper.hunt.control import line_clear
out=base/'work/ground-calibration.json'
try:
 status=json.loads((base/'outputs/trickster_drill_macro_status.json').read_text(encoding='utf-8'))
 if status.get('running'):raise RuntimeError('Helper must be paused')
 hwnd,pid=find_game();g=Game(pid);m=Mouse(hwnd);u.SetForegroundWindow(hwnd);time.sleep(.15)
 if not m.foreground():raise RuntimeError('Foreground unavailable')
 terrain=g.terrain(g.state());rows=[]
 for dx,dy in [(80,0),(-80,0),(0,-80),(0,80)]:
  s=g.state();h=vitals(g,s)
  if h['hp']<h['max_hp']*.3:break
  point=(s['position'][0]+dx,s['position'][1]+dy);drops=g.ground_items(s,radius=None)
  if not line_clear(terrain,tuple(v//16 for v in s['position']),tuple(v//16 for v in point)) or not pickup_ground_safe(point,drops):continue
  m.click_tracked(lambda:(point,g.state()),predict=False);time.sleep(1.1);after=g.state()
  rows.append(dict(before=s['position'],intended=point,after=after['position'],error=math.dist(point,after['position']),phase=after['actor_phase'],camera=s['camera']))
 out.write_text(json.dumps(dict(ok=True,rows=rows),indent=2),encoding='utf-8')
except Exception:out.write_text(traceback.format_exc(),encoding='utf-8')
