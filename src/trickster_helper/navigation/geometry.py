"""Conservative world-click area, excluding the standard game HUD."""


def safe_point(x, y, width, height):
    return 245 <= x <= width - 340 and 155 <= y <= height - 250


def travel_point(x, y, width, height):
    """World-click area for travel: the screen minus the fixed HUD.

    ``safe_point`` keeps drill/hunt clicks near the centre. Travel must also
    reach portals at the screen edge of small maps (the camera stops at the map
    border: 아쿠아리스 여관's exit is at screen x 824..924). Measured at
    1024x768 on 2026-12-06, anchored to the edges: status bars and party
    (top 125 px), chat, quick slots and menu bar (bottom 135 px) and the quest
    panel's default place on the right. Open windows (the inventory) are
    avoided by the caller.
    """
    if not (16 <= x <= width - 16 and 125 <= y <= height - 135):
        return False
    return not (x >= width - 215 and height - 290 <= y <= height - 200)


def clear_of_players(point, players):
    # Avoid both occupied ground and the visible body above another avatar's feet.
    return all(not (abs(point[0] - x) < 38 and y - 88 < point[1] < y + 28) for x, y in players)


def clear_of_monsters(point, monsters, pad=4):
    for mob in monsters:
        if mob["hp"] <= 0 or not mob.get("targetable", True):
            continue
        x, y = mob["position"]
        left, top, right, bottom = mob.get("bounds", (-24, -64, 24, 8))
        if x + left - pad <= point[0] <= x + right + pad and y + top - pad <= point[1] <= y + bottom + pad:
            return False
    return True


def clear_of_actors(point, actors, pad=6):
    """Outside every non-hostile actor's on-screen hit box (NPCs, pets, players).

    A ground click inside an NPC's box talks to it, so boxes come from the
    actor itself (an NPC may be drawn far above its feet) plus ``pad`` px.
    """
    for actor in actors:
        x, y = actor["position"]
        left, top, right, bottom = actor["bounds"]
        if x + left - pad <= point[0] <= x + right + pad and y + top - pad <= point[1] <= y + bottom + pad:
            return False
    return True


def inside_region(point, region, pad=0):
    left, top, right, bottom = region[:4]
    return left - pad <= point[0] <= right + pad and top - pad <= point[1] <= bottom + pad


def portal_click_blocked(start, point, regions, pad=16, step=4):
    """A click onto a portal (with ``pad`` px margin) or a walk straight through one.

    Only the raw trigger rectangle counts along the way, so a character
    standing in the margin can still be clicked away from the portal.
    """
    if any(inside_region(point, region, pad) for region in regions):
        return True
    distance = max(abs(point[0] - start[0]), abs(point[1] - start[1]))
    samples = max(1, int(distance // step))
    for index in range(1, samples):
        t = index / samples
        probe = (start[0] + (point[0] - start[0]) * t, start[1] + (point[1] - start[1]) * t)
        if any(inside_region(probe, region) for region in regions):
            return True
    return False


def sight_clear(terrain, start, end):
    """Like :func:`line_clear` but the end tile itself may be unwalkable.

    Monsters often stand on tiles the player cannot enter (edges, props); what
    matters is that nothing solid lies between the player and the monster.
    """
    if start == end:
        return start in terrain.reachable
    x, y = start
    gx, gy = end
    dx = gx - x
    dy = gy - y
    nx = abs(dx)
    ny = abs(dy)
    sx = 1 if dx > 0 else -1
    sy = 1 if dy > 0 else -1
    ix = iy = 0
    if (x, y) not in terrain.reachable:
        return False
    while ix < nx or iy < ny:
        decision = (1 + 2 * ix) * ny - (1 + 2 * iy) * nx
        if decision == 0:
            corners = ((x + sx, y), (x, y + sy))
            x += sx
            y += sy
            ix += 1
            iy += 1
            if (x, y) != (gx, gy) and any(c not in terrain.reachable for c in corners):
                return False
        elif decision < 0:
            x += sx
            ix += 1
        else:
            y += sy
            iy += 1
        if (x, y) != (gx, gy) and (x, y) not in terrain.reachable:
            return False
    return True


def line_clear(terrain, start, end):
    """Supercover grid walk, including both sides of diagonal corner crossings."""
    x, y = start
    gx, gy = end
    dx = gx - x
    dy = gy - y
    nx = abs(dx)
    ny = abs(dy)
    sx = 1 if dx > 0 else -1
    sy = 1 if dy > 0 else -1
    ix = iy = 0
    if (x, y) not in terrain.reachable:
        return False
    while ix < nx or iy < ny:
        decision = (1 + 2 * ix) * ny - (1 + 2 * iy) * nx
        if decision == 0:
            if (x + sx, y) not in terrain.reachable or (x, y + sy) not in terrain.reachable:
                return False
            x += sx
            y += sy
            ix += 1
            iy += 1
        elif decision < 0:
            x += sx
            ix += 1
        else:
            y += sy
            iy += 1
        if (x, y) not in terrain.reachable:
            return False
    return True
