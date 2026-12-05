import json,time
from pathlib import Path
base=Path(__file__).resolve().parents[1];status=base/'outputs/trickster_drill_macro_status.json';command=base/'work/testing-command.json';response=base/'work/testing-response.json';out=base/'work/loot-repeat-summary.json'
rows=[]
def read(p):
 for _ in range(20):
  try:return json.loads(p.read_text(encoding='utf-8'))
  except (OSError,ValueError):time.sleep(.03)
 raise RuntimeError('Status unavailable')
for run in range(1,4):
 before=read(status)
 if before.get('running'):raise RuntimeError('Expected paused helper')
 ident=time.time_ns();started=time.monotonic();command.write_text(json.dumps(dict(id=ident,action='trial')),encoding='utf-8')
 deadline=started+5
 while time.monotonic()<deadline:
  r=read(response)
  if r.get('id')==ident:break
  time.sleep(.05)
 if not r.get('ok') or r.get('id')!=ident:raise RuntimeError(str(r))
 saw_running=False
 while time.monotonic()-started<190:
  state=read(status)
  if state.get('running'):saw_running=True
  if saw_running and not state.get('running'):break
  time.sleep(.2)
 record=dict(run=run,elapsed=round(time.monotonic()-started,2),kills=state.get('hunt_kills',0)-before.get('hunt_kills',0),
             pickups=state.get('pickups',0)-before.get('pickups',0),z=state.get('pickup_keys',0)-before.get('pickup_keys',0),
             skipped=state.get('loot_skipped',0)-before.get('loot_skipped',0),stop=state.get('last_stop'),error=state.get('error'))
 rows.append(record);out.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(record,ensure_ascii=True),flush=True)
 if state.get('running') or record['error'] or '시범 완료' not in (record['stop'] or {}).get('message',''):break
