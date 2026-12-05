import sys,time,json,struct
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,Mouse,find_game
from trickster_helper.hunt.hunter import hotbar,vitals
result={}
try:
 status=json.loads((base/'outputs/trickster_drill_macro_status.json').read_text(encoding='utf-8'))
 if status.get('running'):raise RuntimeError('Macro running; skipped')
 hwnd,pid=find_game();g=Game(pid);mouse=Mouse(hwnd);s=g.state();_,slots=hotbar(g,s)
 if next((i.get('skill') for i in slots if i['slot']==8),None)!=1009:raise RuntimeError('F8 changed; skipped')
 if not mouse.foreground():raise RuntimeError('Game is not foreground; skipped')
 before=vitals(g,s);result['before']=before
 mouse.tap_key(0x77);samples=[]
 for _ in range(15):
  time.sleep(.1);ss=g.state();samples.append(dict(vitals(g,ss),phase=ss['actor_phase']))
 result['samples']=samples;result['key_only_accepted']=any(i['mp']<before['mp'] for i in samples);g.close()
except Exception as exc:result['error']=str(exc)
(base/'work/buff-key-test.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
