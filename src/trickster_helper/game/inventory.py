"""Inventory window (I key) as read from UI memory, for automatic drill swaps.

Measured on the analyzed client build (2026-12-06), read-only:
- UI manager ``root+0x570`` → ``+0x1BFC`` (holder, vtable 0xA0A86C) → ``+0x4C8``
  = inventory window (generic window vtable 0xA61BA4). The window object
  exists while closed; bit 0 of ``+0x04`` is set while it is shown. While
  closed its size and grid pointer can be stale (size off, grid garbage), so
  only the open bit is read then.
- Window ``+0x58`` int16 (x, y, width, height) in render pixels (1024×768).
- Item grid (vtable 0xA3178C) under the window: ``+0x58`` int16 rect (x, y,
  width, height) relative to the window, ``+0x1E8`` int16 (columns, total
  rows of the tab), ``+0x1EC`` int16 cell size. Visible rows = height / cell.
  ``+0x1FC`` → records, ``+0x204`` count, for the selected tab. Where it hangs
  differs between sessions (live: window ``+0x17C → +0x10C`` once,
  ``+0x110 → +0x4E4`` later, with garbage at ``+0x17C``), so it is found by
  its vtable and the path is remembered per window.
- Window position, size and grid shape are read, never assumed: the window
  can sit anywhere and differ between players.
- Record (20 bytes): item*, cell index, prev, next, cell index. Cells fill
  the grid row by row.
- Item ``+0x24`` → param, ``+0x28`` durability (or stack count). Param ``+0x0``
  item id, ``+0xC`` category (6 = drill), ``+0x50`` item level.
"""

import struct

from trickster_helper.game.names import item_name

WINDOW_VTABLE = 0xA61BA4
HOLDER_VTABLE = 0xA0A86C
GRID_VTABLE = 0xA3178C
GEAR_VTABLE = 0x9CB56C  # drills and equipment
USE_VTABLE = 0x9CB494  # consumables
DRILL_CATEGORY = 6
GRID_PATHS = ((0x110, 0x4E4), (0x17C, 0x10C))  # seen live; tried before a scan
SCAN_BYTES = 0x600
SCAN_OBJECTS = 400
MAX_SLOTS = 600
SCROLL_ROW = 0x1F6
grid_paths = {}  # window address -> path that led to its grid

# Relative to the window origin, measured from a capture (±3 px).
DRILL_TAB = (130, 32)
USE_TAB = (62, 32)
EQUIP_TAB = (96, 32)
PET_TAB = (155, 32)
ETC_TAB = (182, 32)
TABS = {"use": USE_TAB, "equip": EQUIP_TAB, "drill": DRILL_TAB, "pet": PET_TAB, "etc": ETC_TAB}


def read_inventory(game, root):
    """Snapshot of the inventory window and the slots of its selected tab."""
    manager = game.pointer(root + 0x570)
    holder = game.pointer(manager + 0x1BFC)
    if not holder or game.pointer(holder) != game.base + HOLDER_VTABLE:
        raise RuntimeError("인벤토리 창 관리자 구조 검증 실패")
    window = game.pointer(holder + 0x4C8)
    if not window or game.pointer(window) != game.base + WINDOW_VTABLE:
        raise RuntimeError("인벤토리 창 구조 검증 실패")
    flags = game.pointer(window + 4)
    x, y, width, height = struct.unpack("<4h", game.read(window + 0x58, 8))
    if not flags & 1:
        return dict(open=False, rect=(x, y, width, height), grid=None, slots=[])
    if not (64 <= width <= 2048 and 64 <= height <= 2048):
        raise RuntimeError("인벤토리 창 크기를 읽지 못했습니다.")
    grid = find_grid(game, window)
    if grid is None:
        raise RuntimeError("인벤토리 칸 구조 검증 실패")
    gx, gy, _, gh = struct.unpack("<4h", game.read(grid + 0x58, 8))
    columns, total_rows, cell, _ = grid_shape(game, grid)
    # +0x1EA counts every row of the tab (live: 12 rows for 79 items in 기타);
    # what shows is the grid's height in cells (288 / 36 = 8 rows).
    rows = max(1, min(total_rows, gh // cell))
    # +0x1F6 int16: first row shown. One wheel notch moves one row; record
    # cell numbers stay absolute (live: 0 -> 1 -> 2 -> 4 of 12 rows).
    scroll = struct.unpack("<h", game.read(grid + SCROLL_ROW, 2))[0]
    if not 0 <= scroll <= max(0, total_rows - rows):
        raise RuntimeError("인벤토리 스크롤 값 검증 실패")
    first, last = scroll * columns, (scroll + rows) * columns
    records, _, count = struct.unpack("<IIi", game.read(grid + 0x1FC, 12))
    if not 0 <= count <= MAX_SLOTS or (count and not records):
        raise RuntimeError("인벤토리 칸 목록 검증 실패")
    slots = []
    if count:
        raw = game.read(records, count * 20)
        for item, index, _, _, index2 in struct.iter_unpack("<IiiiI", raw):
            if not item or index != index2 or not 0 <= index < MAX_SLOTS:
                raise RuntimeError("인벤토리 칸 목록이 변경 중입니다.")
            vtable = game.pointer(item) - game.base
            param = game.pointer(item + 0x24)
            life = struct.unpack("<i", game.read(item + 0x28, 4))[0]
            item_id, category = struct.unpack("<I8xi", game.read(param, 0x10)) if param else (0, -1)
            level = struct.unpack("<i", game.read(param + 0x50, 4))[0] if param else 0
            try:
                name = item_name(game, param)
            except OSError:
                name = ""
            slots.append(
                dict(
                    index=index,
                    item=item,
                    id=item_id,
                    name=name,
                    category=category,
                    level=level,
                    life=life,
                    kind="drill"
                    if vtable == GEAR_VTABLE and category == DRILL_CATEGORY
                    else "use"
                    if vtable == USE_VTABLE
                    else "other",
                    visible=first <= index < last,
                )
            )
    return dict(
        open=True,
        rect=(x, y, width, height),
        grid=(gx, gy, columns, rows, cell),
        total_rows=total_rows,
        scroll=scroll,
        slots=slots,
    )


def grid_shape(game, grid):
    """(columns, rows, cell, cell_h), or None when ``grid`` is not a grid."""
    try:
        if not grid or game.pointer(grid) != game.base + GRID_VTABLE:
            return None
        shape = struct.unpack("<4h", game.read(grid + 0x1E8, 8))
    except OSError, struct.error:
        return None
    columns, rows, cell, cell_h = shape
    if 1 <= columns <= 32 and 1 <= rows <= 32 and 8 <= cell <= 128 and cell_h == cell:
        return shape
    return None


def follow(game, window, path):
    address = window
    try:
        for offset in path:
            address = game.pointer(address + offset)
            if not address:
                return None
    except OSError:
        return None
    return address


def find_grid(game, window):
    """The item grid under ``window``: remembered path, known paths, then a scan."""
    known = grid_paths.get(window)
    for path in ((known,) if known else ()) + GRID_PATHS:
        grid = follow(game, window, path)
        if grid_shape(game, grid):
            grid_paths[window] = path
            return grid
    path = scan_for_grid(game, window)
    if path is None:
        return None
    grid_paths[window] = path
    return follow(game, window, path)


def scan_for_grid(game, window, depth=3):
    """Breadth-first search of objects under the window for the grid vtable."""
    image = range(game.base, game.base + 0x2000000)
    queue, seen = [(window, ())], {window}
    while queue and len(seen) <= SCAN_OBJECTS:
        address, path = queue.pop(0)
        for chunk in range(0, SCAN_BYTES, 0x40):
            try:
                raw = game.read(address + chunk, 0x40)
            except OSError:
                continue
            for i, child in enumerate(struct.unpack("<16I", raw)):
                if child < 0x10000 or child & 3 or child in seen:
                    continue
                here = path + (chunk + i * 4,)
                if grid_shape(game, child):
                    return here
                try:
                    vtable = game.pointer(child)
                except OSError:
                    continue
                if vtable in image and len(here) < depth:
                    seen.add(child)
                    queue.append((child, here))
    return None


def slot_center(inventory, index):
    """Render-pixel centre of grid cell ``index`` (row-major, scrolled)."""
    x, y = inventory["rect"][:2]
    gx, gy, columns, _, cell = inventory["grid"]
    row = index // columns - inventory.get("scroll", 0)
    return (x + gx + (index % columns) * cell + cell // 2, y + gy + row * cell + cell // 2)


def grid_center(inventory):
    x, y = inventory["rect"][:2]
    gx, gy, columns, rows, cell = inventory["grid"]
    return (x + gx + columns * cell // 2, y + gy + rows * cell // 2)


def rows_to_show(inventory, index):
    """Wheel notches that bring cell ``index`` into view (0 when it shows)."""
    _, _, columns, rows, _ = inventory["grid"]
    scroll = inventory.get("scroll", 0)
    row = index // columns
    if row < scroll:
        return row - scroll
    if row >= scroll + rows:
        return row - (scroll + rows - 1)
    return 0


def name_key(name):
    return "".join((name or "").split())


def named(slots, name):
    """Slots whose item name equals ``name`` (spaces ignored), visible first."""
    key = name_key(name)
    found = [s for s in slots if key and name_key(s.get("name")) == key]
    return sorted(found, key=lambda s: (not s.get("visible", True), s["index"]))


def similar_names(slots, name, limit=8):
    """Item names that contain the request or share most of its letters."""
    key = name_key(name)
    names = sorted({s.get("name") for s in slots if s.get("name")})
    scored = []
    for candidate in names:
        other = name_key(candidate)
        if key in other or other in key:
            score = 2.0
        else:
            score = len(set(key) & set(other)) / max(1, len(set(key)))
        if score >= 0.5:
            scored.append((-score, candidate))
    return [c for _, c in sorted(scored)[:limit]]


def quantities(slots):
    """[{name, quantity, slots}] per item name: stack sizes for consumables."""
    out = {}
    for s in slots:
        row = out.setdefault(s.get("name") or f"#{s['id']}", dict(quantity=0, slots=0))
        row["slots"] += 1
        row["quantity"] += max(0, s["life"]) if s["kind"] == "use" else 1
    return [dict(name=k, **v) for k, v in out.items()]


def tab_point(inventory, tab=DRILL_TAB):
    x, y = inventory["rect"][:2]
    return (x + tab[0], y + tab[1])


def best_drill(slots):
    """Highest item level with durability left, then most durability.

    Off-screen drills count too: the swap scrolls them into view.
    """
    usable = [s for s in slots if s["kind"] == "drill" and s["life"] > 0]
    return max(usable, key=lambda s: (s["level"], s["life"], -s["index"]), default=None)
