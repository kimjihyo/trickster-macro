"""Read-only Windows process memory diagnostic. Does not modify the game."""
import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import sys
import traceback

OUT = Path(__file__).with_name('trickster_memory_result.json')
k = c.WinDLL('kernel32', use_last_error=True)
k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k.OpenProcess.restype = w.HANDLE
k.CloseHandle.argtypes = [w.HANDLE]
k.ReadProcessMemory.argtypes = [w.HANDLE, c.c_void_p, c.c_void_p, c.c_size_t, c.POINTER(c.c_size_t)]
k.VirtualQueryEx.argtypes = [w.HANDLE, c.c_void_p, c.c_void_p, c.c_size_t]
k.VirtualQueryEx.restype = c.c_size_t

class MBI(c.Structure):
    _fields_ = [('BaseAddress', c.c_void_p), ('AllocationBase', c.c_void_p),
                ('AllocationProtect', w.DWORD), ('PartitionId', w.WORD),
                ('RegionSize', c.c_size_t), ('State', w.DWORD),
                ('Protect', w.DWORD), ('Type', w.DWORD)]

def main():
    pid = int(sys.argv[1])
    result = {'pid': pid, 'admin': bool(c.windll.shell32.IsUserAnAdmin()),
              'access_tests': [], 'sample': None}
    for rights, name in [(0x1000, 'limited_query'), (0x400, 'query'),
                         (0x10, 'read'), (0x410, 'query_and_read')]:
        c.set_last_error(0)
        handle = k.OpenProcess(rights, False, pid)
        result['access_tests'].append({'rights': name, 'success': bool(handle),
                                       'winerror': c.get_last_error() if not handle else 0})
        if not handle:
            continue
        try:
            if rights != 0x410:
                continue
            address = 0
            region = MBI()
            while address < 0x100000000:
                if not k.VirtualQueryEx(handle, address, c.byref(region), c.sizeof(region)):
                    break
                base = region.BaseAddress or 0
                # Read just the PE header of the first readable mapped image.
                if region.State == 0x1000 and region.Type == 0x1000000 and not region.Protect & 0x101:
                    buf = c.create_string_buffer(64)
                    count = c.c_size_t()
                    ok = k.ReadProcessMemory(handle, base, buf, len(buf), c.byref(count))
                    if ok and buf.raw[:2] == b'MZ':
                        result['sample'] = {'address': hex(base), 'bytes_read': count.value,
                                            'pe_header_confirmed': True}
                        break
                address = base + region.RegionSize
                if not region.RegionSize:
                    break
        finally:
            k.CloseHandle(handle)
    return result

if __name__ == '__main__':
    try:
        result = main()
    except Exception:
        result = {'error': traceback.format_exc()}
    OUT.write_text(json.dumps(result, indent=2), encoding='utf-8')
