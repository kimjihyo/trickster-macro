"""Learned skills, skill metadata and active effects read from game memory."""

import struct

KINDS = {1: "passive", 2: "attack", 3: "buff"}
# Client category 2 includes targeted healing, not just offensive spells.
SKILL_KINDS = {2005: "heal"}


UNKNOWN_SKILL = "이름을 읽지 못한 스킬"
KNOWN_NAMES = {}  # skill id -> name: survives a failed read later in the session


class SkillBook:
    def __init__(self, game):
        self.game = game
        self.cache = {}

    def lookup(self, offset, key, field):
        game = self.game
        table, mask = struct.unpack("<II", game.read(game.base + 0xC97FE8 + offset, 8))
        if not table or mask > 262143 or (mask + 1) & mask:
            raise ValueError("스킬 메타데이터 테이블 검증 실패")
        node = game.pointer(table + (key & mask) * 4)
        seen = set()
        while node and node not in seen and len(seen) < 256:
            seen.add(node)
            _, rec, node = struct.unpack("<III", game.read(node, 12))
            if rec and game.pointer(rec + field) == key:
                return rec + 8
        return 0

    def text(self, ptr, size=2048):
        if not ptr:
            return ""
        return self.game.read(ptr, size).split(b"\0", 1)[0].decode("cp949", errors="replace")

    def learned(self, actor):
        game = self.game
        head = game.read(actor + 0x6680, 0x30)
        table = struct.unpack_from("<I", head)[0]
        capacity = struct.unpack_from("<I", head, 0x1C)[0]
        if not table or not 0 < capacity <= 2048:
            raise ValueError("배운 스킬 목록 검증 실패")
        raw = game.read(table, capacity * 20)
        out = {}
        for index in range(capacity):
            ptr, key = struct.unpack_from("<II", raw, index * 20)
            if not ptr or not key:
                continue
            try:
                skill = game.read(ptr, 0x1C)
                actual = struct.unpack_from("<I", skill, 8)[0]
                level = struct.unpack_from("<h", skill, 0xC)[0]
                param = struct.unpack_from("<I", skill, 0x18)[0]
                if actual == key and 0 < level <= 100 and param and game.pointer(param) == key:
                    out[key] = {"level": level, "param": param}
            except OSError, struct.error:
                continue
        return out

    def metadata(self, key, param=None):
        if key in self.cache:
            return self.cache[key].copy()
        game = self.game
        param = param or self.lookup(0x3EE0, key, 0xB0)
        if not param:
            return {"id": key, "name": UNKNOWN_SKILL, "description": "", "kind": "unknown", "category": 0}
        raw = game.read(param, 0x78)
        actual, category, name = struct.unpack_from("<III", raw)
        if actual != key:
            raise ValueError("스킬 ID 검증 실패")
        result = {
            "id": key,
            "name": self.text(name, 256),
            "description": self.text(struct.unpack_from("<I", raw, 0x14)[0]),
            "category": category,
            "kind": SKILL_KINDS.get(key, KINDS.get(category, "unknown")),
            "target_mode": struct.unpack_from("<I", raw, 0x48)[0],
            "metadata_source": "game_memory",
        }
        self.cache[key] = result
        if result["name"]:
            KNOWN_NAMES[key] = result["name"]
        return result.copy()

    def catalog(self, state, slots):
        learned = self.learned(state["actor"])
        slot_map = {s["skill"]: s["slot"] for s in slots if s["skill"]}
        out = []
        for key in sorted(set(learned) | set(slot_map)):
            try:
                meta = self.metadata(key, learned.get(key, {}).get("param"))
                meta.update(level=learned.get(key, {}).get("level", 0), slot=slot_map.get(key))
                out.append(meta)
            except OSError, ValueError, struct.error:
                out.append(
                    {
                        "id": key,
                        "name": KNOWN_NAMES.get(key, UNKNOWN_SKILL),
                        "kind": "unknown",
                        "description": "읽기 검증 실패",
                        "level": 0,
                        "slot": slot_map.get(key),
                    }
                )
        return out


def active_effect_skills(game, state):
    """Read the linked effect list used by uSkillEStateGridItem (0xb90315).

    Follow occupied entries only: array slots retained after removal are stale.
    A racing or invalid snapshot raises, so callers can withhold buff input.
    """
    actor = state["actor"]
    head = game.read(actor + 0x404, 0x2C)
    table = struct.unpack_from("<I", head)[0]
    count = struct.unpack_from("<I", head, 8)[0]
    capacity = struct.unpack_from("<I", head, 0x14)[0]
    index = struct.unpack_from("<i", head, 0x24)[0]
    if not table or not 0 < capacity <= 4096 or count > min(capacity, 256):
        raise ValueError("현재 효과 목록 검증 실패")
    seen = set()
    skills = set()
    while index != -1:
        if not 0 <= index < capacity or index in seen or len(seen) >= count:
            raise ValueError("현재 효과 연결 목록 검증 실패")
        seen.add(index)
        node = game.read(table + index * 40, 40)
        effect = struct.unpack_from("<I", node, 0x14)[0]
        if not effect:
            raise ValueError("현재 효과 포인터 검증 실패")
        raw = game.read(effect, 0x18A)
        vtable = struct.unpack_from("<I", raw)[0]
        if not 0 <= vtable - game.base < 0x1959000:
            raise ValueError("현재 효과 객체 검증 실패")
        skill = struct.unpack_from("<H", raw, 0x188)[0]
        if skill:
            skills.add(skill)
        index = struct.unpack_from("<i", node, 0x20)[0]
    if len(seen) != count or game.read(actor + 0x404, 0x2C) != head:
        raise ValueError("현재 효과 목록 변경 중")
    return skills
