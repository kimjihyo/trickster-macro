"""Names the client shows for maps and items, read from its own tables.

Live 2026-12-06:
- Maps: ``base+0xC988F4`` points to an array of 0x190-byte records indexed by
  map number. Each record holds its number at +4 and the name (CP949,
  NUL-terminated, 0x40 bytes) at +0x14. For example, 4 is "고스트블루 입구"
  and 27 is "고스트블루 필드1 - 북부". A few slots are empty (0, 287, 694-696).
- Items: an item template (item object +0x24) points to its name at +0x14,
  e.g. 8008 "카오스 드릴".
"""

import struct

MAP_TABLE = 0xC988F4
MAP_RECORD = 0x190
MAP_NAME = (0x14, 0x54)
MAX_MAP = 0x10000
ITEM_NAME = 0x14


def decode(raw):
    return raw.split(bytes(1), 1)[0].decode("cp949", "replace").strip()


def map_name(game, index):
    """The map's name, or None when the record does not check out."""
    if not 0 < index < MAX_MAP:
        return None
    array = game.pointer(game.base + MAP_TABLE)
    if not array:
        return None
    raw = game.read(array + index * MAP_RECORD, MAP_NAME[1])
    if struct.unpack_from("<I", raw, 4)[0] != index:
        return None
    return decode(raw[MAP_NAME[0] : MAP_NAME[1]]) or None


def item_name(game, template):
    """Name of an item template ("" when there is none)."""
    if not template:
        return ""
    text = game.pointer(template + ITEM_NAME)
    return decode(game.read(text, 0x80)) if text else ""
