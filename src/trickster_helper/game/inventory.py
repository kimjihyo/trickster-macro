"""Inventory window (I key) as read from UI memory, for automatic drill swaps.

Measured on the analyzed client build (2026-12-06), read-only:
- UI manager ``root+0x570`` → ``+0x1BFC`` (holder, vtable 0xA0A86C) → ``+0x4C8``
  = inventory window (generic window vtable 0xA61BA4). The window object
  exists while closed; bit 0 of ``+0x04`` is set while it is shown. While
  closed its size and grid pointer can be stale (size off, grid garbage), so
  only the open bit is read then.
- Window ``+0x58`` int16 (x, y, width, height) in render pixels (1024×768).
- Window ``+0x17C`` → ``+0x10C`` = item grid (vtable 0xA3178C): ``+0x58`` rect
  relative to the window, ``+0x1E8`` int16 (columns, rows), ``+0x1EC`` int16
  cell size. ``+0x1FC`` → records, ``+0x204`` count, for the selected tab.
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
WINDOW_SIZE = (280, 358)
GRID_SHAPE = (7, 8, 36)  # columns, visible rows, cell px
MAX_SLOTS = 600

# Relative to the window origin, measured from a capture (±3 px).
DRILL_TAB = (130, 32)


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
    if (width, height) != WINDOW_SIZE:
        raise RuntimeError("인벤토리 창 크기가 예상과 다릅니다.")
    grid = game.pointer(game.pointer(window + 0x17C) + 0x10C)
    if not grid or game.pointer(grid) != game.base + GRID_VTABLE:
        raise RuntimeError("인벤토리 칸 구조 검증 실패")
    gx, gy = struct.unpack("<2h", game.read(grid + 0x58, 4))
    columns, rows, cell, cell_h = struct.unpack("<4h", game.read(grid + 0x1E8, 8))
    if (columns, rows, cell) != GRID_SHAPE or cell_h != cell:
        raise RuntimeError("인벤토리 칸 배열이 예상과 다릅니다.")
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
                )
            )
    return dict(
        open=True,
        rect=(x, y, width, height),
        grid=(gx, gy, columns, rows, cell),
        slots=slots,
    )


def visible_index(index):
    columns, rows, _ = GRID_SHAPE
    return 0 <= index < columns * rows


def slot_center(inventory, index):
    """Render-pixel centre of grid cell ``index`` (row-major)."""
    x, y = inventory["rect"][:2]
    gx, gy, columns, _, cell = inventory["grid"]
    return (x + gx + (index % columns) * cell + cell // 2, y + gy + (index // columns) * cell + cell // 2)


def tab_point(inventory, tab=DRILL_TAB):
    x, y = inventory["rect"][:2]
    return (x + tab[0], y + tab[1])


def best_drill(slots):
    """Highest item level with durability left, then most durability."""
    usable = [s for s in slots if s["kind"] == "drill" and s["life"] > 0 and visible_index(s["index"])]
    return max(usable, key=lambda s: (s["level"], s["life"], -s["index"]), default=None)
