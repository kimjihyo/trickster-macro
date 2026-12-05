"""Input arbitration: preserve actions and follow paths without click spam."""

import math


class ActionGate:
    def __init__(self):
        self.until = 0
        self.minimum = 0
        self.busy_seen = False
        self.idle_at = None

    def start(self, now, duration):
        self.minimum = now + 0.25
        self.until = now + max(0.4, duration) + 0.6
        self.busy_seen = False
        self.idle_at = None

    def blocked(self, now, phase):
        if now >= self.until:
            return False
        if phase not in (0, 1, 2):
            self.busy_seen = True
            self.idle_at = None
        elif self.busy_seen:
            if self.idle_at is None:
                self.idle_at = now
            if now >= self.minimum and now - self.idle_at >= 0.15:
                self.until = now
                return False
        return now < self.minimum or self.busy_seen


class MovementLatch:
    def __init__(self):
        self.point = None
        self.sent = 0
        self.suppressed = 0

    def should_send(self, point, position, now):
        if (
            self.point
            and now - self.sent < 0.45
            and math.dist(position, self.point) > 24
            and math.dist(point, self.point) < 48
        ):
            self.suppressed += 1
            return False
        self.point = point
        self.sent = now
        return True


class AimPolicy:
    """Bounded body-point calibration, retaining points with observed responses."""

    def __init__(self):
        self.preferred = {}
        self.trials = {}

    def key(self, mob):
        return mob.get("template", mob.get("max_hp", 0))

    def offset(self, mob):
        return self.preferred.get(self.key(mob), (32, 48, 16)[self.trials.get(self.key(mob), 0) % 3])

    def point(self, mob):
        return (mob["position"][0], mob["position"][1] - self.offset(mob))

    def result(self, mob, offset, success):
        key = self.key(mob)
        if success:
            self.preferred[key] = offset
            self.trials[key] = 0
        elif key not in self.preferred:
            self.trials[key] = self.trials.get(key, 0) + 1


class CursorIntercept:
    """Compensate one short input-frame delay in screen space, with a hard cap."""

    def __init__(self):
        self.previous = None
        self.velocity = None

    def sample(self, point, camera, now):
        screen = (point[0] - camera[0], point[1] - camera[1])
        previous = self.previous
        self.previous = (screen, now)
        if previous is None:
            return point
        dt = now - previous[1]
        delta = (screen[0] - previous[0][0], screen[1] - previous[0][1])
        if not 0.008 <= dt <= 0.15 or math.hypot(*delta) > 40:
            self.velocity = None
            return point
        velocity = (delta[0] / dt, delta[1] / dt)
        if self.velocity is not None:
            velocity = tuple(0.5 * a + 0.5 * b for a, b in zip(velocity, self.velocity, strict=False))
        self.velocity = velocity
        lead = (velocity[0] * 0.025, velocity[1] * 0.025)
        length = math.hypot(*lead)
        if length > 12:
            lead = (lead[0] * 12 / length, lead[1] * 12 / length)
        return (point[0] + lead[0], point[1] + lead[1])
