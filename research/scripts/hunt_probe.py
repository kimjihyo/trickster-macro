import sys,json,traceback
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.hunter import monsters,hotbar,vitals
out=Path(__file__).with_name('hunt-probe.json')
try:
 hwnd,pid=find_game();g=Game(pid);s=g.state()
 out.write_text(json.dumps(dict(state=s,monsters=monsters(g,s),hotbar=hotbar(g,s),vitals=vitals(g,s)),ensure_ascii=False,indent=2),encoding='utf-8');g.close()
except Exception:out.write_text(traceback.format_exc(),encoding='utf-8')
