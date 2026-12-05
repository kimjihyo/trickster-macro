import sys,json,traceback
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.hunter import monsters
out=base/'work/ghost-check.json'
try:
 _,pid=find_game();g=Game(pid);s=g.state();m=monsters(g,s)
 out.write_text(json.dumps(dict(ghost_mode=g.read(s['actor']+0x33dc,1)[0],ghosts=[x for x in m if x['ghost']],targetable=sum(x['targetable'] for x in m)),ensure_ascii=False,indent=2),encoding='utf-8')
except Exception:out.write_text(traceback.format_exc(),encoding='utf-8')
