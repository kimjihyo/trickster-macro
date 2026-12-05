"""Skill cooldowns, cast confirmation and MP accounting."""


class CastScheduler:
    def __init__(self):
        self.next_use = {}
        self.failures = {}
        self.mp_cost = {}
        self.attempt = None
        self.stats = {"accepted": 0, "unconfirmed": 0}

    def required_mp(self, skill, health, settings):
        reserve = health["max_mp"] * settings.get("mp_reserve_percent", 20) / 100
        return reserve + self.mp_cost.get(skill["id"], 1)

    def choose(self, skills, health, now, distance, settings, buffs=False, active_buffs=()):
        for skill in sorted(skills, key=lambda s: (s.get("slot") or float("inf"), s["id"])):
            if not skill["enabled"] or (skill["role"] == "buff") != buffs:
                continue
            if buffs and (active_buffs is None or skill["id"] in active_buffs):
                continue
            if skill["role"] not in ("attack", "buff") or now < self.next_use.get(skill["id"], 0):
                continue
            if skill["role"] == "attack" and distance > skill["range"]:
                continue
            if health["mp"] < self.required_mp(skill, health, settings):
                continue
            return skill
        return None

    def begin(self, skill, health, target, now):
        self.attempt = {
            "skill": skill.copy(),
            "mp": health["mp"],
            "target": target,
            "time": now,
            "clicked": skill.get("cast", skill.get("target") if skill["role"] == "buff" else "target")
            == "instant",
            "click_at": now + 0.12,
            "click_time": now
            if skill.get("cast", skill.get("target") if skill["role"] == "buff" else "target") == "instant"
            else None,
        }
        self.next_use[skill["id"]] = now + skill["interval"]

    def finish(self, health, now, damage=False):
        a = self.attempt
        if not a:
            return False
        accepted = health["mp"] < a["mp"] or damage
        started = a.get("click_time")
        if started is None:
            started = a["time"]
        if not accepted and now - started < 1.2:
            return False
        key = a["skill"]["id"]
        if accepted:
            self.stats["accepted"] += 1
            self.failures[key] = 0
            if health["mp"] < a["mp"]:
                self.mp_cost[key] = a["mp"] - health["mp"]
        else:
            self.stats["unconfirmed"] += 1
            self.failures[key] = self.failures.get(key, 0) + 1
            delay = 2 ** min(self.failures[key] - 1, 3)
            self.next_use[key] = now + (max(10, delay) if a["skill"]["role"] == "buff" else delay)
        self.attempt = None
        return True

    def cancel(self, now):
        if not self.attempt:
            return
        self.next_use[self.attempt["skill"]["id"]] = now + 0.8
        self.stats["cancelled"] = self.stats.get("cancelled", 0) + 1
        self.attempt = None
