import sys,json,time,ctypes as c
from ctypes import wintypes as w
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Game,find_game,u
out=base/'work/background-input-check.json'
result={}
try:
 status=json.loads((base/'outputs/trickster_drill_macro_status.json').read_text(encoding='utf-8'))
 if status.get('running'):raise RuntimeError('Macro running; test cancelled')
 hwnd,pid=find_game();game=Game(pid);before=game.state()
 if before['phase']!=0:raise RuntimeError('Drill active; test cancelled')
 if u.GetForegroundWindow()==hwnd:raise RuntimeError('Game foreground; background test cancelled')
 original=before['mode_flags'];scan=u.MapVirtualKeyW(0x44,0)
 u.PostMessageW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM];u.PostMessageW.restype=w.BOOL
 def tap():
  a=u.PostMessageW(hwnd,0x100,0x44,1|(scan<<16));time.sleep(.06)
  b=u.PostMessageW(hwnd,0x101,0x44,0xc0000001|(scan<<16))
  return bool(a and b)
 result={'pid':pid,'posted':tap(),'mode_before':original,'foreground_unchanged':False}
 time.sleep(.7);after=game.state();result['mode_after']=after['mode_flags']
 result['mode_changed']=bool((original^after['mode_flags'])&0x0e)
 result['game_stayed_background']=u.GetForegroundWindow()!=hwnd
 if result['mode_changed']:
  tap();time.sleep(.2);result['restored']=game.state()['mode_flags']==original
 game.close()
except Exception as exc:result['error']=str(exc)
out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
