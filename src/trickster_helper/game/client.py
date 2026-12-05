"""Typed snapshots of the client: player/drill state, terrain, portals, actors."""

import math
import struct

from trickster_helper.game.player import decode_player_phase
from trickster_helper.navigation.terrain import Terrain
from trickster_helper.win32.process import ProcessReader


class Game(ProcessReader):
    def portal_regions(self, state):
        """Read occupied sRegion records from this stage's cTable<sRegion*>."""
        address = state["world"] + 0x18D8
        header = self.read(address, 20)
        vtable, table, last, count, capacity = struct.unpack("<5I", header)
        if vtable != self.base + 0x9CB164 or count > capacity or capacity > 8192:
            raise ValueError("맵 전환 구역 테이블 형식이 달라졌습니다.")
        regions = []
        if count:
            if not table or last >= capacity or last + 1 < count:
                raise ValueError("맵 전환 구역 목록이 올바르지 않습니다.")
            entries = [
                ptr
                for ptr, _, _, valid in struct.iter_unpack("<4I", self.read(table, (last + 1) * 16))
                if valid & 255
            ]
            if len(entries) != count or not all(entries):
                raise ValueError("맵 전환 구역 목록이 변경 중입니다.")
            for ptr in entries:
                _, kind, dest, left, top, right, bottom, _ = struct.unpack("<8i", self.read(ptr, 32))
                if kind != 1 and not (kind in (0, 9) and dest > 0):
                    continue
                if not (left <= right and top <= bottom):
                    raise ValueError("맵 전환 구역 범위가 올바르지 않습니다.")
                regions.append((left, top, right, bottom, dest))
        if self.read(address, 20) != header or self.pointer(state["root"] + 0x1B88) != state["map_index"]:
            raise ValueError("맵 전환 중입니다. 잠시 후 드릴을 시작해 주세요.")
        return tuple(sorted(regions))

    def drill_equipment(self, actor, cached):
        equipped = self.pointer(actor + 0x42B4)
        life = struct.unpack("<i", self.read(equipped + 0x28, 4))[0] if equipped else None
        return {
            "equipped_drill": equipped,
            "cached_drill": cached,
            "life": life,
            "drill_equipped": bool(equipped),
            "drill_swap_pending": bool(equipped and equipped != cached),
        }

    def other_characters(self, state):
        table, mask = struct.unpack("<II", self.read(state["root"] + 0x38, 8))
        if not table or mask > 4095 or (mask + 1) & mask:
            raise RuntimeError("캐릭터 목록 검증 실패")
        buckets = struct.unpack("<" + str(mask + 1) + "I", self.read(table, (mask + 1) * 4))
        seen = set()
        players = []
        for node in buckets:
            while node and node not in seen and len(seen) < 2048:
                seen.add(node)
                try:
                    _, entry, node = struct.unpack("<III", self.read(node, 12))
                    actor = self.pointer(entry + 8)
                    if actor == state["actor"] or not actor:
                        continue
                    raw = self.read(actor, 0x70)
                    kind = struct.unpack_from("<H", raw, 0x3A)[0]
                    owner = struct.unpack_from("<I", raw, 0x64)[0]
                    x, y = struct.unpack_from("<hh", raw, 0x6C)
                    if kind == 1 and owner == state["root"] and x >= 0 and y >= 0:
                        players.append((x, y))
                except OSError, struct.error:
                    break
        return players

    def crazy_status(self, root):
        manager = self.pointer(root + 0x570)
        control = self.pointer(manager + 0x1C98)
        if not control:
            return {"crazy_active": False, "crazy_remaining_ms": 0, "gauge_visible": False}
        if self.pointer(control) != self.base + 0x9F5D5C:
            raise RuntimeError("크레이지 상태 구조 검증 실패")
        raw = self.read(control + 0x454, 0x1C)
        remaining = struct.unpack_from("<i", raw, 0x18)[0]
        if not -1000 <= remaining <= 3600000:
            raise RuntimeError("크레이지 남은 시간 검증 실패")
        return {
            "crazy_active": raw[0x14] == 1 and remaining > 0,
            "crazy_remaining_ms": max(0, remaining),
            "gauge_visible": bool(raw[0]),
        }

    def ground_items(self, state, radius=64):
        """Enumerate live actors through the game's actor hash table."""
        table, mask = struct.unpack("<II", self.read(state["root"] + 0x38, 8))
        if not table or mask > 4095 or (mask + 1) & mask:
            raise RuntimeError("주변 아이템 테이블 검증 실패")
        buckets = struct.unpack("<" + str(mask + 1) + "I", self.read(table, (mask + 1) * 4))
        seen = set()
        items = []
        px, py = state["position"]
        for node in buckets:
            while node and node not in seen and len(seen) < 2048:
                seen.add(node)
                try:
                    _, entry, next_node = struct.unpack("<3I", self.read(node, 12))
                    actor = self.pointer(entry + 8)
                    if actor and self.pointer(actor) == self.base + 0x9DDC9C:
                        raw = self.read(actor, 0x224)
                        phase = struct.unpack_from("<i", raw, 0x1C)[0]
                        owner = struct.unpack_from("<I", raw, 0x64)[0]
                        ident = struct.unpack_from("<H", raw, 0x38)[0]
                        x, y = struct.unpack_from("<hh", raw, 0x6C)
                        item = self.pointer(actor + 0x220)
                        ghost = bool(raw[0x180])
                        selectable = not ghost or bool(self.read(state["actor"] + 0x33DC, 1)[0])
                        if (
                            selectable
                            and phase >= 0
                            and owner == state["root"]
                            and not raw[0x184]
                            and item
                            and x >= 0
                            and y >= 0
                            and (radius is None or math.hypot(x - px, y - py) <= radius)
                        ):
                            bounds = struct.unpack_from("<4h", raw, 0x84)
                            if not (
                                -256 <= bounds[0] < bounds[2] <= 256 and -256 <= bounds[1] < bounds[3] <= 256
                            ):
                                bounds = (-28, -48, 28, 16)
                            items.append(
                                {
                                    "actor": actor,
                                    "id": ident,
                                    "position": (x, y),
                                    "bounds": bounds,
                                    "ghost": ghost,
                                }
                            )
                    node = next_node
                except OSError, struct.error:
                    break
        return items

    def animation_state(self, actor):
        vtable = self.pointer(actor)
        if self.pointer(vtable + 0x74) != self.base + 0x2C8CD0:
            raise RuntimeError("캐릭터 동작 상태 함수 검증 실패")
        index = self.pointer(actor + 0x508)
        if index > 8:
            raise RuntimeError("캐릭터 동작 스택 검증 실패")
        code = self.pointer(actor + 0x4E8 + index * 16)
        movement = self.pointer(actor + 0x178)
        transformed = bool(self.read(actor + 0x3D3C, 1)[0])
        return dict(
            actor_phase=decode_player_phase(code, movement, transformed),
            animation_code=code,
            actor_lifecycle=self.pointer(actor + 0x1C),
        )

    def state(self):
        root = self.pointer(self.base + 0xCF2C60)
        actor = self.pointer(root + 0x568)
        world = self.pointer(self.pointer(root + 0x384))
        drill = actor + 0x67D4
        raw = self.read(drill, 0x60)
        if (
            struct.unpack_from("<I", raw)[0] != self.base + 0x9CABFC
            or struct.unpack_from("<I", raw, 4)[0] != root
        ):
            raise RuntimeError("캐릭터/드릴 구조가 예상한 버전과 다릅니다.")
        phase = struct.unpack_from("<i", raw, 0x24)[0]
        pressure = struct.unpack_from("<f", raw, 0x28)[0]
        progress = struct.unpack_from("<f", raw, 0x30)[0] * 0.25
        if not 0 <= phase <= 8 or not math.isfinite(pressure) or not -10 <= pressure <= 210:
            raise RuntimeError("드릴 상태값 검증에 실패했습니다.")
        param = struct.unpack_from("<I", raw, 0x14)[0]
        band = struct.unpack("<h", self.read(param + 0x12, 2))[0] if param else 80
        item = struct.unpack_from("<I", raw, 0xC)[0]
        equipment = self.drill_equipment(actor, item)
        mode_flags = struct.unpack("<H", self.read(actor + 0x6790, 2))[0]
        animation = self.animation_state(actor)
        return {
            "world": world,
            "map_index": self.pointer(root + 0x1B88),
            "root": root,
            "actor": actor,
            "position": struct.unpack("<hh", self.read(actor + 0x6C, 4)),
            "camera": struct.unpack("<hh", self.read(root + 0x560, 4)),
            "actor_bounds": struct.unpack("<4h", self.read(actor + 0x84, 8)),
            "render": struct.unpack("<ii", self.read(self.base + 0xCF9E50, 8)),
            "phase": phase,
            "pressure": pressure,
            "progress": progress,
            "band": band,
            **equipment,
            "drill_mode": bool(mode_flags & 0x0E),
            "mode_flags": mode_flags,
            **animation,
            **self.crazy_status(root),
        }

    def terrain(self, state):
        header = self.read(state["world"] + 0x18C4, 20)
        table, last, count, capacity = struct.unpack_from("<4I", header, 4)
        if not 0 < count <= 32 or last >= 32:
            raise RuntimeError("지도 테이블 검증 실패")
        entries = self.read(table, (last + 1) * 16)
        for i in range(last + 1):
            ptr, _, _, valid = struct.unpack_from("<4I", entries, i * 16)
            if not valid & 255:
                continue
            record = self.read(ptr, 28)
            vtable, kind, grid, sx, sy, width, height = struct.unpack("<7I", record)
            if kind != 1:
                continue
            if (
                vtable != self.base + 0x9CB12C
                or sx != 16
                or sy != 16
                or not 1 <= width <= 2048
                or not 1 <= height <= 2048
            ):
                raise RuntimeError("충돌 지도 형식이 예상과 다릅니다.")
            cells = self.read(grid, width * height)
            if len(cells) != width * height or set(cells) - {0, 1}:
                raise RuntimeError("충돌 지도 데이터 검증 실패")
            return Terrain(width, height, cells, state["position"])
        raise RuntimeError("현재 지도의 충돌 데이터를 찾지 못했습니다.")
