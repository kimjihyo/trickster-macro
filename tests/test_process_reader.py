"""The real ProcessReader/Game classes, with only the Win32 calls faked.

Other parser tests attach read/pointer to a bare Game instance, which hides a
method that went missing from the class itself (this happened once when the
reader was split from the highlight tool and the exe failed on start-up).
"""

import ast
import ctypes as c
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import trickster_helper.win32.process as process
from test_memory_parsers import BASE, full_state_memory
from trickster_helper.game.client import Game
from trickster_helper.highlight import DetectorReader

SRC = Path(__file__).resolve().parents[1] / "src" / "trickster_helper"


def fake_kernel(memory):
    """kernel32/psapi stand-ins that serve ReadProcessMemory from FakeMemory."""

    def read_process_memory(handle, address, buffer, size, got):
        data = memory.read(address, size)
        c.memmove(buffer, data, len(data))
        got._obj.value = len(data)
        return 1

    def enum_modules(handle, modules, size, needed, flags):
        modules[0] = memory.base
        return 1

    k = SimpleNamespace(
        OpenProcess=lambda access, inherit, pid: 99,
        ReadProcessMemory=read_process_memory,
        CloseHandle=lambda handle: 1,
    )
    return k, SimpleNamespace(EnumProcessModulesEx=enum_modules)


def verified_build(memory):
    """PE header and detector vtable the reader checks before trusting offsets."""
    header = bytearray(4096)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 0x3C, 0x80)
    struct.pack_into("<I", header, 0x80 + 0x50, process.EXPECTED_IMAGE_SIZE)
    memory.put(memory.base, header)
    memory.u32(
        memory.base + process.DETECTOR_VTABLE_RVA,
        *(memory.base + x for x in (0x9EDE0, 0x9EC00, 0x9F130, 0x9ED80)),
    )


class ProcessReaderTests(unittest.TestCase):
    def open(self, cls, memory):
        k, p = fake_kernel(memory)
        with patch.object(process, "k", k), patch.object(process, "p", p):
            reader = cls(1234)
        patcher = patch.object(process, "k", k)
        patcher.start()
        self.addCleanup(patcher.stop)
        return reader

    def test_game_state_through_the_real_reader(self):
        memory = full_state_memory()
        verified_build(memory)
        game = self.open(Game, memory)
        self.assertEqual(game.base, BASE)
        state = game.state()
        self.assertEqual((state["position"], state["phase"], state["life"]), ((1000, 2000), 3, 420))
        game.close()

    def test_unknown_client_build_is_refused(self):
        memory = full_state_memory()
        verified_build(memory)
        memory.u32(memory.base + 0x80 + 0x50, 1)
        with self.assertRaises(RuntimeError):
            self.open(Game, memory)

    def test_private_regions_list_readable_committed_private_memory(self):
        memory = full_state_memory()
        verified_build(memory)
        game = self.open(Game, memory)
        layout = [
            (0x0, 0x10000, 0x10000, 0, 0x01),  # free
            (0x10000, 0x20000, 0x1000, 0x20000, 0x04),  # committed private, read/write
            (0x30000, 0x1000, 0x1000, 0x20000, 0x104),  # guard page
            (0x31000, 0x1000, 0x1000, 0x20000, 0x01),  # no access
            (0x32000, 0x3CE000, 0x10000, 0, 0x01),  # free
            (0x400000, 0x1959000, 0x1000, 0x1000000, 0x02),  # the image
            (0x1D59000, 0x2A7000, 0x2000, 0x20000, 0x04),  # reserved, not committed
            (0x2000000, 0x8000, 0x1000, 0x20000, 0x40),  # committed private, executable
        ]

        def query(handle, address, region, size):
            for base, length, state, kind, protect in layout:
                if base <= address < base + length:
                    target = region._obj
                    target.BaseAddress, target.RegionSize = base, length
                    target.State, target.Type, target.Protect = state, kind, protect
                    return size
            return 0

        with patch.object(process.k, "VirtualQueryEx", query, create=True):
            self.assertEqual(list(game.private_regions()), [(0x10000, 0x20000), (0x2000000, 0x8000)])

    def test_detector_reader_keeps_the_base_reader_api(self):
        memory = full_state_memory()
        verified_build(memory)
        with patch("trickster_helper.highlight.HERE", Path("does-not-exist")):
            reader = self.open(DetectorReader, memory)
        self.assertEqual(reader.pointer(BASE + 0xCF2C60), 0x200000)
        self.assertEqual(reader.detectors, [])


class GameApiAuditTests(unittest.TestCase):
    def test_every_game_method_used_in_src_exists_on_the_class(self):
        used = set()
        for path in SRC.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
                    if node.value.attr == "game":  # self.game.X / self.e.game.X / engine.game.X
                        used.add(node.attr)
                elif (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "game"
                ):
                    used.add(node.attr)
        missing = sorted(name for name in used if not hasattr(Game, name) and name != "base")
        self.assertEqual(missing, [])
        self.assertIn("pointer", used)


if __name__ == "__main__":
    unittest.main()
