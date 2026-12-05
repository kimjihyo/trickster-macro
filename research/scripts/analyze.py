import pefile,struct,re,json,time
from pathlib import Path
from capstone import *
P=Path(__file__).parent
pe=pefile.PE(r'C:\Games\Poppuri Trickster\Trickster\Trickster.bin')
BASE=pe.OPTIONAL_HEADER.ImageBase
data=pe.get_memory_mapped_image()
md=Cs(CS_ARCH_X86,CS_MODE_32)
def u32(a):return struct.unpack_from('<I',data,a-BASE)[0]
def refs(a):
    needle=struct.pack('<I',a)
    return [BASE+m.start() for m in re.finditer(re.escape(needle),data)]
def dis(a,n=256):
    for i in md.disasm(data[a-BASE:a-BASE+n],a):print(f'{i.address:08x} {i.mnemonic:8} {i.op_str}')
def vtables(name):
    needle=('.?AV'+name+'@@').encode()+b'\0';pos=data.find(needle)
    if pos<0:return []
    td=BASE+pos-8;out=[]
    for r in refs(td):
        col=r-12
        if u32(col)==0:
            for vr in refs(col):
                if BASE+0x1000<=u32(vr+4)<BASE+0x9aa000:out.append(vr+4)
    return sorted(set(out))
def rpc(q):
    q['id']=time.time_ns(); req=P/'reader-request.json';tmp=P/'reader-request.tmp'
    tmp.write_text(json.dumps(q));tmp.replace(req)
    for _ in range(200):
        try:
            r=json.loads((P/'reader-response.json').read_text())
            if r.get('id')==q['id']:return r
        except (OSError,json.JSONDecodeError):pass
        time.sleep(.1)
    raise TimeoutError(q)
def read(a,n):return bytes.fromhex(rpc({'op':'read','address':a,'size':n})['hex'])
if __name__=='__main__':
    for name in ['Drill','Driller','AutoDrill','ESAItemDetector','ESASharpSense','SspotDetectEffect','SspotSearchSound','cMap']:
        vs=vtables(name);print(name,[hex(v) for v in vs])
        for v in vs:print('methods', [hex(u32(v+i*4)) for i in range(10)])
    r=rpc({'op':'info'});(P/'game-regions.json').write_text(json.dumps(r));print('regions',len(r['regions']))
