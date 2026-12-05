import json,time,sys,subprocess,ctypes as c
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trickster_helper.engine import Mouse,find_game
base=Path(__file__).resolve().parents[1];log=base/'outputs/trickster_drill_macro_status.json'
result=base/'work/overlay-reload-result.json';old_pid=28264
try:
 deadline=time.monotonic()+30;safe=False
 while time.monotonic()<deadline:
  state=json.loads(log.read_text(encoding='utf-8'))
  if state.get('overlay_pid')!=old_pid:raise RuntimeError('Macro process changed; reload cancelled')
  if not state.get('running') and not state.get('mouse_held'):safe=True;break
  if state.get('phase')==0 and not state.get('mouse_held') and not state.get('collecting'):
   hwnd,_=find_game();mouse=Mouse(hwnd)
   if mouse.foreground():mouse.tap_key(0x79)
  time.sleep(.03)
 if not safe:raise RuntimeError('No safe idle state within 30 seconds; left macro running')
 kernel=c.WinDLL('kernel32',use_last_error=True)
 kernel.OpenProcess.argtypes=[c.c_uint,c.c_int,c.c_uint];kernel.OpenProcess.restype=c.c_void_p
 kernel.TerminateProcess.argtypes=[c.c_void_p,c.c_uint];kernel.CloseHandle.argtypes=[c.c_void_p]
 handle=kernel.OpenProcess(1,False,old_pid)
 if not handle:raise c.WinError(c.get_last_error())
 try:
  if not kernel.TerminateProcess(handle,0):raise c.WinError(c.get_last_error())
 finally:kernel.CloseHandle(handle)
 time.sleep(.2)
 proc=subprocess.Popen([sys.executable,str(base/'outputs/trickster_helper.engine.py'),'--drill','--keys-on'])
 result.write_text(json.dumps({'ok':True,'pid':proc.pid}),encoding='utf-8')
except Exception as exc:result.write_text(json.dumps({'ok':False,'error':str(exc)}),encoding='utf-8')
