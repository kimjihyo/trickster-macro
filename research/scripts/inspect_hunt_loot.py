import sys,json,struct,traceback
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
out=base/'work/hunt-loot-inspect.json';result={}
try:
 hwnd,pid=find_game();g=Game(pid);s=g.state();items=g.ground_items(s,radius=None);outitems=[]
 for i in items:
  if abs(i['position'][0]-1832)>200 or abs(i['position'][1]-1544)>200:continue
  actor=i['actor'];item=g.pointer(actor+0x220);data=g.read(item,0x40);p=g.pointer(item+0x24)
  try:name=g.read(g.pointer(p+0x14),256).split(b'\0',1)[0].decode('cp949',errors='replace')
  except Exception:name=''
  outitems.append(dict(i,item=hex(item),param=hex(p),name=name,item_data=data.hex(),actor_data=g.read(actor,0x224).hex()))
 result=dict(state=s,items=outitems,all_items=len(items));g.close()
except Exception:result['error']=traceback.format_exc()
out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
