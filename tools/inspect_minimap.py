"""Live research: where the minimap's portal and NPC markers come from (read-only).

Usage (administrator):  python tools/inspect_minimap.py [out.json]
Only ReadProcessMemory and a screen grab; nothing is sent to the game.
Writes %LOCALAPPDATA%/TricksterHelper/logs/minimap-inspect.json (+ .png):
- every actor in the actor table (whole map?), with CP949 strings reachable
  from NPC-like actors (name candidates and the pointer path to them)
- the UI object tree under root+0x570 with RTTI class names
- objects whose class looks like a minimap, with the places in them (and one
  level of pointees) that hold actor or portal coordinates
"""

import json
import re
import struct
import sys
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from inspect_world import class_name  # noqa: E402

from trickster_helper.game.actors import scan_actor_table  # noqa: E402
from trickster_helper.game.client import Game  # noqa: E402
from trickster_helper.paths import LOG_DIR  # noqa: E402
from trickster_helper.win32.api import MBI, k, u  # noqa: E402
from trickster_helper.win32.process import find_game  # noqa: E402

IMAGE = 0x1959000
HANGUL = re.compile(r"[가-힣]")
MAPPISH = re.compile(r"map|mini|radar|navi|mark|portal|warp|gate", re.I)


def in_image(game, value):
    return game.base <= value < game.base + IMAGE


def is_pointer(value):
    # Large-address-aware client: heap objects live above 0x80000000 too.
    return 0x10000 < value < 0xFFFF0000


def safe_read(game, address, size):
    try:
        data = game.read(address, size)
    except OSError, ValueError, struct.error:
        return None
    return data if data is not None and len(data) == size else None


def cp949_text(raw):
    text = raw.split(b"\0", 1)[0]
    if len(text) < 2:
        return None
    try:
        decoded = text.decode("cp949")
    except UnicodeDecodeError:
        return None
    if not HANGUL.search(decoded) or any(ord(c) < 32 for c in decoded):
        return None
    return decoded


def strings_from(game, address, size, depth, path="", seen=None):
    """CP949 Hangul strings inline in an object or behind its pointers."""
    seen = set() if seen is None else seen
    if address in seen:
        return []
    seen.add(address)
    raw = safe_read(game, address, size)
    if raw is None:
        return []
    found = []
    for offset in range(0, size - 3, 4):
        text = cp949_text(raw[offset : offset + 64])
        if text and (offset == 0 or raw[offset - 1] == 0):
            found.append((f"{path}+{offset:#x}", text))
        value = struct.unpack_from("<I", raw, offset)[0]
        if depth and is_pointer(value) and not in_image(game, value):
            found += strings_from(
                game, value, 0x60 if depth == 1 else 0x100, depth - 1, f"{path}+{offset:#x}->", seen
            )
    return found


def all_actors(game, state):
    out = []

    def visit(actor):
        raw = game.read(actor, 0x224)
        vtable = struct.unpack_from("<I", raw)[0]
        kind = struct.unpack_from("<H", raw, 0x3A)[0]
        entry = dict(
            actor=hex(actor),
            cls=class_name(game, vtable),
            kind=kind,
            ident=struct.unpack_from("<H", raw, 0x38)[0],
            template=struct.unpack_from("<H", raw, 0x1C0)[0],
            position=struct.unpack_from("<hh", raw, 0x6C),
            owner_is_root=struct.unpack_from("<I", raw, 0x64)[0] == state["root"],
        )
        if kind not in (3, 9, 11):
            entry["strings"] = strings_from(game, actor, 0x700, 2)[:40]
            entry["raw"] = raw.hex()
        out.append(entry)

    scan_actor_table(game, state["root"], "액터 테이블", visit)
    return out


def ui_tree(game, root, limit=4000):
    """BFS over objects (vtable inside the image) below the UI manager."""
    manager = game.pointer(root + 0x570)
    queue = deque([(manager, "mgr", 0)])
    seen = {manager}
    nodes = []
    while queue and len(nodes) < limit:
        obj, path, depth = queue.popleft()
        raw = safe_read(game, obj, 0x2400 if depth == 0 else 0x800)
        if raw is None:
            continue
        cls = class_name(game, struct.unpack_from("<I", raw)[0])
        nodes.append(dict(ptr=obj, path=path, cls=cls, depth=depth))
        if depth >= 4:
            continue
        for offset in range(4, len(raw) - 3, 4):
            child = struct.unpack_from("<I", raw, offset)[0]
            if not is_pointer(child) or child in seen or in_image(game, child):
                continue
            vt = safe_read(game, child, 4)
            if vt is None or not in_image(game, struct.unpack("<I", vt)[0]):
                continue
            seen.add(child)
            queue.append((child, f"{path}+{offset:#x}", depth + 1))
    return nodes


def coordinate_hits(game, obj, size, targets, depth=1, path=""):
    """Offsets holding a known (x, y) as int16 or int32 pairs, or x alone."""
    raw = safe_read(game, obj, size)
    if raw is None:
        return []
    hits = []
    for offset in range(0, size - 7, 2):
        x16, y16 = struct.unpack_from("<hh", raw, offset)
        x32, y32 = struct.unpack_from("<ii", raw, offset) if offset % 4 == 0 else (None, None)
        for label, (x, y) in targets.items():
            if (x16, y16) == (x, y):
                hits.append((f"{path}+{offset:#x}", "i16", label))
            elif (x32, y32) == (x, y):
                hits.append((f"{path}+{offset:#x}", "i32", label))
    if depth:
        for offset in range(0, size - 3, 4):
            value = struct.unpack_from("<I", raw, offset)[0]
            if is_pointer(value) and not in_image(game, value):
                hits += coordinate_hits(game, value, 0x400, targets, depth - 1, f"{path}+{offset:#x}->")
    return hits


def ctables(game, obj, size):
    """cTable-like headers (vtable, table, last, count, capacity) inside an object."""
    raw = safe_read(game, obj, size) or b""
    out = []
    for offset in range(0, len(raw) - 19, 4):
        vtable, table, last, count, capacity = struct.unpack_from("<5I", raw, offset)
        if in_image(game, vtable) and is_pointer(table) and 0 < count <= capacity <= 8192 and last < capacity:
            entries = safe_read(game, table, min(last + 1, 64) * 16) or b""
            items = []
            for ptr, _, _, valid in struct.iter_unpack("<4I", entries):
                if valid & 255 and is_pointer(ptr):
                    item = safe_read(game, ptr, 0x40)
                    if item:
                        items.append(dict(ptr=hex(ptr), ints=struct.unpack("<16i", item)))
            out.append(dict(offset=hex(offset), cls=class_name(game, vtable), count=count, items=items[:24]))
    return out


def image_dwords(game):
    """The client image in 1 MiB chunks: (address, bytes)."""
    for start in range(game.base, game.base + IMAGE, 0x100000):
        data = safe_read(game, start, min(0x100000, game.base + IMAGE - start))
        if data:
            yield start, data


def aligned_hits(data, needle):
    offset = data.find(needle)
    while offset >= 0:
        if offset % 4 == 0:
            yield offset
        offset = data.find(needle, offset + 1)


def vtables_for(game, wanted):
    """MSVC x86 RTTI backwards: class name -> TypeDescriptor -> COL -> vtable(s)."""
    chunks = list(image_dwords(game))
    descriptors = {}
    pattern = re.compile(rb"\.\?AV[A-Za-z0-9_@?$]+@@\0")
    for start, data in chunks:
        for m in pattern.finditer(data):
            name = m.group()[:-1].decode()
            if wanted(name) and (start + m.start()) % 4 == 0:
                descriptors[start + m.start() - 8] = name
    locators = {}
    for descriptor, name in descriptors.items():
        needle = struct.pack("<I", descriptor)
        for start, data in chunks:
            for offset in aligned_hits(data, needle):
                col = start + offset - 0xC
                head = safe_read(game, col, 4)
                if head == bytes(4):
                    locators[col] = name
    vtables = {}
    for col, name in locators.items():
        needle = struct.pack("<I", col)
        for start, data in chunks:
            for offset in aligned_hits(data, needle):
                vtables[start + offset + 4] = name
    return vtables


def private_regions(game):
    region = MBI()
    address = 0
    while address < 0x100000000 and k.VirtualQueryEx(game.handle, address, c_byref(region), c_sizeof(region)):
        base = region.BaseAddress or 0
        if region.State == 0x1000 and region.Type == 0x20000 and not region.Protect & 0x101:
            yield base, region.RegionSize
        if not region.RegionSize:
            break
        address = base + region.RegionSize


def heap_objects(game, vtables, limit=300):
    """Addresses whose first dword is one of ``vtables`` (objects of those classes)."""
    needles = {struct.pack("<I", v): v for v in vtables}
    found = {v: [] for v in vtables}
    for base, size in private_regions(game):
        for start in range(base, base + size, 0x100000):
            data = safe_read(game, start, min(0x100000, base + size - start))
            if not data:
                continue
            for needle, vtable in needles.items():
                if len(found[vtable]) < limit:
                    found[vtable] += [start + o for o in aligned_hits(data, needle)][
                        : limit - len(found[vtable])
                    ]
    return found


def subtree(game, root_obj, label, limit=1500, depth_limit=5):
    """Every object (vtable in image) and plain buffer below one UI control."""
    queue = deque([(root_obj, label, 0)])
    seen = {root_obj}
    nodes = []
    while queue and len(nodes) < limit:
        obj, path, depth = queue.popleft()
        raw = safe_read(game, obj, 0x600) or safe_read(game, obj, 0x100)
        if raw is None:
            continue
        vt = struct.unpack_from("<I", raw)[0]
        is_object = in_image(game, vt)
        nodes.append(
            dict(ptr=hex(obj), path=path, cls=class_name(game, vt) if is_object else None, raw=raw.hex())
        )
        if depth >= depth_limit or (not is_object and depth >= 3):
            continue
        for offset in range(0, len(raw) - 3, 4):
            child = struct.unpack_from("<I", raw, offset)[0]
            if is_pointer(child) and child not in seen and not in_image(game, child):
                seen.add(child)
                queue.append((child, f"{path}+{offset:#x}", depth + 1))
    return nodes


def client_screenshot(hwnd, path):
    from ctypes import wintypes

    from PIL import ImageGrab

    rect = wintypes.RECT()
    u.GetClientRect(hwnd, c_byref(rect))
    origin = wintypes.POINT(0, 0)
    u.ClientToScreen(hwnd, c_byref(origin))
    box = (origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom)
    ImageGrab.grab(bbox=box, all_screens=True).save(path)
    return dict(path=str(path), screen=box)


def owner_of(game, address):
    """Nearest object start (dword that is a vtable in the image) at or before ``address``."""
    for back in range(0, 0x800, 4):
        head = safe_read(game, address - back, 4)
        if head and in_image(game, struct.unpack("<I", head)[0]):
            vt = struct.unpack("<I", head)[0]
            name = class_name(game, vt)
            if name.startswith(".?A"):
                return dict(start=hex(address - back), offset=hex(back), cls=name)
    return None


def references(game, targets, per_target=40):
    """Every aligned dword in private memory equal to one of ``targets``."""
    needles = {struct.pack("<I", t): t for t in targets}
    found = {t: [] for t in targets}
    for base, size in private_regions(game):
        for start in range(base, base + size, 0x100000):
            data = safe_read(game, start, min(0x100000, base + size - start))
            if not data:
                continue
            for needle, target in needles.items():
                if len(found[target]) < per_target:
                    found[target] += [start + o for o in aligned_hits(data, needle)][
                        : per_target - len(found[target])
                    ]
    return found


def image_objects(game, vtables, limit=50):
    """Objects with one of ``vtables`` inside the client image (globals)."""
    needles = {struct.pack("<I", v): v for v in vtables}
    found = {v: [] for v in vtables}
    for start, data in image_dwords(game):
        for needle, vtable in needles.items():
            found[vtable] += [start + o for o in aligned_hits(data, needle)][:limit]
    return found


def walk(game, address, depth, size=0x100, seen=None, path=""):
    """Raw bytes and CP949 strings of an object and what it points to."""
    seen = set() if seen is None else seen
    if address in seen or len(seen) > 400:
        return None
    seen.add(address)
    raw = safe_read(game, address, size)
    if raw is None:
        return None
    node = dict(path=path, ptr=hex(address), raw=raw.hex(), strings=strings_from(game, address, size, 0))
    vt = struct.unpack_from("<I", raw)[0]
    if in_image(game, vt):
        node["cls"] = class_name(game, vt)
    if depth:
        kids = []
        for offset in range(0, size - 3, 4):
            value = struct.unpack_from("<I", raw, offset)[0]
            if is_pointer(value) and not in_image(game, value):
                kid = walk(game, value, depth - 1, size, seen, f"{path}+{offset:#x}")
                if kid:
                    kids.append(kid)
        node["kids"] = kids
    return node


def position_hits(game, box, limit=400):
    """4-aligned int16 (x, y) pairs inside ``box`` = (x0, y0, x1, y1), anywhere in private memory."""
    x0, y0, x1, y1 = box
    x_high = b"".join(re.escape(bytes([h & 0xFF])) for h in range(x0 >> 8, (x1 >> 8) + 1))
    y_high = b"".join(re.escape(bytes([h & 0xFF])) for h in range(y0 >> 8, (y1 >> 8) + 1))
    pattern = re.compile(b"(?=.[" + x_high + b"].[" + y_high + b"])", re.S)
    hits = []
    for base, size in private_regions(game):
        for start in range(base, base + size, 0x100000):
            data = safe_read(game, start, min(0x100000, base + size - start))
            if not data:
                continue
            for m in pattern.finditer(data):
                o = m.start()
                if o % 4 or o + 4 > len(data):
                    continue
                x, y = struct.unpack_from("<hh", data, o)
                if x0 <= x <= x1 and y0 <= y <= y1:
                    hits.append(start + o)
                    if len(hits) >= limit:
                        return hits
    return hits


WORLD_TABLES = (0x1838, 0x189C, 0x18B0, 0x18C4, 0x18D8, 0x18EC)


def world_tables(game, world):
    """Every cTable<T*> in the stage object: header plus each entry's first 0x60 bytes."""
    out = {}
    for offset in WORLD_TABLES:
        vtable, table, last, count, capacity = struct.unpack("<5I", game.read(world + offset, 20))
        entries = []
        if table and last < 4096:
            rows = safe_read(game, table, (last + 1) * 16) or b""
            for i, (ptr, a, b, valid) in enumerate(struct.iter_unpack("<4I", rows)):
                if not valid & 255 or not ptr:
                    continue
                raw = safe_read(game, ptr, 0x60) or b""
                entries.append(
                    dict(
                        i=i,
                        ptr=hex(ptr),
                        row=(a, b, valid),
                        ints=struct.unpack(f"<{len(raw) // 4}i", raw),
                        strings=strings_from(game, ptr, 0x60, 1)[:4],
                    )
                )
        out[hex(offset)] = dict(
            vtable_rva=hex(vtable - game.base),
            cls=class_name(game, vtable),
            count=count,
            entries=entries[:400],
        )
    return out


def memory_chunks(game, image=True):
    """(address, bytes) over private memory and, optionally, the client image."""
    regions = list(private_regions(game))
    if image:
        regions.append((game.base, IMAGE))
    for base, size in regions:
        for start in range(base, base + size, 0x100000):
            data = safe_read(game, start, min(0x100000 + 0x80, base + size - start))
            if data:
                yield start, data


def spots(game, world):
    vtable, table, last, count, capacity = struct.unpack("<5I", game.read(world + 0x18EC, 20))
    if vtable != game.base + 0x9CB16C or last >= 4096:
        raise ValueError("sSpot table changed")
    out = []
    for ptr, _, _, valid in struct.iter_unpack("<4I", game.read(table, (last + 1) * 16)):
        if valid & 255 and ptr:
            out.append(struct.unpack("<5i", game.read(ptr, 20)) + (ptr,))
    return out


def anchor_pairs(game, state, spot_list):
    """(spot id, template, name, object) for NPC objects standing on a kind-4 spot."""
    wanted = re.compile(r"^\.\?AV(Npc1|ShopNpc|SkillShopNpc)@@$")
    vtables = vtables_for(game, lambda name: bool(wanted.match(name)))
    npc_spots = [s for s in spot_list if s[1] == 4]
    pairs = []
    for vtable, addresses in heap_objects(game, vtables).items():
        for address in addresses:
            raw = safe_read(game, address, 0x1C4)
            if not raw or struct.unpack_from("<H", raw, 0x3A)[0] not in (2, 5, 14):
                continue
            x, y = struct.unpack_from("<hh", raw, 0x6C)
            near = min(npc_spots, key=lambda s: abs(s[3] - x) + abs(s[4] - y), default=None)
            on_spot = near and abs(near[3] - x) + abs(near[4] - y) <= 40
            if True:
                pairs.append(
                    dict(
                        spot=near[0] if on_spot else None,
                        template=struct.unpack_from("<H", raw, 0x1C0)[0],
                        name=raw[0x3C:0x5C].split(bytes(1))[0].decode("cp949", "replace"),
                        object=hex(address),
                        position=(x, y),
                        cls=vtables[vtable],
                    )
                )
    return pairs


def pair_hits(game, pairs, window=0x40, limit=300000):
    """Places where a template number (int16/int32) has its spot id within ``window`` bytes."""
    hits = []
    for start, data in memory_chunks(game):
        for pair in pairs:
            tid, sid = pair["template"], pair["spot"]
            for width, fmt in ((4, "<i"), (2, "<h")):
                needle = struct.pack(fmt, tid)
                o = data.find(needle)
                while 0 <= o < 0x100000:
                    if o % width == 0:
                        lo, hi = max(0, o - window), min(len(data) - width, o + window)
                        for q in range(lo - lo % width, hi, width):
                            if q != o and struct.unpack_from(fmt, data, q)[0] == sid:
                                hits.append((pair["spot"], start + o, q - o, width))
                    o = data.find(needle, o + 1)
                    if len(hits) >= limit:
                        return hits
    return hits


def name_hits(game, pairs, per_name=30):
    """Where each anchor's CP949 name sits (one pass over memory for all names)."""
    needles = {p["name"]: p["name"].encode("cp949") + bytes(1) for p in pairs}
    out = {name: [] for name in needles}
    for start, data in memory_chunks(game):
        for name, needle in needles.items():
            o = data.find(needle)
            while 0 <= o < 0x100000 and len(out[name]) < per_name:
                if o == 0 or data[o - 1] == 0:
                    out[name].append(start + o)
                o = data.find(needle, o + 1)
    return out


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else LOG_DIR / "npc-names.json"
    _, pid = find_game()
    game = Game(pid)
    report = {}
    try:
        state = game.state()
        spot_list = spots(game, state["world"])
        report.update(
            map_index=state["map_index"],
            map_name=game.map_name(state["map_index"]),
            position=state["position"],
            spots=[s[:5] + (hex(s[5]),) for s in spot_list],
        )
        pairs = anchor_pairs(game, state, spot_list)
        report["anchors"] = pairs
        unique = {}
        for pair in pairs:
            unique.setdefault((pair["template"], pair["name"]), pair)
        pairs = [p for p in unique.values() if p["name"] and p["template"]]
        report["templates"] = sorted((p["template"], p["name"], p["spot"]) for p in pairs)
        hits = pair_hits(game, [p for p in pairs if p["spot"] is not None])
        groups = {}
        for spot, _at, delta, width in hits:
            groups.setdefault((delta, width), set()).add(spot)
        report["pair_groups"] = sorted(
            ((d, w, sorted(s)) for (d, w), s in groups.items()), key=lambda g: -len(g[2])
        )[:30]
        best = {(d, w) for d, w, s in report["pair_groups"][:6] if len(s) >= 2}
        report["pair_hits"] = [
            dict(
                spot=sp,
                at=hex(at),
                delta=d,
                width=w,
                owner=owner_of(game, at),
                around=(safe_read(game, at - 0x40, 0x80) or b"").hex(),
            )
            for sp, at, d, w in hits
            if (d, w) in best
        ][:300]
        names = name_hits(game, pairs[:12])
        targets = sorted({a for found in names.values() for a in found})
        refs = references(game, targets, 10) if targets else {}
        report["names"] = {
            name: [
                dict(
                    at=hex(a),
                    refs=[
                        dict(
                            at=hex(r),
                            owner=owner_of(game, r),
                            around=(safe_read(game, r - 0x40, 0x80) or b"").hex(),
                        )
                        for r in refs.get(a, [])
                    ],
                )
                for a in found
            ]
            for name, found in names.items()
        }
    finally:
        game.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(out)


def c_byref(value):
    import ctypes

    return ctypes.byref(value)


def c_sizeof(value):
    import ctypes

    return ctypes.sizeof(value)


if __name__ == "__main__":
    main()
