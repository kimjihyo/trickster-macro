"""Locate the game window and read its memory (read-only)."""

import ctypes as c
import struct
from ctypes import wintypes as w

from trickster_helper.win32.api import CALLBACK, MBI, k, p, u

EXPECTED_IMAGE_SIZE = 0x1959000
ROOT_RVA = 0xCF2C60
SIZE_RVA = 0xCF9E50
DETECTOR_VTABLE_RVA = 0x9BBEDC


def find_game():
    hits = []

    @CALLBACK
    def visit(hwnd, _):
        title = c.create_unicode_buffer(512)
        u.GetWindowTextW(hwnd, title, len(title))
        if title.value.strip() == "Trickster Don Cavalier":
            pid = w.DWORD()
            u.GetWindowThreadProcessId(hwnd, c.byref(pid))
            hits.append((hwnd, pid.value))
        return True

    u.EnumWindows(visit, 0)
    if len(hits) != 1:
        raise RuntimeError(f"Expected one Trickster window; found {len(hits)}")
    return hits[0]


class ProcessReader:
    """Open the client read-only after verifying it is the analyzed build."""

    def __init__(self, pid):
        self.handle = k.OpenProcess(0x410, False, pid)
        if not self.handle:
            raise c.WinError(c.get_last_error())
        modules = (c.c_void_p * 2048)()
        needed = w.DWORD()
        if not p.EnumProcessModulesEx(self.handle, modules, c.sizeof(modules), c.byref(needed), 3):
            raise c.WinError(c.get_last_error())
        self.base = modules[0]
        header = self.read(self.base, 4096)
        pe = struct.unpack_from("<I", header, 0x3C)[0]
        if header[:2] != b"MZ" or struct.unpack_from("<I", header, pe + 0x50)[0] != EXPECTED_IMAGE_SIZE:
            raise RuntimeError("Different client build; refusing to use unverified offsets")
        # Verify the relocated vtable functions against the analyzed build.
        table = self.read(self.base + DETECTOR_VTABLE_RVA, 16)
        if struct.unpack("<4I", table) != tuple(self.base + x for x in [0x9EDE0, 0x9EC00, 0x9F130, 0x9ED80]):
            raise RuntimeError("Detector signature mismatch")

    def read(self, address, size):
        if size < 0 or size > 4 * 1024 * 1024:
            raise ValueError("Read size outside limit")
        buf = c.create_string_buffer(size)
        got = c.c_size_t()
        if not k.ReadProcessMemory(self.handle, address, buf, size, c.byref(got)) and got.value == 0:
            raise c.WinError(c.get_last_error())
        return buf.raw[: got.value]

    def pointer(self, address):
        return struct.unpack("<I", self.read(address, 4))[0]

    def private_regions(self):
        """(base, size) of committed, readable private memory (the client's heaps)."""
        region = MBI()
        address = 0
        while address < 0x100000000 and k.VirtualQueryEx(
            self.handle, address, c.byref(region), c.sizeof(region)
        ):
            base = region.BaseAddress or 0
            if not region.RegionSize:
                break
            if region.State == 0x1000 and region.Type == 0x20000 and not region.Protect & 0x101:
                yield base, region.RegionSize
            address = base + region.RegionSize

    def close(self):
        k.CloseHandle(self.handle)
