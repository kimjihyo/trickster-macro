"""Plan short walking moves out of a portal's drill exclusion area."""

from collections import deque


def center(tile):
    return tile[0] * 16 + 8, tile[1] * 16 + 8


def crosses_trigger(start, end, region):
    left, top, right, bottom, _ = region
    x, y = start
    dx, dy = end[0] - x, end[1] - y
    if left <= x <= right and top <= y <= bottom:
        # Allow travel along a nearest edge if terrain blocks the direct exit.
        faces = ((x - left, -dx), (right - x, dx), (y - top, -dy), (bottom - y, dy))
        depth = min(distance for distance, _ in faces)
        return not any(distance == depth and outward >= 0 for distance, outward in faces)
    enter, leave = 0, 1
    for value, delta, low, high in ((x, dx, left, right), (y, dy, top, bottom)):
        if not delta:
            if not low <= value <= high:
                return False
            continue
        a, b = (low - value) / delta, (high - value) / delta
        enter, leave = max(enter, min(a, b)), min(leave, max(a, b))
        if enter > leave:
            return False
    return True


def clear_walk(terrain, start, end, portals, *, leave_blocked_tile=False):
    if any(crosses_trigger(start, end, region) for region in portals):
        return False
    # Trace from the actual feet position, which can be off the tile center.
    x, y = (v // 16 for v in start)
    gx, gy = (v // 16 for v in end)
    dx, dy = end[0] - start[0], end[1] - start[1]
    sx, sy = (1 if dx > 0 else -1), (1 if dy > 0 else -1)
    on_floor = terrain.walkable((x, y))
    if not on_floor and not (
        leave_blocked_tile and 0 <= x < terrain.width and 0 <= y < terrain.height and (x, y) != (gx, gy)
    ):
        return False
    while (x, y) != (gx, gy):
        tx = abs((x + (sx > 0)) * 16 - start[0]) * abs(dy)
        ty = abs((y + (sy > 0)) * 16 - start[1]) * abs(dx)
        step_x = x != gx and (y == gy or tx <= ty)
        step_y = y != gy and (x == gx or ty <= tx)
        if (
            step_x
            and step_y
            and on_floor
            and not (terrain.walkable((x + sx, y)) and terrain.walkable((x, y + sy)))
        ):
            return False
        x += sx if step_x else 0
        y += sy if step_y else 0
        next_floor = terrain.walkable((x, y))
        if on_floor and not next_floor:
            return False
        on_floor = next_floor
    return on_floor


def route_entry(terrain, position, clickable):
    x, y = (v // 16 for v in position)
    cells = (
        (i, j)
        for i in range(max(0, x - 20), min(terrain.width, x + 21))
        for j in range(max(0, y - 20), min(terrain.height, y + 21))
        if (i, j) in terrain.reachable
    )
    points = sorted(map(center, cells), key=lambda p: (p[0] - position[0]) ** 2 + (p[1] - position[1]) ** 2)
    return next(
        (
            p
            for p in points
            if clickable(p) and clear_walk(terrain, position, p, terrain.portals, leave_blocked_tile=True)
        ),
        None,
    )


def exit_waypoint(raw, portals, position, safe_tile, clickable=None):
    """Find the nearest reachable exit and a visible first leg around obstacles."""
    origin = tuple(v // 16 for v in position)
    queue = deque([origin])
    parent = {origin: None}
    while queue:
        tile = queue.popleft()
        point = center(tile)
        if tile != origin and safe_tile(tile):
            if clickable is None:
                return tile
            if clickable(point):
                step = tile
                while step != origin:
                    waypoint = center(step)
                    if clickable(waypoint) and clear_walk(raw, position, waypoint, portals):
                        return waypoint
                    step = parent[step]
        for nxt in raw.neighbors(tile):
            if nxt in parent:
                continue
            # Input planning only needs the area within a local screen of the player.
            if clickable and max(abs(nxt[i] - origin[i]) for i in (0, 1)) > 20:
                continue
            start = position if tile == origin else point
            if clear_walk(raw, start, center(nxt), portals):
                parent[nxt] = tile
                queue.append(nxt)
    return None
