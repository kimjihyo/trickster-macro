import sys,json,struct,traceback
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
from trickster_helper.hunt.skills import SkillBook
out=base/'work/nontarget-skill-inspect.json'
try:
 _,pid=find_game();g=Game(pid);book=SkillBook(g)
 table,mask=struct.unpack('<II',g.read(g.base+0xc97fe8+0x3ee0,8))
 if not table or mask>262143 or (mask+1)&mask:raise ValueError('Skill table validation failed')
 buckets=struct.unpack('<'+str(mask+1)+'I',g.read(table,(mask+1)*4));seen=set();matches=[]
 for node in buckets:
  while node and node not in seen and len(seen)<20000:
   seen.add(node);_,rec,node=struct.unpack('<III',g.read(node,12))
   if not rec:continue
   param=rec+8;raw=g.read(param,0x78);key,kind,name=struct.unpack_from('<III',raw)
   label=book.text(name,256);normalized=label.replace(' ','')
   if '바람의칼날' in normalized or '땅가르기' in normalized:
    matches.append(dict(id=key,name=label,description=book.text(struct.unpack_from('<I',raw,0x14)[0]),category=kind,target_mode=struct.unpack_from('<I',raw,0x48)[0],raw=raw.hex()))
 from trickster_helper.hunt.hunter import hotbar
 st=g.state();page,slots=hotbar(g,st);catalog=book.catalog(st,slots)
 out.write_text(json.dumps(dict(ok=True,pid=pid,skills=matches,scanned=len(seen),slots=slots,catalog=catalog),ensure_ascii=False,indent=2),encoding='utf-8');g.close()
except Exception:out.write_text(json.dumps(dict(ok=False,error=traceback.format_exc()),ensure_ascii=False),encoding='utf-8')
