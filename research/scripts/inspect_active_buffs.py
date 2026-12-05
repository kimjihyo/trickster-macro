import sys,json,struct,traceback
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
out=base/'work/active-buff-inspect.json'
try:
 _,pid=find_game();g=Game(pid);s=g.state();raw=g.read(s['actor']+0x400,0x40);table=struct.unpack_from('<I',raw,4)[0];idx=struct.unpack_from('<i',raw,0x28)[0];rows=[];seen=set()
 while idx!=-1 and idx not in seen and len(seen)<256:
  if not 0<=idx<4096:raise ValueError(idx)
  seen.add(idx);node=g.read(table+idx*40,40);effect=struct.unpack_from('<I',node,0x14)[0]
  row=dict(index=idx,node=node.hex(),effect=hex(effect))
  if effect:
   r=g.read(effect,0x1a4);row.update(vtable=hex(struct.unpack_from('<I',r)[0]-g.base),skill=struct.unpack_from('<H',r,0x188)[0],kind=struct.unpack_from('<I',r,0x18c)[0],value=struct.unpack_from('<I',r,0x190)[0],category=struct.unpack_from('<I',r,0x194)[0],raw=r.hex())
  rows.append(row);idx=struct.unpack_from('<i',node,0x20)[0]
 from trickster_helper.hunt.skills import active_effect_skills
 out.write_text(json.dumps(dict(active=sorted(active_effect_skills(g,s)),state=s,header=raw.hex(),rows=rows),ensure_ascii=False,indent=2),encoding='utf-8')
except Exception:out.write_text(traceback.format_exc(),encoding='utf-8')
