import sys,json,time,subprocess,ctypes as c
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base/'src'))
from trickster_helper.engine import Mouse,find_game
log=base/'outputs/trickster_drill_macro_status.json';out=base/'work/safe-helper-reload.json'
try:
 def state():
  for _ in range(20):
   try:return json.loads(log.read_text(encoding='utf-8'))
   except (OSError,ValueError):time.sleep(.03)
  raise RuntimeError('Cannot read macro state')
 initial=state();old_pid=initial['overlay_pid'];mode=initial['mode'];keys=initial.get('keymap_enabled',False);deadline=time.monotonic()+25;safe=False
 while time.monotonic()<deadline:
  s=state()
  if s.get('overlay_pid')!=old_pid:raise RuntimeError('Macro changed; cancelled')
  if not s.get('running') and not s.get('mouse_held'):safe=True;break
  if s.get('phase')==0 and not s.get('collecting') and not s.get('mouse_held'):
   hwnd,_=find_game();m=Mouse(hwnd)
   if m.foreground():m.tap_key(0x79)
  time.sleep(.03)
 if not safe:raise RuntimeError('No safe pause; left macro running')
 kernel=c.WinDLL('kernel32',use_last_error=True)
 kernel.OpenProcess.argtypes=[c.c_uint,c.c_int,c.c_uint];kernel.OpenProcess.restype=c.c_void_p
 kernel.QueryFullProcessImageNameW.argtypes=[c.c_void_p,c.c_uint,c.c_wchar_p,c.POINTER(c.c_uint)]
 kernel.TerminateProcess.argtypes=[c.c_void_p,c.c_uint];kernel.CloseHandle.argtypes=[c.c_void_p]
 handle=kernel.OpenProcess(0x1001,False,old_pid)
 if not handle:raise c.WinError(c.get_last_error())
 try:
  name=c.create_unicode_buffer(32768);size=c.c_uint(len(name))
  if not kernel.QueryFullProcessImageNameW(handle,0,name,c.byref(size)) or Path(name.value).name.lower()!='pythonw.exe':raise RuntimeError('Unexpected process; cancelled')
  if not kernel.TerminateProcess(handle,0):raise c.WinError(c.get_last_error())
 finally:kernel.CloseHandle(handle)
 time.sleep(.2)
 args=[sys.executable,str(base/'outputs/trickster_helper.engine.py')]
 if mode=='drill':args.append('--drill')
 if keys:args.append('--keys-on')
 proc=subprocess.Popen(args)
 out.write_text(json.dumps(dict(ok=True,pid=proc.pid,mode=mode)),encoding='utf-8')
except Exception as exc:out.write_text(json.dumps(dict(ok=False,error=str(exc))),encoding='utf-8')
