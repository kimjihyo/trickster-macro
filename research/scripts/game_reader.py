"""Temporary read-only RPC for the explicitly selected Trickster process."""
import ctypes as c
from ctypes import wintypes as w
import json,time,sys,traceback,struct
from pathlib import Path
ROOT=Path(__file__).parent
sys.path.insert(0,str(ROOT.parent/'src'))
from trickster_memory_check import k,MBI
pid=int(sys.argv[1])
handle=k.OpenProcess(0x410,False,pid)
if not handle: raise c.WinError(c.get_last_error())
k.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,c.POINTER(w.DWORD)]
name=c.create_unicode_buffer(32768); n=w.DWORD(len(name))
if not k.QueryFullProcessImageNameW(handle,0,name,c.byref(n)) or Path(name.value).name.lower()!='trickster.bin':
    raise RuntimeError('Target is not Trickster.bin')
def read(a,n):
    b=c.create_string_buffer(n); got=c.c_size_t()
    ok=k.ReadProcessMemory(handle,a,b,n,c.byref(got))
    return b.raw[:got.value] if got.value else b''
def regions():
    a=0; m=MBI(); result=[]
    while a<0x100000000 and k.VirtualQueryEx(handle,a,c.byref(m),c.sizeof(m)):
        base=m.BaseAddress or 0
        if m.State==0x1000 and not m.Protect&0x101:
            result.append({'base':base,'size':m.RegionSize,'type':m.Type,'protect':m.Protect,'allocation':m.AllocationBase})
        if not m.RegionSize: break
        a=base+m.RegionSize
    return result
def run(q):
    op=q['op']
    if op=='info': return {'pid':pid,'path':name.value,'admin':bool(c.windll.shell32.IsUserAnAdmin()),'regions':regions()}
    if op=='read':
        size=min(int(q['size']),32*1024*1024); data=read(int(q['address']),size)
        if 'file' in q:
            target=ROOT/Path(q['file']).name; target.write_bytes(data)
            return {'file':str(target),'bytes':len(data)}
        return {'hex':data.hex(),'bytes':len(data)}
    if op=='scan':
        needle=bytes.fromhex(q['hex']); hits=[]
        for r in regions():
            if q.get('private',True) and r['type']!=0x20000: continue
            if r['size']>256*1024*1024: continue
            for start in range(r['base'],r['base']+r['size'],1024*1024):
                data=read(start,min(1024*1024+len(needle),r['base']+r['size']-start)); offset=0
                while True:
                    offset=data.find(needle,offset)
                    if offset<0: break
                    hits.append(start+offset);offset+=1
                    if len(hits)>=q.get('limit',2000): return {'hits':hits,'truncated':True}
        return {'hits':hits,'truncated':False}
    raise ValueError(op)
(ROOT/'reader-ready.json').write_text(json.dumps({'pid':pid,'path':name.value,'admin':bool(c.windll.shell32.IsUserAnAdmin())}))
deadline=time.time()+1800
while time.time()<deadline:
    request=ROOT/'reader-request.json'
    if request.exists():
        try:
            q=json.loads(request.read_text());request.unlink()
            try: result=run(q)
            except Exception:result={'error':traceback.format_exc()}
            result['id']=q.get('id')
            temp=ROOT/'reader-response.tmp';temp.write_text(json.dumps(result));temp.replace(ROOT/'reader-response.json')
        except (OSError,json.JSONDecodeError): pass
    time.sleep(.15)
k.CloseHandle(handle)
