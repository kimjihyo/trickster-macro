"""Read-only live verification; never creates Mouse or sends input."""
import sys,json,time,traceback
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.hunter import hotbar,monsters,living
from trickster_helper.hunt.skills import SkillBook,policy,load_settings
from trickster_helper.hunt.planner import HuntPlanner
from trickster_helper.hunt.area import plan_cast
out=base/'work/ground-plan-verification.json';g=None
try:
    _,pid=find_game();g=Game(pid);state=g.state();terrain=g.terrain(state)
    _,slots=hotbar(g,state);skills=[policy(s,load_settings()) for s in SkillBook(g).catalog(state,slots)]
    mobs=monsters(g,state);target=HuntPlanner(terrain).choose(state['position'],mobs,{},time.monotonic())
    plans=[]
    for skill in skills:
        if not skill['enabled'] or skill['role']!='attack':continue
        start=time.perf_counter();plan=plan_cast(skill,state,mobs,target,terrain,require_target=True)
        plans.append(dict(id=skill['id'],name=skill['name'],cast=skill['cast'],planning_ms=round((time.perf_counter()-start)*1000,3),plan=plan))
    result=dict(ok=True,pid=pid,position=state['position'],camera=state['camera'],map_index=state['map_index'],monsters=sum(living(m) for m in mobs),target=target,skills=plans,input_sent=False)
except Exception:result=dict(ok=False,error=traceback.format_exc(),input_sent=False)
finally:
    if g:g.close()
out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
