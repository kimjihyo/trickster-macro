import sys,json,struct
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game
hwnd,pid=find_game();g=Game(pid);s=g.state();actor=s['actor'];cached=g.pointer(actor+0x67d4+0xc);equipped=g.pointer(actor+0x42b4)
result=dict(pid=pid,state=s,cached=cached,equipped=equipped,cached_life=struct.unpack('<i',g.read(cached+0x28,4))[0] if cached else None,equipped_life=struct.unpack('<i',g.read(equipped+0x28,4))[0] if equipped else None,
            ctrl_param=g.pointer(actor+0x67d4+0x14),equipped_param=g.pointer(equipped+0x24) if equipped else 0)
(base/'work/drill-equipment-check.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');g.close()
