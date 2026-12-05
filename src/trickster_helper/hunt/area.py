"""Read-only area-cast planning from current, targetable monster positions."""

import math
from dataclasses import dataclass, field

from trickster_helper.hunt.planner import identity
from trickster_helper.loot import ground_outside_self, pickup_ground_safe
from trickster_helper.navigation.geometry import (
    clear_of_monsters,
    clear_of_players,
    line_clear,
    safe_point,
    sight_clear,
)


def active(m):
    return m["hp"] > 0 and m["phase"] >= 0 and m.get("targetable", True)


@dataclass
class ClusterPosition:
    position: tuple
    primary: dict
    count: int


def cluster_position(
    skill, state, mobs, eligible, primary, terrain, players, drops, current_count, locked=False, leash=None
):
    """Compare attack positions within one visible movement command."""
    mode = skill.get("cast")
    if mode not in ("instant", "self", "ground"):
        return None
    position = tuple(state["position"])
    reach = skill["range"]
    radius = skill.get("radius", reach)
    travel = 192
    extent = radius + reach if mode == "ground" else min(radius, reach)

    def tile(point):
        return int(point[0]) // 16, int(point[1]) // 16

    local = [
        m
        for m in eligible
        if active(m)
        and math.dist(position, m["position"]) <= travel + extent
        and tile(m["position"]) in terrain.reachable
    ]
    minimum = max(2, skill.get("min_targets", 1), current_count + 1)
    if len(local) < minimum:
        return None
    primary_id = identity(primary)
    local = sorted(local, key=lambda m: (identity(m) != primary_id, math.dist(position, m["position"])))[:32]
    if len(local) < minimum:
        return None
    cx, cy = state["camera"]
    width, height = state["render"]

    def visible(point):
        return safe_point(point[0] - cx, point[1] - cy, width, height)

    start = tile(position)
    origins = [(0, position)]
    for dx in range(-12, 13, 2):
        for dy in range(-12, 13, 2):
            cell = (start[0] + dx, start[1] + dy)
            stand = (cell[0] * 16 + 8, cell[1] * 16 + 8)
            walk = math.dist(position, stand)
            if not 20 <= walk <= travel or not visible(stand) or not ground_outside_self(stand, state):
                continue
            if leash and math.dist(stand, leash[0]) > leash[1]:
                continue
            if cell not in terrain.reachable or not line_clear(terrain, start, cell):
                continue
            if (
                not clear_of_players(stand, players)
                or not clear_of_monsters(stand, mobs)
                or not pickup_ground_safe(stand, drops)
            ):
                continue
            origins.append((walk, stand))
    origins.sort()
    if mode == "ground":
        # Sample around each victim and between pairs. The normal cast planner
        # refines the actual ground click after arrival using a fresh snapshot.
        centers = set()
        for index, mob in enumerate(local):
            x, y = mob["position"]
            left, _, right, bottom = mob.get("bounds", (-24, -64, 24, 8))
            centers.update(((x, y + bottom + 8), (x + left - 8, y), (x + right + 8, y)))
            for other in local[:index]:
                ox, oy = other["position"]
                if math.hypot(x - ox, y - oy) <= 2 * radius:
                    centers.add(((x + ox) / 2, (y + oy) / 2))
        centers = sorted(centers)
    else:
        centers = [stand for _, stand in origins]
        radius = min(radius, reach)
    best = best_score = None
    for center in centers:
        victims = [m for m in local if math.dist(m["position"], center) <= radius]
        if len(victims) < minimum or (best and len(victims) < best.count):
            continue
        victims = [m for m in victims if sight_clear(terrain, tile(center), tile(m["position"]))]
        count = len(victims)
        if count < minimum or (best and count < best.count):
            continue
        included = next((m for m in victims if identity(m) == primary_id), None)
        if locked and included is None:
            continue
        if mode == "ground":
            if tile(center) not in terrain.reachable or not clear_of_monsters(center, mobs):
                continue
            if not clear_of_players(center, players) or not pickup_ground_safe(center, drops):
                continue
            for walk, stand in origins:  # noqa: B007 - walk is read after the for/else
                if math.dist(center, stand) > reach or not line_clear(terrain, tile(stand), tile(center)):
                    continue
                # Check the predicted viewport and validate again at cast time.
                if not safe_point(
                    center[0] - cx + position[0] - stand[0],
                    center[1] - cy + position[1] - stand[1],
                    width,
                    height,
                ):
                    continue
                break
            else:
                continue
        else:
            stand = center
            walk = math.dist(position, stand)
            if mode == "self" and not visible(position):
                continue
        score = (count, -walk, included is not None)
        if best is None or score > best_score:
            target = included or min(victims, key=lambda m: (math.dist(center, m["position"]), identity(m)))
            best = ClusterPosition(stand, target, count)
            best_score = score
    return best


@dataclass
class AttackDecision:
    skill: dict | None = None
    plan: dict | None = None
    approach: dict | None = None
    wait_until: float | None = None
    mana_blocked: bool = False
    blocked: dict = field(default_factory=dict)


def select_attack(skills, scheduler, health, settings, state, mobs, target, terrain, now):
    decision = AttackDecision()
    distance = math.dist(state["position"], target["position"])
    ordered = sorted(
        (s for s in skills if s["enabled"] and s["role"] == "attack"), key=lambda s: (s["slot"], s["id"])
    )
    for skill in ordered:
        key = skill["id"]
        ready = scheduler.next_use.get(key, 0)
        if ready > now + 0.8:
            decision.blocked[key] = "cooldown"
            continue
        cost = scheduler.required_mp(skill, health, settings)
        if health["mp"] < cost:
            decision.blocked[key] = "mp"
            decision.mana_blocked |= cost <= health["max_mp"]
            continue
        mode = skill.get("cast", "target")
        reach = skill["range"]
        if mode == "ground":
            reach += skill.get("radius", reach)
        elif mode in ("instant", "self"):
            reach = min(reach, skill.get("radius", reach))
        if distance > reach:
            decision.blocked[key] = "range"
            if ready <= now and decision.approach is None:
                decision.approach = skill
            continue
        plan = plan_cast(skill, state, mobs, target, terrain, require_target=True, empty_ground=True)
        if plan is None:
            decision.blocked[key] = "no_cast_position"
            continue
        if ready > now:
            decision.blocked[key] = "cooldown"
            decision.wait_until = ready
        else:
            decision.skill = skill
            decision.plan = plan
        break
    return decision


def plan_cast(skill, state, mobs, target=None, terrain=None, require_target=False, empty_ground=False):
    mode = skill.get("cast", "target")
    position = state["position"]
    reach = skill["range"]
    radius = skill.get("radius", reach)
    valid = [m for m in mobs if active(m)]
    if mode == "target":
        if not target or not active(target) or math.dist(target["position"], position) > reach:
            return None
        cx, cy = state["camera"]
        rw, rh = state["render"]
        p = target["position"]
        if not safe_point(p[0] - cx, p[1] - cy - 32, rw, rh):
            return None
        if terrain is not None and not sight_clear(
            terrain, (int(position[0]) // 16, int(position[1]) // 16), (int(p[0]) // 16, int(p[1]) // 16)
        ):
            return None
        return dict(point=p, victims=[target], count=1)
    if mode in ("instant", "self"):
        if mode == "self":
            cx, cy = state["camera"]
            rw, rh = state["render"]
            if not safe_point(position[0] - cx, position[1] - cy, rw, rh):
                return None
        if require_target and target:
            if not active(target):
                return None
            valid = [target] + [m for m in valid if identity(m) != identity(target)]
        victims = [m for m in valid if math.dist(m["position"], position) <= min(reach, radius)]
        if require_target and target and not any(identity(m) == identity(target) for m in victims):
            return None
        return (
            dict(point=position, victims=victims, count=len(victims))
            if len(victims) >= skill.get("min_targets", 1)
            else None
        )
    if mode != "ground":
        return None
    if require_target and target:
        if not active(target) or math.dist(target["position"], position) > reach + radius:
            return None
        others = (
            m
            for m in valid
            if identity(m) != identity(target) and math.dist(m["position"], position) <= reach + radius
        )
        valid = [target] + sorted(others, key=lambda m: math.dist(m["position"], position))[:23]
    else:
        valid = sorted(
            (m for m in valid if math.dist(m["position"], position) <= reach + radius),
            key=lambda m: math.dist(m["position"], position),
        )[:24]
    centers = [tuple(m["position"]) for m in valid] + [tuple(position)]
    cx, cy = state["camera"]
    rw, rh = state["render"]
    left, right = cx + 245, cx + rw - 340
    top, bottom = cy + 155, cy + rh - 250
    if left > right or top > bottom:
        return None
    # A target's feet can lie outside the HUD-safe rectangle or in a blocked
    # cell while nearby ground still covers it. Include that surrounding floor
    # instead of requiring a click on the monster's exact feet.
    for mob in valid:
        x, y = mob["position"]
        d = math.dist((x, y), position)
        if empty_ground:
            left_hit, _, right_hit, bottom_hit = mob.get("bounds", (-24, -64, 24, 8))
            centers.extend(((x, y + bottom_hit + 8), (x + left_hit - 8, y), (x + right_hit + 8, y)))
        centers.append((min(right, max(left, x)), min(bottom, max(top, y))))
        if d:
            for distance in (min(d, reach), max(0, d - radius + 2)):
                centers.append(
                    (
                        position[0] + (x - position[0]) * distance / d,
                        position[1] + (y - position[1]) * distance / d,
                    )
                )
        if terrain is not None and (
            not require_target or target is None or identity(mob) == identity(target)
        ):
            for gy in range(
                max(int(top) // 16, math.ceil((y - radius - 8) / 16)),
                min(int(bottom) // 16, math.floor((y + radius - 8) / 16)) + 1,
            ):
                for gx in range(
                    max(int(left) // 16, math.ceil((x - radius - 8) / 16)),
                    min(int(right) // 16, math.floor((x + radius - 8) / 16)) + 1,
                ):
                    p = (gx * 16 + 8, gy * 16 + 8)
                    if (
                        (gx, gy) in terrain.reachable
                        and math.dist(p, (x, y)) <= radius
                        and math.dist(p, position) <= reach
                    ):
                        centers.append(p)
    for i, a in enumerate(valid):
        ax, ay = a["position"]
        for b in valid[i + 1 :]:
            bx, by = b["position"]
            d = math.hypot(bx - ax, by - ay)
            if not 0 < d <= 2 * radius:
                continue
            mx, my = (ax + bx) / 2, (ay + by) / 2
            centers.append((mx, my))
            height = math.sqrt(max(0, radius * radius - d * d / 4))
            ox, oy = -(by - ay) * height / d, (bx - ax) * height / d
            centers.extend([(mx + ox, my + oy), (mx - ox, my - oy)])
    best = None
    for point in dict.fromkeys(centers):
        if math.dist(point, position) > reach + 1e-6 or not safe_point(point[0] - cx, point[1] - cy, rw, rh):
            continue
        if empty_ground and not clear_of_monsters(point, mobs):
            continue
        if terrain is not None:
            start = (int(position[0]) // 16, int(position[1]) // 16)
            goal = (int(point[0]) // 16, int(point[1]) // 16)
            if not line_clear(terrain, start, goal):
                continue
        victims = [m for m in valid if math.dist(m["position"], point) <= radius + 1e-6]
        if len(victims) < skill.get("min_targets", 1):
            continue
        includes = bool(target and any(identity(m) == identity(target) for m in victims))
        if require_target and target and not includes:
            continue
        # Prefer the interior of a group over the nearest edge of the assumed
        # radius, giving moving enemies more room before the cast lands.
        margin = radius - max(math.dist(m["position"], point) for m in victims)
        score = (len(victims), includes, margin, -math.dist(position, point))
        if best is None or score > best[0]:
            best = (score, dict(point=point, victims=victims, count=len(victims)))
    return best[1] if best else None
