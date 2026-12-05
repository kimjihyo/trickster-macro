import sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trickster_helper.engine import Mouse,find_game
hwnd,_=find_game();mouse=Mouse(hwnd);mouse.held=True
for _ in range(30):
 mouse.button(False)
 if not mouse.held:break
 time.sleep(.1)
raise SystemExit(1 if mouse.held else 0)
