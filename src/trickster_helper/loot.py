"""Shared read-only loot tracking and ordinary-input approach policy."""

import math

from trickster_helper.navigation.geometry import clear_of_players, line_clear, safe_point


class LootCollector:
    """Try Z up to three times per visible item, stopping on acknowledgement."""

    def __init__(self, now, quick=False):
        self.minimum = now + (0.12 if quick else 0.20)
        self.deadline = now + 2.8
        self.next_key = now
        self.requested = set()
        self.picked = set()
        self.pulses = 0
        self.missing = {}
        self.attempts = {}
        self.focus = None

    def step(self, now, items, *, visible=None):
        current = {(item["actor"], item["id"]) for item in items}
        observed = current if visible is None else {(item["actor"], item["id"]) for item in visible}
        for key in observed:
            self.missing.pop(key, None)
        for key in self.requested - observed - self.picked:
            first = self.missing.setdefault(key, now)
            if now - first >= 0.10:
                self.picked.add(key)
        waiting = self.requested - observed - self.picked
        if not current and not waiting and (self.requested or now >= self.minimum):
            return "done"
        if self.focus not in current:
            self.focus = next(
                ((i["actor"], i["id"]) for i in items if self.attempts.get((i["actor"], i["id"]), 0) < 3),
                None,
            )
            if self.focus is not None:
                self.deadline = max(self.deadline, now + 1.4)
        if not current and now >= self.deadline:
            return "done"
        if current and now >= self.next_key:
            if self.focus is None or self.attempts.get(self.focus, 0) >= 3:
                return "skip"
            self.requested.update(current)
            self.attempts[self.focus] = self.attempts.get(self.focus, 0) + 1
            self.pulses += 1
            self.next_key = now + 0.35
            return "key"
        return "wait"

    def exhausted(self, items):
        return [i for i in items if self.attempts.get((i["actor"], i["id"]), 0) >= 3]

    @staticmethod
    def nearby(items, position):
        return sorted(
            (i for i in items if math.dist(i["position"], position) <= 32),
            key=lambda i: math.dist(i["position"], position),
        )


class DropTracker:
    def __init__(self):
        self.scopes = []
        self.ignored = {}
        self.tracked = {}

    def add(self, point, before, now):
        self.scopes.append({"point": point, "before": set(before), "until": now + 20})
        self.scopes = self.scopes[-24:]

    def eligible(self, items, now):
        self.scopes = [s for s in self.scopes if s["until"] > now]
        self.ignored = {key: until for key, until in self.ignored.items() if until > now}
        self.tracked = {key: entry for key, entry in self.tracked.items() if entry["until"] > now}
        out = []
        for i in items:
            key = (i["actor"], i["id"])
            if key in self.ignored:
                continue
            previous = self.tracked.get(key)
            if previous and math.dist(i["position"], previous["point"]) > 96:
                del self.tracked[key]
            if key in self.tracked or any(
                key not in s["before"] and math.dist(i["position"], s["point"]) <= 80 for s in self.scopes
            ):
                self.tracked[key] = {"until": now + 120, "point": tuple(i["position"])}
                out.append(i)
        return out

    def skip(self, items, now):
        for i in items:
            self.ignored[(i["actor"], i["id"])] = now + 60


def pickup_ground_safe(point, drops):
    x, y = point
    for d in drops:
        left, top, right, bottom = d.get("bounds", (-28, -48, 28, 16))
        pad = 8 if "bounds" in d else 0
        dx = x - d["position"][0]
        dy = y - d["position"][1]
        if left - pad <= dx <= right + pad and top - pad <= dy <= bottom + pad:
            return False
    return True


def ground_outside_self(point, state):
    left, top, right, bottom = state.get("actor_bounds", (-20, -66, 22, 6))
    dx = point[0] - state["position"][0]
    dy = point[1] - state["position"][1]
    return not (left - 2 <= dx <= right + 2 and top - 2 <= dy <= bottom + 2)


Z_REACH = 40  # px from the character that Z still picks up (measured: 32 px 85-100 %)


def closer_ground(terrain, point, distance, margin=8):
    """True if a walkable tile centre is meaningfully closer to ``point``."""
    reachable = getattr(terrain, "reachable", None)
    if reachable is None:
        return True
    gx, gy = int(point[0]) // 16, int(point[1]) // 16
    return any(
        (gx + dx, gy + dy) in reachable
        and math.dist(((gx + dx) * 16 + 8, (gy + dy) * 16 + 8), point) < distance - margin
        for dx in range(-3, 4)
        for dy in range(-3, 4)
    )


class LootApproach:
    @classmethod
    def select(cls, items, position, previous, now):
        """Keep a moving approach stable until its drop disappears."""
        if previous is not None:
            key, navigation = previous
            for item in items:
                if (item["actor"], item["id"]) == key:
                    return item, previous
        target = min(items, key=lambda i: math.dist(i["position"], position))
        return target, ((target["actor"], target["id"]), cls(now))

    def __init__(self, now):
        self.started = now
        self.next_move = 0
        self.next_mode = 0
        self.progress_at = now
        self.last_position = None
        self.waypoint = None
        self.sent_at = 0
        self.goal = None
        self.goal_point = None
        self.best_remaining = None
        self.best_at = now
        self.repeated = {}
        self.failure_reason = ""
        self.staging = False
        self.stages = 0
        self.side_points = set()
        # Tiles from which a move was issued. Coming back to an earlier one
        # means the approach is ping-ponging between two stand points.
        self.origins = []

    @staticmethod
    def tile_center(point):
        return (int(point[0]) // 16 * 16 + 8, int(point[1]) // 16 * 16 + 8)

    def arrived(self, position):
        """The client stops on the centre of the clicked tile, not the exact click."""
        if self.goal_point is None:
            return False
        return (
            math.dist(self.goal_point, position) <= 2
            or math.dist(self.tile_center(self.goal_point), position) <= 2
        )

    def oscillating(self, position):
        tile = (int(position[0]) // 16, int(position[1]) // 16)
        return bool(self.origins) and self.origins[-1] != tile and tile in self.origins

    def issue(self, position, point):
        self.origins.append((int(position[0]) // 16, int(position[1]) // 16))
        return "move", point

    def side_step(self, now, state, item, terrain, players, drops):
        if self.stages >= 2:
            self.failure_reason = "측면 이동 두 번 후에도 접근 경로 없음"
            return "blocked", None
        if state["drill_mode"]:
            if state["actor_phase"] in (0, 1) and now >= self.next_mode:
                self.next_mode = now + 0.6
                return "mode", None
            return "wait", None
        px, py = state["position"]
        cx, cy = state["camera"]
        rw, rh = state["render"]
        candidates = []
        for dx, dy in ((-48, 0), (48, 0), (0, 48), (0, -80), (-48, 32), (48, 32), (-48, -32), (48, -32)):
            tile = ((px + dx) // 16, (py + dy) // 16)
            point = (tile[0] * 16 + 8, tile[1] * 16 + 8)
            if point in self.side_points or self.repeated.get(point, 0) >= 2:
                continue
            if not safe_point(point[0] - cx, point[1] - cy, rw, rh) or not ground_outside_self(point, state):
                continue
            if not clear_of_players(point, players) or not pickup_ground_safe(point, drops):
                continue
            if hasattr(terrain, "reachable") and not line_clear(terrain, (px // 16, py // 16), tile):
                continue
            candidates.append((math.dist(point, item["position"]), tile, point))
        if not candidates:
            self.failure_reason = "측면 이동 가능한 바닥 없음"
            return "blocked", None
        _, self.goal, self.goal_point = min(candidates)
        self.staging = True
        self.stages += 1
        self.side_points.add(self.goal_point)
        self.best_remaining = None
        self.best_at = now
        self.next_move = now + 0.1
        self.waypoint = self.goal_point
        self.sent_at = now
        self.progress_at = now
        return self.issue(state["position"], self.waypoint)

    def cancel_move(self, point, now):
        if self.staging and self.goal_point == point and point in self.side_points:
            self.side_points.remove(point)
            self.stages -= 1
            self.staging = False
            self.goal = None
            self.goal_point = None
        count = self.repeated.get(point, 0)
        if count <= 1:
            self.repeated.pop(point, None)
        else:
            self.repeated[point] = count - 1
        if self.waypoint == point:
            self.waypoint = None
        self.next_move = now + 0.1
        self.best_at = now
        self.progress_at = now

    def refuse(self, point, now):
        """The click guard refused ``point`` (NPC/pet/portal/covered).

        Unlike :meth:`cancel_move` this is not transient: never pick the point
        again and keep the stall timers running so the approach can give up.
        """
        if self.staging and self.goal_point == point:
            self.staging = False
        if self.goal_point == point:
            self.goal = None
            self.goal_point = None
        self.repeated[point] = 2
        if self.waypoint == point:
            self.waypoint = None
        self.next_move = now + 0.1

    def step(self, now, state, item, terrain, players, close=False, drops=()):
        point = item["position"]
        px, py = state["position"]
        distance = math.dist(point, (px, py))
        pickup_radius = 20 if close and "bounds" in item else (32 if close else 64)
        if distance <= pickup_radius:
            return "ready", None
        if close and self.arrived((px, py)) and distance <= 32:
            return "ready", None
        if close and distance <= Z_REACH and not closer_ground(terrain, point, distance):
            # Dropped past the walkable edge: no stand spot gets closer, and Z
            # reaches about two tiles (live 2026-12-06: 36 px from the edge).
            return "ready", None
        if self.last_position is None or math.dist((px, py), self.last_position) > 8:
            self.last_position = (px, py)
            self.progress_at = now
        if now - self.progress_at > 6 or now - self.started > 30:
            return "blocked", None
        if (
            self.waypoint
            and self.goal
            and math.dist(self.waypoint, (px, py)) > 2
            and now - self.progress_at < 0.75
        ):
            pending_path = terrain.path((px // 16, py // 16), self.goal)
            remaining = sum(
                22.63 if a[0] != b[0] and a[1] != b[1] else 16
                for a, b in zip(pending_path, pending_path[1:], strict=False)
            )
            if self.best_remaining is None or remaining < self.best_remaining - 8:
                self.best_remaining = remaining
                self.best_at = now
                self.repeated = {}
            elif now - self.best_at > 2:
                self.failure_reason = "아이템까지 남은 경로가 줄어들지 않음"
                return "blocked", None
            if clear_of_players(self.waypoint, players) and (
                not close or pickup_ground_safe(self.waypoint, drops or [item])
            ):
                return "wait", None
        cx, cy = state["camera"]
        rw, rh = state["render"]
        gx, gy = point[0] // 16, point[1] // 16
        if distance <= pickup_radius and not safe_point(point[0] - cx, point[1] - cy, rw, rh):
            return "ready", None
        choices = []
        reachable = getattr(terrain, "reachable", None)
        for dx in range(-4, 5):
            for dy in range(-4, 5):
                tile = (gx + dx, gy + dy)
                p = (tile[0] * 16 + 8, tile[1] * 16 + 8)
                if reachable is not None and tile not in reachable:
                    continue
                if math.dist(p, point) > (32 if close else 56):
                    continue
                if close and not pickup_ground_safe(p, drops or [item]):
                    continue
                if clear_of_players(p, players):
                    choices.append((math.dist(p, point) * 8 + math.dist(p, (px, py)), tile, p))
        if close and "bounds" in item:
            for dx, dy in (
                (0, 20),
                (-20, 0),
                (20, 0),
                (0, -20),
                (-16, 12),
                (16, 12),
                (-16, -12),
                (16, -12),
                (-24, 0),
                (24, 0),
                (0, 24),
                (-20, 16),
                (20, 16),
                (-20, -16),
                (20, -16),
            ):
                p = (point[0] + dx, point[1] + dy)
                tile = (int(p[0]) // 16, int(p[1]) // 16)
                if reachable is not None and tile not in reachable:
                    continue
                if pickup_ground_safe(p, drops or [item]) and clear_of_players(p, players):
                    choices.append((math.dist(p, point) * 8 + math.dist(p, (px, py)), tile, p))
        if close and "bounds" in item:
            # At a map edge the closest spot may be hidden behind the HUD or
            # the character. Consider the other side before discarding the drop.
            if distance <= 96:
                visible = [
                    c
                    for c in choices
                    if safe_point(c[2][0] - cx, c[2][1] - cy, rw, rh)
                    and line_clear(terrain, (px // 16, py // 16), c[1])
                    and self.repeated.get(c[2], 0) < 2
                ]
                if visible:
                    choices = visible
            near_choices = [
                c
                for c in choices
                if math.dist(c[2], point) <= 20 and (self.stages == 0 or ground_outside_self(c[2], state))
            ]
            if near_choices:
                choices = near_choices
        if not choices and not self.staging:
            if close and distance <= 32:
                return "ready", None
            if close and distance <= 128:
                return self.side_step(now, state, item, terrain, players, drops or [item])
            return "blocked", None
        if (
            self.staging
            and self.goal
            and math.dist(self.goal_point or (self.goal[0] * 16 + 8, self.goal[1] * 16 + 8), (px, py)) <= 8
        ):
            self.staging = False
            self.goal = None
            self.goal_point = None
        if not self.staging:
            clickable = [c for c in choices if ground_outside_self(c[2], state)]
            valid = {p for _, tile, p in clickable}
            if self.goal_point not in valid:
                if clickable:
                    chosen = min(clickable)
                    self.goal = chosen[1]
                    self.goal_point = chosen[2]
                else:
                    return self.side_step(now, state, item, terrain, players, drops or [item])
                self.best_remaining = None
                self.best_at = now
                self.waypoint = None
        goal = self.goal
        if state["drill_mode"]:
            if state["actor_phase"] in (0, 1) and now >= self.next_mode:
                self.next_mode = now + 0.6
                return "mode", None
            return "wait", None
        start = (px // 16, py // 16)
        path = terrain.path(start, goal)
        if not path:
            self.failure_reason = "접근 경로 없음"
            return "blocked", None
        remaining = sum(
            22.63 if a[0] != b[0] and a[1] != b[1] else 16 for a, b in zip(path, path[1:], strict=False)
        )
        if self.best_remaining is None or remaining < self.best_remaining - 8:
            if self.best_remaining is not None:
                self.repeated = {}
            self.best_remaining = remaining
            self.best_at = now
        elif now - self.best_at > 2:
            self.failure_reason = "아이템까지 남은 경로가 줄어들지 않음"
            return "blocked", None
        if now < self.next_move:
            return "wait", None
        if (
            self.waypoint
            and math.dist(self.waypoint, (px, py)) > 2
            and now - self.progress_at < 0.75
            and clear_of_players(self.waypoint, players)
            and (not close or pickup_ground_safe(self.waypoint, drops or [item]))
        ):
            return "wait", None
        candidate = None
        points = [(x * 16 + 8, y * 16 + 8) for x, y in (path[1:] or [goal])]
        if self.goal_point is not None:
            points.append(self.goal_point)
        for p in points:
            x, y = int(p[0]) // 16, int(p[1]) // 16
            step_distance = math.dist(p, (px, py))
            if step_distance > 240 or step_distance < 8:
                continue
            if reachable is not None and not line_clear(terrain, start, (x, y)):
                continue
            if (
                safe_point(p[0] - cx, p[1] - cy, rw, rh)
                and clear_of_players(p, players)
                and (not close or pickup_ground_safe(p, drops or [item]))
                and ground_outside_self(p, state)
            ):
                candidate = p
        if candidate is None and distance <= (32 if close else pickup_radius):
            return "ready", None
        if candidate is None or self.repeated.get(candidate, 0) >= 2:
            if close and distance <= 128:
                return self.side_step(now, state, item, terrain, players, drops or [item])
            self.failure_reason = (
                "화면 안에 접근 경로 없음" if candidate is None else "같은 접근 지점 반복 실패"
            )
            return "blocked", None
        if self.oscillating((px, py)):
            # Back on an earlier stand tile: Z reaches about two tiles, so try
            # it here instead of circling the drop until the approach times out.
            if distance <= 32:
                return "ready", None
            if close and distance <= 128 and not self.staging:
                return self.side_step(now, state, item, terrain, players, drops or [item])
            self.failure_reason = "아이템 주변 같은 위치 왕복"
            return "blocked", None
        self.repeated[candidate] = self.repeated.get(candidate, 0) + 1
        self.waypoint = candidate
        self.sent_at = now
        self.next_move = now + 0.10
        return self.issue((px, py), candidate)
