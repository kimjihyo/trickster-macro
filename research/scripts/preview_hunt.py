import sys,json,time,traceback
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.hunter import monsters,hotbar,vitals
from trickster_helper.hunt.skills import SkillBook,policy,load_settings
from trickster_helper.hunt.planner import HuntPlanner
out=base/'work/hunt-preview.json'
try:
 hwnd,pid=find_game();g=Game(pid);s=g.state();terrain=g.terrain(s);page,slots=hotbar(g,s)
 catalog=SkillBook(g).catalog(s,slots);settings=load_settings();ms=monsters(g,s);planner=HuntPlanner(terrain)
 begin=time.perf_counter();chosen=planner.choose(s['position'],ms,{},time.monotonic(),settings['max_monster_hp']);elapsed=(time.perf_counter()-begin)*1000
 data=dict(pid=pid,state=s,health=vitals(g,s),monsters=len(ms),target=chosen,route=planner.route,path_cost=planner.cost,plan_ms=round(elapsed,2),visited=planner.visited,
           skills=[policy(m,settings) for m in catalog],hp_potions=sum(i.get('count',0) for i in slots if i.get('category')==10))
 out.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');g.close()
except Exception:out.write_text(traceback.format_exc(),encoding='utf-8')
