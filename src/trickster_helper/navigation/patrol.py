"""Where to look next when no monster (or drill spot) is known nearby.

The game only lists monsters near the character, so finding more means
walking to parts of the map not seen lately. The old patrol walked a fixed
sweep by index: after every fight it turned back to the sweep point it had
left, even when that lay behind it (hunt-events 2026-12-06: back and forth
along one row, 42% of a session without a target).

Here every patrol point the character passes near counts as seen, and the
next goal is the nearest point by walking distance that was not seen
lately. A goal is kept until it is seen or fails, so the character does not
change its mind every tick.
"""

import math

SEEN_RADIUS = 256  # px: points this close to the character count as searched
FRESH = 90  # s: a searched point is skipped for this long
RETRY = 0.3  # s between goal choices after a failure
MARK_STEP = 32  # px the character moves before points are marked again


def center(tile):
    return (tile[0] * 16 + 8, tile[1] * 16 + 8)


class Patrol:
    def __init__(self, terrain, points):
        self.terrain = terrain
        self.points = list(points)
        self.order = {p: i for i, p in enumerate(self.points)}
        self.seen = {}  # point -> time it was last near the character
        self.goal = None
        self.marked_at = None
        self.choose_after = 0

    def __bool__(self):
        return bool(self.points)

    def __len__(self):
        return len(self.points)

    def mark(self, position, now):
        """Count the points around ``position`` as searched."""
        if self.marked_at is not None and math.dist(self.marked_at, position) < MARK_STEP:
            return
        self.marked_at = tuple(position)
        px, py = position
        for point in self.points:
            x, y = center(point)
            if (x - px) ** 2 + (y - py) ** 2 <= SEEN_RADIUS**2:
                self.seen[point] = now

    def fresh(self, point, now):
        seen = self.seen.get(point)
        return seen is not None and now - seen < FRESH

    def next(self, position, now):
        """The patrol point to walk to, or None."""
        self.mark(position, now)
        if self.goal is not None and not self.fresh(self.goal, now):
            return self.goal
        self.goal = None
        if now < self.choose_after or not self.points:
            return None
        start = self.terrain.snap(position)
        steps = self.terrain.distances(start) if start is not None else {}
        reachable = [p for p in self.points if p in steps]
        if not reachable:
            return None
        options = [p for p in reachable if not self.fresh(p, now)]
        if not options:
            # Everything was searched lately: start over from the oldest quarter.
            oldest = sorted(reachable, key=lambda p: self.seen.get(p, 0))
            options = oldest[: max(1, len(oldest) // 4)]
        self.goal = min(options, key=lambda p: (steps[p], self.order[p]))
        return self.goal

    def reached(self, now):
        if self.goal is not None:
            self.seen[self.goal] = now
        self.goal = None

    def failed(self, now):
        """The goal cannot be approached now: skip it for a while."""
        self.reached(now)
        self.choose_after = now + RETRY
