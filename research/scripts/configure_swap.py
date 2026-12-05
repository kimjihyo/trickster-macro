from pathlib import Path
import sys,json
sys.path.insert(0,'outputs')
from trickster_helper.keymap import PATH,validate
for name in ['trickster_helper.engine.py','trickster_helper.hunt.hunter.py']:
 p=Path('outputs')/name;s=p.read_text(encoding='utf-8')
 for old,new in [('F9:','Ctrl+Alt+F9:'),('F9로','Ctrl+Alt+F9로'),('F9 ','Ctrl+Alt+F9 ')]:s=s.replace(old,new)
 p.write_text(s,encoding='utf-8')
rows={}
if PATH.exists():rows=validate(json.loads(PATH.read_text(encoding='utf-8'))['mappings'])
rows.update({0x31+i:0x70+i for i in range(9)})
rows.update({0x70+i:0x31+i for i in range(9)})
validate(list(rows.items()))
PATH.write_text(json.dumps({'mappings':list(rows.items())},ensure_ascii=False,indent=2),encoding='utf-8')
print('Saved mappings:',len(rows))
