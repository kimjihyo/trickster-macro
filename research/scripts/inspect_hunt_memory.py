import sys,json,struct,traceback
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.hunter import monsters,hotbar,vitals
out=base/'work/hunt-inspect.json'
try:
 hwnd,pid=find_game();g=Game(pid);s=g.state();page,slots=hotbar(g,s);mgr=g.base+0xc97fe8
 def lookup(offset,key,field):
  table,mask=struct.unpack('<II',g.read(mgr+offset,8));node=g.pointer(table+(key&mask)*4);seen=set()
  while node and node not in seen and len(seen)<256:
   seen.add(node);_,rec,node=struct.unpack('<III',g.read(node,12))
   if g.pointer(rec+field)==key:return rec+8
  return 0
 def string(ptr,size=1024):
  try:return g.read(ptr,size).split(b'\0',1)[0].decode('cp949',errors='replace') if ptr>0x10000 else ''
  except OSError:return ''
 skills=[]
 for slot in slots:
  key=slot.get('skill',0)
  if not key:continue
  p=lookup(0x3ee0,key,0xb0);raw=g.read(p,0xa8);b=lookup(0x43e0,struct.unpack_from('<I',raw,0x40)[0],0xdc)
  skills.append(dict(slot=slot['slot'],id=key,name=string(g.pointer(p+8)),description=string(g.pointer(p+0x14)),param=hex(p),raw=raw.hex(),base=hex(b),base_raw=g.read(b,0xd4).hex()))
 header=g.read(s['actor']+0x6680,0x30);ptr=struct.unpack_from('<I',header)[0];capacity=struct.unpack_from('<I',header,0x1c)[0];learned=[]
 for off in range(min(capacity,256)):
  row=g.read(ptr+off*20,20);p,key=struct.unpack_from('<II',row)
  if p and key:
   raw=g.read(p,32);extra=struct.unpack_from('<I',raw,0x18)[0]
   level=struct.unpack_from('<h',raw,0xc)[0];pp=g.read(extra,0x40);lp=struct.unpack_from('<I',pp,0x38)[0];count=struct.unpack_from('<h',pp,0x3c)[0];lr=g.read(lp+level*12,12) if lp and 0<=level<count else bytes(12);vals=struct.unpack('<III',lr);learned.append(dict(id=key,address=hex(p),raw=raw.hex(),extra=hex(extra),name=string(g.pointer(extra+8)),category=g.pointer(extra+4),level=level,level_values=vals,level_text=string(vals[0],2048),level_data=g.read(vals[2],80).hex() if vals[2]>0x10000 else ''))
 ms=monsters(g,s)
 for m in ms:
  t=struct.unpack('<H',g.read(m['actor']+0x1c0,2))[0];p=lookup(0x46c,t,0x74)
  m['template']=t;m['metadata']=g.read(p,0x6c).hex() if p else ''
  if p:m['strings']={str(off):string(g.pointer(p+off),128) for off in (4,8,12,16,20,24)}
 out.write_text(json.dumps(dict(pid=pid,base=hex(g.base),state=s,vitals=vitals(g,s),slots=slots,skills=skills,learned=learned,skill_header=header.hex(),monsters=ms),ensure_ascii=False,indent=2),encoding='utf-8');g.close()
except Exception:out.write_text(traceback.format_exc(),encoding='utf-8')

