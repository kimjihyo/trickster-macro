import sys,json,struct,traceback,time,math
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.hunter import monsters
out=base/'work/render-inspect.json'
try:
 _,pid=find_game();g=Game(pid);s=g.state();rows=[]
 for m in monsters(g,s)[:8]:
  ptr=g.pointer(m['actor']+0x1a8);raw=g.read(ptr,0x160);vt=struct.unpack_from('<I',raw)[0]
  rows.append(dict(mob=m,render=ptr,vtable=hex(vt-g.base+0x400000),methods=[hex(x-g.base+0x400000) for x in struct.unpack('<20I',g.read(vt,80))],actor_raw=g.read(m['actor'],0x1b0).hex(),render_raw=raw.hex()))
 samples=[]
 for _ in range(30):
  for row in rows:
   actor=row['mob']['actor'];nav=g.pointer(row['render']+0x30)
   logical=struct.unpack('<hh',g.read(actor+0x6c,4));actual=struct.unpack('<ff',g.read(nav+0x30,8)) if nav else None
   samples.append(dict(actor=actor,logical=logical,render_float=actual,time=time.perf_counter()))
  time.sleep(.02)
 out.write_text(json.dumps(dict(state=s,rows=rows,samples=samples),indent=2),encoding='utf-8')
except Exception:out.write_text(traceback.format_exc(),encoding='utf-8')
