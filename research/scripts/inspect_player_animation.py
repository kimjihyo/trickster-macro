import sys,json,struct,traceback
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
out=base/'work/player-animation.json'
try:
 _,pid=find_game();g=Game(pid);s=g.state();vt=g.pointer(s['actor']);raw=g.read(s['actor'],0x1c0)
 out.write_text(json.dumps(dict(state=s,base=g.base,vtable=hex(vt-g.base+0x400000),getstate=hex(g.pointer(vt+0x74)-g.base+0x400000),raw=raw.hex()),indent=2),encoding='utf-8')
except Exception:out.write_text(traceback.format_exc(),encoding='utf-8')
