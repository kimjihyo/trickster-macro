"""Conservative world-click area, excluding the standard game HUD."""


def safe_point(x, y, width, height):
    return 245 <= x <= width - 340 and 155 <= y <= height - 250


def clear_of_players(point, players):
    # Avoid both occupied ground and the visible body above another avatar's feet.
    return all(not (abs(point[0] - x) < 38 and y - 88 < point[1] < y + 28) for x, y in players)


def clear_of_monsters(point, monsters):
    for mob in monsters:
        if mob["hp"] <= 0 or not mob.get("targetable", True):
            continue
        x, y = mob["position"]
        left, top, right, bottom = mob.get("bounds", (-24, -64, 24, 8))
        if x + left - 4 <= point[0] <= x + right + 4 and y + top - 4 <= point[1] <= y + bottom + 4:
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
