import sys,json,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trickster_helper.engine import Mouse,find_game
p=Path(__file__).resolve().parents[1]/'src'/'trickster_drill_macro_status.json'
time.sleep(.3)
hwnd,pid=find_game();m=Mouse(hwnd)
s=json.loads(p.read_text(encoding='utf-8'))
result='already running' if s.get('running') else 'game not foreground'
if not s.get('running') and m.foreground():
 m.tap_key(0x78);result='F9 sent'
Path(__file__).with_name('hunt-trial-trigger.txt').write_text(result,encoding='utf-8')
