import sys,time,json,struct
from analyze import P,read
addresses=json.loads((P/'ESAItemDetector-hits.json').read_text())['hits']
last=None
until=time.time()+180
while time.time()<until:
    found=[]
    for a in addresses:
        b=read(a,0x370)
        n=struct.unpack_from('<i',b,0x1dc)[0]
        if 0<n<=50:
            found.append({'address':a,'count':n,'timer':struct.unpack_from('<i',b,0x1c0)[0],
              'actor':struct.unpack_from('<I',b,0x19c)[0],
              'coordinates':[struct.unpack_from('<hh',b,0x2a8+i*4) for i in range(n)],
              'effects':[struct.unpack_from('<I',b,0x1e0+i*4)[0] for i in range(n)]})
    sig=str(found)
    if found and sig!=last:
        report={'time':time.time(),'detectors':found}
        (P/'detector-observed.json').write_text(json.dumps(report,indent=2))
        print(json.dumps(report),flush=True);last=sig
    time.sleep(.5)
