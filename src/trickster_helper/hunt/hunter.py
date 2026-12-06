"""Read-only combat state and ordinary input for the analyzed client."""

import math
import struct
import time
from collections import deque

from trickster_helper.game.actors import dead_target_snapshot, live_target_snapshot, living, monsters
from trickster_helper.game.player import hotbar, vitals
from trickster_helper.game.skills import SkillBook, active_effect_skills
from trickster_helper.hunt.area import cluster_position, plan_cast, select_attack
from trickster_helper.hunt.control import ActionGate, AimPolicy, MovementLatch
from trickster_helper.hunt.planner import HuntPlanner, identity
from trickster_helper.hunt.scheduler import CastScheduler
from trickster_helper.hunt.settings import load_settings, policy, validate_settings
from trickster_helper.logs import append_jsonl, log
from trickster_helper.loot import (
    DropTracker,
    LootApproach,
    LootCollector,
    ground_outside_self,
    pickup_ground_safe,
)
from trickster_helper.navigation.geometry import (
    clear_of_monsters,
    clear_of_players,
    line_clear,
    safe_point,
    sight_clear,
)
from trickster_helper.navigation.patrol import Patrol

# Written to hunt-events.jsonl (with the player position) for bug reports.
TRACED_EVENTS = {
    "kill",
    "target_select",
    "target_release",
    "basic_attack",
    "cast_key",
    "cast_cancel",
    "move",
    "cluster_move",
    "auto_attack_seen",
}


LOOT_STALL_SECONDS = 15
# A ground click must keep this far from monster boxes: a monster that walks
# under the cursor turns the move into an attack, and the client then keeps
# basic-attacking it (seen as "basic attacks only" with skills enabled).
MOVE_CLEARANCE = 12
# Approach failures are often momentary (a monster or pet crossing the only
# waypoint). Retry briefly, and only then skip the target for a short time.
APPROACH_GRACE = 0.8  # a covered waypoint clears quickly; longer is idle time
# After an approach fails, monsters near that spot are left alone this long:
# the collision grid can call ground walkable that the client does not let the
# character enter (live: map edges), and the next pick was usually right there.
AVOID_SECONDS = 45
AVOID_RADIUS = 96
# The character swinging (actor_phase not 0/1/2) this long while collecting
# means a monster is fighting over the drops: fight it, then collect.
LOOT_BUSY_FIGHT = 0.8
APPROACH_SKIP_SECONDS = 8
FILTERED_SEARCH_SECONDS = 300  # patrol this long for chosen monsters before pausing
# Retarget to a monster this close (path px) while walking to a farther one.
LOCAL_SWITCH_COST = 200


def signature(slots):
    # An empty potion stack may disappear from the hotbar. Recovery keys are
    # selected from each fresh snapshot, so only other bindings need to match.
    return [
        (s["slot"], s["skill"], s["item"])
        for s in slots
        if s["skill"] or (s["item"] and s.get("category") not in (10, 11))
    ]


class Hunter:
    def __init__(self, engine):
        self.e = engine
        self.settings = load_settings()
        self.skill_catalog = []
        self.skills = []
        self.book = None
        self.scheduler = CastScheduler()
        self.target = None
        self.kills = 0
        self.inputs = 0
        self.next_input = 0
        self.next_scan = 0
        self.mobs = []
        self.next_bar = 0
        self.next_potion = {}
        self.zero_hp_since = None
        self.zero_hp_potion_tried = False
        self.blacklist = {}
        self.avoid = []  # (point, until) where an approach failed
        self.loot_busy_since = None
        self.no_damage_targets = 0
        self.trial_deadline = 0
        self.mode_retries = 0
        self.mode_next = 0
        self.planner = None
        self.planned_route = []
        self.current_path = []
        self.path_cost = 0
        self.path_at = 0
        self.priority_move_since = None
        self.target_since = 0
        self.move_at = 0
        self.move_position = None
        self.attack_started = None
        self.damage_at = 0
        self.last_hp = None
        self.last_damage = False
        self.before_drops = set()
        self.tracker = DropTracker()
        self.collector = None
        self.collector_accounted = 0
        self.collect_at = 0
        self.loot_navigation = None
        self.loot_before_target = False
        self.cluster_move_since = None
        self.finish_trial = False
        self.empty_loot_until = 0
        self.last_ground_scan = 0
        self.ground = []
        self.stage = "준비"
        self.last_action = ""
        self.loot_quiet_until = 0
        self.loot_seen = set()
        self.loot_still_position = None
        self.loot_still_since = 0
        self.loot_sites = {}
        self.loot_until = 0
        self.players = []
        self.next_players = 0
        self.no_target_at = 0
        self.patrol = []  # Patrol: where to search when no monster is known
        self.defense_radius = 0
        self.defense_anchor = None
        self.defense_done = False
        self.missing_since = None
        self.approach_fail_since = None
        self.navigation_retry_at = 0
        self.area_watch = {}
        self.credited_kills = set()
        self.area_damage = False
        self.last_area_plan = None
        self.animation_until = 0
        self.damage_observed = False
        self.loot_busy_since = None
        self.active_buffs = None
        self.buff_read_error = ""
        self.action_gate = ActionGate()
        self.movement = MovementLatch()
        self.path_goal = None
        self.path_refresh = 0
        self.aim = AimPolicy()
        self.trace = deque(maxlen=100)
        self.session = time.time_ns()

    def record(self, event, now, **details):
        if event in ("cast_key", "basic_attack", "buff_key"):
            self.own_action_at = now
        elif event in ("move", "cluster_move", "loot_approach"):
            self.last_move = (now, details.get("point"))
        entry = dict(event=event, time=round(now, 3), session=self.session, **details)
        self.trace.append(entry)
        if hasattr(self.e, "last_state") and (event.startswith("loot_") or event in TRACED_EVENTS):
            entry = dict(
                entry, position=self.e.last_state.get("position") if hasattr(self.e, "last_state") else None
            )
            append_jsonl("hunt-events.jsonl", entry)

    def read_active_buffs(self, state):
        try:
            self.active_buffs = active_effect_skills(self.e.game, state)
            self.buff_read_error = ""
        except (OSError, ValueError, struct.error) as exc:
            self.active_buffs = None
            self.buff_read_error = str(exc)
        return self.active_buffs

    def apply_settings(self, settings):
        self.settings = validate_settings(settings)
        self.skills = [policy(s, self.settings) for s in self.skill_catalog]
        self.scheduler = CastScheduler()
        self.target = None
        self.attack_started = None
        self.planned_route = []
        self.current_path = []

    def inspect_skills(self, state):
        self.page, self.slots = hotbar(self.e.game, state)
        self.bar_signature = signature(self.slots)
        self.book = SkillBook(self.e.game)
        self.skill_catalog = self.book.catalog(state, self.slots)
        self.settings = load_settings()
        self.skills = [policy(s, self.settings) for s in self.skill_catalog]
        self.e.events.put(("hunt_catalog", self.skill_catalog))
        return self.skill_catalog

    def prepare(self, state):
        self.read_active_buffs(state)
        self.inspect_skills(state)
        self.health = vitals(self.e.game, state)
        self.planner = HuntPlanner(self.e.terrain)
        self.target = None
        self.scheduler = CastScheduler()
        self.next_bar = 0
        self.tracker = DropTracker()
        self.collector = None
        self.area_watch = {}
        self.credited_kills = set()
        self.mobs = monsters(self.e.game, state)
        self.planner.choose(
            state["position"],
            self.huntable(self.mobs, state),
            {},
            time.monotonic(),
            self.settings["max_monster_hp"],
            self.settings["prefer_weak"],
        )
        self.planned_route = [
            {"actor": m["actor"], "id": m["id"], "position": m["position"]} for m in self.planner.route
        ]
        self.current_path = self.planner.path
        self.path_cost = self.planner.cost
        self.patrol = Patrol(self.e.terrain, self.e.terrain.route(192, state["position"]))
        self.no_target_at = 0
        names = [f"F{s['slot']} {s['name']}" for s in self.skills if s["enabled"]]
        self.e.notify(
            f"사냥 준비: 메모리 몬스터 {len([m for m in self.mobs if living(m)])} / 경로 거리로 목표 선택 / "
            + ", ".join(names)
            + " / 사냥 설정에서 변경할 수 있습니다."
        )

    def monster_choice(self, state):
        """Monster names to hunt, or None for every monster.

        Drill defense ignores the filter: it fights whatever comes close.
        """
        if self.defense_radius:
            return None
        return self.settings.get("monster_filter")

    def huntable(self, mobs, state):
        only = self.monster_choice(state)
        return list(mobs) if only is None else [m for m in mobs if m.get("name") in only]

    def wanted_items(self, items):
        # While drilling, monster drops follow the drill's own item filter.
        key = "drill_item_filter" if getattr(self.e, "mode", "hunt") == "drill" else "item_filter"
        only = self.settings.get(key)
        return list(items) if only is None else [i for i in items if i.get("name") in only]

    def reset(self):
        self.loot_sites.clear()
        self.target = None
        self.scheduler.attempt = None
        self.next_input = time.monotonic() + 0.25
        self.collector = None
        self.mode_retries = 0
        self.missing_since = None
        self.no_damage_targets = 0
        self.trial_deadline = time.monotonic() + 180
        self.finish_trial = False
        self.attack_started = None
        self.next_scan = 0
        self.path_at = 0
        self.stage = "목표 탐색"
        self.area_watch = {}
        self.action_gate = ActionGate()
        self.movement = MovementLatch()
        self.path_goal = None
        self.zero_hp_since = None
        self.zero_hp_potion_tried = False

    def report(self):
        return dict(
            hunt_area_plan=self.last_area_plan,
            hunt_area_watched=len(self.area_watch),
            hunt_input_tracking=getattr(self.e.mouse, "last_tracked_click", None),
            hunt_recent_events=list(self.trace)[-20:],
            hunt_move_suppressed=self.movement.suppressed,
            hunt_active_buffs=sorted(self.active_buffs) if self.active_buffs is not None else None,
            hunt_buff_read_error=self.buff_read_error,
            hunt_kills=self.kills,
            hunt_inputs=self.inputs,
            hunt_target=self.target,
            health=getattr(self, "health", {}),
            hunt_stage=self.stage,
            hunt_action=self.last_action,
            hunt_visible_monsters=len([m for m in self.mobs if living(m)]),
            hunt_route=self.planned_route,
            hunt_path=self.current_path,
            hunt_path_cost=round(self.path_cost, 1),
            hunt_skills=[
                {
                    k: s.get(k)
                    for k in (
                        "id",
                        "name",
                        "slot",
                        "role",
                        "enabled",
                        "interval",
                        "range",
                        "cast",
                        "radius",
                        "min_targets",
                    )
                }
                for s in self.skills
            ],
            hunt_casts=self.scheduler.stats,
            hunt_planner_nodes=self.planner.visited if self.planner else 0,
        )

    def key(self, key, now, delay=0.12):
        self.e.mouse.tap_key(key)
        self.inputs += 1
        self.next_input = now + delay

    def use_potion(self, stat, category, now):
        if now < self.next_potion.get(stat, 0):
            return False
        potion = next(
            (slot for slot in self.slots if slot.get("category") == category and slot.get("count", 0) > 0),
            None,
        )
        if potion is None:
            return False
        self.key(potion["key"], now, 0.15)
        if stat == "hp":
            self.scheduler.attempt = None
        self.next_potion[stat] = now + 1.2
        self.last_action = stat.upper() + " 회복약"
        return True

    def visible(self, point, state):
        x, y = point
        cx, cy = state["camera"]
        rw, rh = state["render"]
        return safe_point(x - cx, y - cy, rw, rh)

    def ground_items(self, state, now):
        if now >= self.last_ground_scan:
            self.ground = self.e.game.ground_items(state, radius=None)
            self.last_ground_scan = now + 0.06
        return self.ground

    def approach(self, point, state, now):
        e = self.e
        px, py = state["position"]
        goal = self.planner.stand(point)
        if goal is None:
            return False
        # The grid can call the character's own tile solid; plan from the
        # nearest walkable one or no path exists at all.
        start = self.planner.snap((px, py)) or (px // 16, py // 16)
        if self.path_goal != goal or now >= self.path_refresh or not self.current_path:
            self.current_path = e.terrain.path(start, goal)
            self.path_goal = goal
            self.path_refresh = now + 0.4
            self.path_cost = sum(
                22.4 if a[0] != b[0] and a[1] != b[1] else 16
                for a, b in zip(self.current_path, self.current_path[1:], strict=False)
            )
        candidate = None
        obstacles = self.ground_items(state, now) + self.blockers()

        def safe_waypoint(tile):
            x, y = tile
            p = (x * 16 + 8, y * 16 + 8)
            if (
                16 <= math.dist(p, (px, py)) <= 240
                and self.visible(p, state)
                and clear_of_players(p, self.players)
                and clear_of_monsters(p, self.mobs, MOVE_CLEARANCE)
                and pickup_ground_safe(p, obstacles)
                and ground_outside_self(p, state)
                and line_clear(e.terrain, start, tile)
            ):
                return p
            return None

        for tile in self.current_path:
            waypoint = safe_waypoint(tile)
            if waypoint is not None:
                candidate = waypoint
        if candidate is None and self.current_path:
            # Every path tile on screen is covered (monsters, pet, drops, HUD):
            # step to a free neighbouring tile that still gets closer.
            goal_point = (goal[0] * 16 + 8, goal[1] * 16 + 8)
            here = math.dist((px, py), goal_point)
            near = {
                (x + dx, y + dy)
                for x, y in self.current_path[:16]
                for dx in (-1, 0, 1)
                for dy in (-1, 0, 1)
                if (x + dx, y + dy) in e.terrain.reachable
            }
            sidesteps = [w for w in map(safe_waypoint, near) if w and math.dist(w, goal_point) < here - 8]
            if sidesteps:
                candidate = min(sidesteps, key=lambda p: (math.dist(p, goal_point), math.dist(p, (px, py))))
        if candidate is None and self.current_path and math.dist(point, (px, py)) <= 96:
            # The last path tile may be occupied by the monster itself.
            alternatives = []
            for x in range(goal[0] - 2, goal[0] + 3):
                for y in range(goal[1] - 2, goal[1] + 3):
                    waypoint = safe_waypoint((x, y))
                    if waypoint and math.dist(waypoint, point) < math.dist((px, py), point):
                        alternatives.append(waypoint)
            if alternatives:
                candidate = min(alternatives, key=lambda p: (math.dist(p, point), math.dist(p, (px, py))))
        if candidate is not None:
            self.stage = "대상으로 이동"
            if self.movement.should_send(candidate, (px, py), now):
                if self.click_loot_ground(candidate, state, obstacles):
                    self.inputs += 1
                    self.record("move", now, point=candidate)
            self.next_input = now + 0.05
            return True
        return False

    def abandon(self, now, reason, skip=20):
        if self.target:
            self.record(
                "target_release", now, target=identity(self.target), hp=self.target["hp"], reason=reason
            )
            self.blacklist[identity(self.target)] = now + skip
        self.missing_since = None
        self.target = None
        self.attack_started = None
        self.scheduler.attempt = None
        self.last_action = reason

    def watch_auto_attack(self, state, now):
        """Trace actions the helper did not ask for (diagnostics only).

        With skills enabled the client may still swing basic attacks when a
        ground click lands on a monster; record the animation code and the
        last ground click so the cause can be confirmed from hunt-events.jsonl.
        """
        phase = state.get("actor_phase", 0)
        if phase in (0, 1, 2) or self.scheduler.attempt or now < getattr(self, "auto_attack_logged", 0):
            return
        if now - getattr(self, "own_action_at", -1e9) < 2.5:
            return
        self.auto_attack_logged = now + 3
        moved_at, point = getattr(self, "last_move", (None, None))
        self.record(
            "auto_attack_seen",
            now,
            actor_phase=phase,
            animation_code=state.get("animation_code"),
            last_click=point,
            last_click_age=round(now - moved_at, 2) if moved_at is not None else None,
            target=identity(self.target) if self.target else None,
        )

    def approach_failed(self, now, reason):
        """Wait out a momentary block; give up on the target only if it lasts."""
        if self.approach_fail_since is None:
            self.approach_fail_since = now
        self.path_goal = None
        self.next_input = now + 0.15
        if now - self.approach_fail_since < APPROACH_GRACE:
            self.stage = "접근 지점 재탐색"
            return
        if self.damage_observed:
            log.info("공격 중이던 대상에 접근할 수 없어 다른 대상으로 넘어갑니다.")
        self.avoid_area(now)
        self.abandon(now, reason, APPROACH_SKIP_SECONDS)

    def avoid_area(self, now):
        if self.target:
            self.avoid.append((tuple(self.target["position"]), now + AVOID_SECONDS))

    def approachable(self, mobs, now):
        """Monsters away from spots where an approach recently failed."""
        self.avoid = [(p, until) for p, until in self.avoid if until > now]
        return [m for m in mobs if all(math.dist(m["position"], p) > AVOID_RADIUS for p, _ in self.avoid)]

    def track_kill_site(self, point, before, now, origin):
        self.tracker.add(point, before, now)
        if origin is not None and math.dist(origin, point) > 80:
            self.loot_sites[tuple(point)] = now + 12
        if self.collector is None:
            self.collector = LootCollector(now)
            self.collector_accounted = 0
            self.collect_at = 0
            self.loot_navigation = None
            self.loot_seen = set()
            self.loot_still_position = None
            self.loot_still_since = now
        self.collector.deadline = max(self.collector.deadline, now + 2.8)
        self.loot_quiet_until = max(self.loot_quiet_until, now + 0.65)
        self.loot_until = now + 2.8

    def confirm_kill(self, mob, before, now, origin=None):
        key = identity(mob)
        if key in self.credited_kills:
            return
        self.credited_kills.add(key)
        self.kills += 1
        self.e.attempts = self.kills
        self.record("kill", now, target=key, death_position=mob["position"])
        self.track_kill_site(mob["position"], before, now, origin)
        self.finish_trial = bool(self.e.trial and self.kills - self.e.trial_start >= self.e.trial)
        self.loot_busy_since = None
        self.stage = "드롭 확인"
        self.e.notify(f"처치 확인 {self.kills}마리 — 전투 종료 후 드롭 수집")

    def remember_area(self, skill, plan, state, now, baseline=None):
        if not skill.get("area", skill.get("cast") in ("instant", "ground", "self")):
            return
        if baseline is None:
            baseline = {identity(i) for i in self.ground_items(state, now)}
        for mob in plan["victims"]:
            key = identity(mob)
            if key not in self.area_watch:
                self.area_watch[key] = dict(mob=mob.copy(), before=baseline, until=now + 8)
            else:
                self.area_watch[key]["until"] = now + 8
        self.last_area_plan = dict(
            skill=skill["id"], cast=skill.get("cast", "target"), point=plan["point"], targets=plan["count"]
        )

    def observe_area(self, state, now):
        current = {identity(m): m for m in self.mobs}
        for key, watch in list(self.area_watch.items()):
            if now > watch["until"] or key in self.credited_kills:
                del self.area_watch[key]
                continue
            fresh = current.get(key)
            if fresh is None:
                fresh = dead_target_snapshot(self.e.game, state, watch["mob"])
            if fresh is None:
                continue
            if fresh["hp"] < watch["mob"]["hp"]:
                self.area_damage = True
            if fresh["hp"] <= 0:
                death = dict(
                    fresh,
                    position=fresh["position"] if min(fresh["position"]) >= 0 else watch["mob"]["position"],
                )
                self.confirm_kill(death, watch["before"], now, state["position"])
                del self.area_watch[key]
            else:
                watch["mob"] = fresh.copy()

    def refresh_target(self, state, now):
        if now >= self.next_scan:
            self.mobs = monsters(self.e.game, state)
            self.next_scan = now + 0.15
            # An actor/ID pair can be reused by a later spawn. Deduplicate a
            # death only until a fresh scan sees that pair alive again.
            self.credited_kills.difference_update(identity(m) for m in self.mobs if living(m))
        self.observe_area(state, now)
        if not self.target:
            return
        fresh = next((m for m in self.mobs if identity(m) == identity(self.target)), None)
        if fresh is None:
            fresh = live_target_snapshot(self.e.game, state, self.target)
            if fresh is None:
                fresh = dead_target_snapshot(self.e.game, state, self.target)
        if fresh is not None:
            self.missing_since = None
        if fresh and fresh["hp"] <= 0:
            death = dict(
                fresh, position=fresh["position"] if min(fresh["position"]) >= 0 else self.target["position"]
            )
            self.confirm_kill(death, self.before_drops, now, state["position"])
            self.target = None
            self.attack_started = None
            attempt = self.scheduler.attempt
            if attempt and attempt["clicked"] and not attempt["skill"].get("area"):
                self.scheduler.attempt = None
            return
        if fresh is None or not living(fresh):
            if self.missing_since is None:
                self.missing_since = now
            if now - self.missing_since < 1.2:
                self.stage = "현재 대상 재확인"
                return
            if self.damage_observed or self.attack_started is not None:
                self.track_kill_site(self.target["position"], self.before_drops, now, state["position"])
            self.abandon(now, "대상 이탈 / 재탐색")
            return
        self.missing_since = None
        self.last_damage = self.last_hp is not None and fresh["hp"] < self.last_hp
        if self.last_damage:
            self.damage_at = now
            self.no_damage_targets = 0
            self.damage_observed = True
        self.last_hp = fresh["hp"]
        self.target = fresh
        if self.last_damage and getattr(self, "basic_aim", None):
            mob, offset, sent = self.basic_aim
            if identity(mob) == identity(fresh) and now - sent < 1.5:
                self.aim.result(mob, offset, True)

    def click_loot_ground(self, point, state, items):
        def resolve():
            latest = self.e.game.state()
            if latest["root"] != state["root"] or latest["map_index"] != state["map_index"]:
                return None, None
            if latest.get("actor_phase", 0) not in (0, 1, 2):
                return None, None
            if (
                not self.visible(point, latest)
                or not pickup_ground_safe(point, items)
                or not ground_outside_self(point, latest)
                or not clear_of_monsters(point, monsters(self.e.game, latest), MOVE_CLEARANCE)
            ):
                return None, None
            return point, latest

        tracked = getattr(self.e.mouse, "click_tracked", None)
        if tracked:
            return tracked(resolve, predict=False)
        if not clear_of_monsters(point, self.mobs):
            return False
        self.e.mouse.click(point, state)
        return True

    def blockers(self):
        """NPC/pet/player boxes kept by the engine (empty in unit-test engines)."""
        return list(getattr(self.e, "blockers", None) or [])

    def refused(self, point):
        """Whether the last failed ground click was refused by the click guard."""
        refusal = getattr(self.e.mouse, "last_refusal", None)
        return bool(refusal) and tuple(refusal["point"]) == tuple(point) and time.time() - refusal["time"] < 2

    def loot_stalled(self, keys, now):
        """True once the same drops have stayed uncollected for LOOT_STALL_SECONDS."""
        if not keys or keys != getattr(self, "stall_keys", None):
            self.stall_keys = keys
            self.stall_since = now
            return False
        return now - self.stall_since >= LOOT_STALL_SECONDS

    def collect(self, state, now):
        # Unchosen items stay obstacles for clicks but are never collected.
        items = self.tracker.eligible(self.wanted_items(self.ground_items(state, now)), now)
        keys = {identity(i) for i in items}
        unverified = (
            (self.loot_seen - keys)
            - (self.collector.requested if self.collector else set())
            - set(self.tracker.ignored)
        )
        if unverified:
            self.record("loot_unverified_removal", now, keys=sorted(unverified))
        if keys - self.loot_seen:
            self.loot_quiet_until = max(self.loot_quiet_until, now + 0.35)
            self.record(
                "loot_detected",
                now,
                items=[
                    dict(key=identity(i), position=i["position"], bounds=i.get("bounds"))
                    for i in items
                    if identity(i) not in self.loot_seen
                ],
            )
        self.loot_seen = keys
        if self.loot_stalled(keys, now):
            self.tracker.skip(items, now)
            self.e.loot_skipped = getattr(self.e, "loot_skipped", 0) + len(items)
            self.record(
                "loot_skip",
                now,
                reason=f"{LOOT_STALL_SECONDS}초 동안 줍기 진전 없음",
                items=[dict(key=identity(i), position=i["position"]) for i in items],
            )
            log.warning(
                "줍기 %d초 정체 — 아이템 %d개를 건너뛰고 사냥을 계속합니다.", LOOT_STALL_SECONDS, len(items)
            )
            self.collector = None
            self.loot_navigation = None
            self.loot_sites.clear()
            self.e.pickup_target = None
            return False
        if not self.collector and items:
            self.collector = LootCollector(now, quick=True)
            self.collector_accounted = 0
            self.loot_navigation = None
        if not self.collector:
            return False
        if now < self.collect_at:
            return True
        self.collect_at = now + 0.05
        self.stage = "드롭 수집 완료 대기"
        if state.get("actor_phase", 0) not in (0, 1, 2):
            if self.loot_busy_since is None:
                self.loot_busy_since = now
            if now - self.loot_busy_since >= LOOT_BUSY_FIGHT and any(
                living(m) and math.dist(m["position"], state["position"]) <= 128
                for m in self.huntable(self.mobs, state)
            ):
                # A monster is fighting over the drops: let the hunt take it on.
                # The drops stay queued and the stall clock restarts.
                self.stall_since = now
                self.stage = "줍기 중 근처 몬스터와 교전"
                return False
            if self.loot_navigation:
                self.loot_navigation[1].best_at = now
                self.loot_navigation[1].progress_at = now
            self.collector.deadline = max(self.collector.deadline, now + 1.5)
            self.stage = "공격 동작 종료 후 수집 대기"
            return True
        self.loot_busy_since = None
        position = tuple(state["position"])
        for site, until in list(self.loot_sites.items()):
            if any(math.dist(i["position"], site) <= 80 for i in items):
                self.loot_quiet_until = max(self.loot_quiet_until, now + 1.2)
                del self.loot_sites[site]
            elif now >= until:
                del self.loot_sites[site]
        if not items and self.loot_sites and not self.collector.pulses:
            site = min(self.loot_sites, key=lambda p: math.dist(position, p))
            if math.dist(position, site) > 80 and self.approach(site, state, now):
                self.stage = "원거리 처치 위치로 이동"
                return True
            del self.loot_sites[site]
            self.loot_quiet_until = max(self.loot_quiet_until, now + 1.2)
        if self.loot_still_position is None or math.dist(position, self.loot_still_position) > 2:
            self.loot_still_position = position
            self.loot_still_since = now
        # Once Z is sent, observe its result before any new movement command.
        pending = self.collector.pulses > 0
        if items and not pending:
            target, self.loot_navigation = LootApproach.select(items, position, self.loot_navigation, now)
            key = identity(target)
            self.e.pickup_target = target.copy()
            obstacles = self.ground_items(state, now) + [m for m in self.mobs if living(m)] + self.blockers()
            action, point = self.loot_navigation[1].step(
                now, state, target, self.e.terrain, self.players, close=True, drops=obstacles
            )
            if action != "ready":
                self.collector.deadline = max(self.collector.deadline, now + 1.5)
                if action == "mode":
                    self.key(0x44, now, 0.2)
                elif action == "move":
                    if self.click_loot_ground(point, state, obstacles):
                        self.inputs += 1
                        self.next_input = now + 0.2
                        self.loot_still_since = now
                        self.record("loot_approach", now, point=point)
                    elif self.refused(point):
                        self.loot_navigation[1].refuse(point, now)
                    else:
                        self.loot_navigation[1].cancel_move(point, now)
                elif action == "blocked":
                    self.tracker.skip([target], now)
                    self.e.loot_skipped = getattr(self.e, "loot_skipped", 0) + 1
                    self.record(
                        "loot_skip",
                        now,
                        reason=self.loot_navigation[1].failure_reason or "안전한 접근 실패",
                        target=key,
                        item_position=target["position"],
                        distance=round(math.dist(target["position"], position), 2),
                        bounds=target.get("bounds"),
                    )
                    self.loot_navigation = None
                return True
            if now - self.loot_still_since < 0.15:
                self.stage = "이동 종료 확인 후 Z 줍기"
                return True
        near = self.collector.nearby(items, position)
        action = self.collector.step(now, near, visible=items)
        picked = len(self.collector.picked) - self.collector_accounted
        self.e.pickups += picked
        self.collector_accounted = len(self.collector.picked)
        if picked:
            self.loot_quiet_until = max(self.loot_quiet_until, now + 0.25)
            self.record("loot_removed", now, count=picked, keys=sorted(self.collector.picked))
        if action == "key":
            self.key(0x5A, now, 0.12)
            self.e.pickup_keys += 1
            self.record(
                "loot_z",
                now,
                items=[
                    dict(
                        key=identity(i),
                        position=i["position"],
                        distance=round(math.dist(i["position"], position), 2),
                        bounds=i.get("bounds"),
                        attempt=self.collector.attempts.get(identity(i), 0),
                    )
                    for i in near
                ],
            )
        elif action == "skip":
            failed = self.collector.exhausted(near)
            self.tracker.skip(failed, now)
            self.e.loot_skipped = getattr(self.e, "loot_skipped", 0) + len(failed)
            self.record(
                "loot_skip",
                now,
                reason="Z 획득 미확인",
                items=[
                    dict(
                        key=identity(i),
                        position=i["position"],
                        distance=round(math.dist(i["position"], position), 2),
                    )
                    for i in failed
                ],
            )
            if len(failed) < len(near):
                self.collector.focus = None
                return True
            self.collector = LootCollector(now, quick=True)
            self.collector_accounted = 0
            self.loot_navigation = None
        elif action == "done":
            if items or (self.loot_sites and self.collector.pulses):
                self.collector = LootCollector(now, quick=True)
                self.collector_accounted = 0
                self.loot_navigation = None
            elif not self.loot_sites and now >= self.loot_quiet_until:
                self.collector = None
                self.loot_until = 0
                self.e.pickup_target = None
                if self.finish_trial:
                    self.e.pause("3마리 처치 및 자동 줍기 시범 완료. 오버레이에서 사냥 시작으로 계속합니다.")
        return True

    def fresh_click_target(self, state):
        latest = self.e.game.state()
        if latest["root"] != state["root"] or latest["map_index"] != state["map_index"]:
            return None, None
        fresh = self.read_attack_target(latest)
        if not fresh:
            return None, None
        return self.aim.point(fresh), latest

    def read_attack_target(self, state):
        fresh = live_target_snapshot(self.e.game, state, self.target) if self.target else None
        if fresh is None or not living(fresh):
            self.next_scan = 0
            return None
        self.target = fresh
        return fresh

    def click_current_target(self, state, basic_at=None):
        expected = identity(self.target) if self.target else None
        started = time.monotonic()

        def resolve():
            if not self.target or identity(self.target) != expected:
                return None, None
            point, latest = self.fresh_click_target(state)
            if point is None or not self.visible(point, latest) or not clear_of_players(point, self.players):
                return None, None
            if basic_at is not None:
                decision = self.choose_attack(latest, basic_at + (time.monotonic() - started))
                if decision.skill or decision.wait_until is not None or decision.approach:
                    return None, None
            return point, latest

        tracked = getattr(self.e.mouse, "click_tracked", None)
        if tracked:
            return tracked(resolve)
        point, latest = resolve()
        if point is None:
            return False
        self.e.mouse.click(point, latest)
        return True

    def choose_attack(self, state, now):
        return select_attack(
            self.skills,
            self.scheduler,
            self.health,
            self.settings,
            state,
            self.mobs,
            self.target,
            self.e.terrain,
            now,
        )

    def opening_radius(self, now):
        for skill in sorted(self.skills, key=lambda s: s.get("slot") or 99):
            if not skill["enabled"] or skill["role"] != "attack":
                continue
            if self.scheduler.next_use.get(skill["id"], 0) > now + 0.8:
                continue
            if self.health["mp"] < self.scheduler.required_mp(skill, self.health, self.settings):
                continue
            if skill.get("cast") in ("instant", "self"):
                return min(skill["range"], skill.get("radius", skill["range"]))
            break
        return 0

    def ground_skill_click(self, skill, state):
        latest_plan = None
        latest_state = None

        def resolve():
            nonlocal latest_plan, latest_state
            latest_state = self.e.game.state()
            if latest_state["root"] != state["root"] or latest_state["map_index"] != state["map_index"]:
                return None, None
            current = monsters(self.e.game, latest_state)
            target = (
                next((m for m in current if identity(m) == identity(self.target) and living(m)), None)
                if self.target
                else None
            )
            if target is None:
                return None, None
            latest_plan = plan_cast(
                skill, latest_state, current, target, self.e.terrain, require_target=True, empty_ground=True
            )
            return (latest_plan["point"], latest_state) if latest_plan else (None, None)

        tracked = getattr(self.e.mouse, "click_tracked", None)
        if tracked:
            sent = tracked(resolve, predict=False)
        else:
            point, latest = resolve()
            sent = point is not None
            if sent:
                self.e.mouse.click(point, latest)
        return (latest_plan, latest_state) if sent else (None, None)

    def cancel_attack_selection(self, state, now, reason):
        attempt = self.scheduler.attempt
        latest = self.e.game.state()
        if latest["root"] != state["root"] or latest["map_index"] != state["map_index"]:
            self.e.pause("맵이 바뀌어 스킬 지정을 중단했습니다.")
            return True
        self.e.mouse.cancel_skill(latest)
        self.inputs += 1
        self.scheduler.cancel(now)
        self.next_input = now + 0.12
        self.next_scan = 0
        self.last_action = "스킬 지정 취소 후 사냥 계속"
        self.record("cast_cancel", now, skill=attempt["skill"]["id"], reason=reason)
        return True

    def handle_cast(self, state, now):
        a = self.scheduler.attempt
        if not a:
            return False
        skill = a["skill"]
        self.stage = "스킬 시전 확인"
        mode = skill.get(
            "cast",
            ("instant" if skill.get("target") == "instant" else "self")
            if skill["role"] == "buff"
            else "target",
        )
        if skill["role"] == "attack" and not a["clicked"]:
            if self.target is None or identity(self.target) != a["target"] or self.missing_since is not None:
                return self.cancel_attack_selection(state, now, "기존 대상 사망 또는 이탈")
        if skill["role"] == "attack" and mode == "ground" and not a["clicked"]:
            if now < a["click_at"]:
                return True
            plan, latest = self.ground_skill_click(skill, state)
            if plan is None:
                if "invalid_since" not in a:
                    a["invalid_since"] = now
                    self.record("cast_ground_retry", now, skill=skill["id"], target=a["target"])
                if now - a["invalid_since"] < 0.45:
                    a["click_at"] = now + 0.06
                    self.next_input = now + 0.06
                    self.stage = "지면 지정 위치 재계산"
                    return True
                return self.cancel_attack_selection(state, now, "지면 후보 없음")
            self.remember_area(skill, plan, latest, now, a.get("before_drops"))
            self.inputs += 1
            a["clicked"] = True
            a["click_time"] = now
            self.action_gate.start(now, skill.get("animation", 1.2))
            self.record("cast_ground", now, skill=skill["id"], point=plan["point"], targets=plan["count"])
            return True
        attack_waiting_for_click = skill["role"] == "attack" and not a["clicked"]
        if attack_waiting_for_click and now - a["time"] >= 1.2:
            return self.cancel_attack_selection(state, now, "대상 지정 대기 시간 초과")
        if not attack_waiting_for_click and self.scheduler.finish(
            self.health,
            now,
            damage=(self.last_damage or self.area_damage)
            and skill["role"] == "attack"
            and a["clicked"]
            and now - (a.get("click_time") or now) >= 0.08,
        ):
            if a.get("aim_target"):
                self.aim.result(
                    a["aim_target"], a["aim_offset"], self.scheduler.failures.get(skill["id"], 0) == 0
                )
            if not a["clicked"] and self.scheduler.failures.get(skill["id"], 0) == 0:
                self.action_gate.start(now, skill.get("animation", 1.2))
            self.record(
                "cast_confirm" if self.scheduler.failures.get(skill["id"], 0) == 0 else "cast_failed",
                now,
                skill=skill["id"],
                elapsed=round(now - a["time"], 3),
            )
            self.next_input = now + 0.08
            return True
        if not a["clicked"] and now >= a["click_at"]:
            if skill["role"] == "attack" and mode == "self":
                if self.read_attack_target(state) is None:
                    return self.cancel_attack_selection(state, now, "기존 대상 사망 또는 이탈")
                if self.visible(state["position"], state):
                    self.e.mouse.click(state["position"], state)
                    self.inputs += 1
                    a["clicked"] = True
                    a["click_time"] = now
                    plan = plan_cast(skill, state, self.mobs, self.target, self.e.terrain)
                    if plan:
                        self.remember_area(skill, plan, state, now, a.get("before_drops"))
                    self.action_gate.start(now, skill.get("animation", 1.2))
                return True
            if skill["role"] == "attack":
                # Bind to the current live actor. The client can approach a moving
                # target after a targeted click; range drift is not a stop reason.
                point, latest = self.fresh_click_target(state)
                if point is None:
                    return self.cancel_attack_selection(state, now, "기존 대상 사망 또는 이탈")
                state = latest
                a["target"] = identity(self.target)
                a["aim_target"] = self.target.copy()
                a["aim_offset"] = self.aim.offset(self.target)
            else:
                point = state["position"]
            if self.visible(point, state) and clear_of_players(point, self.players):
                if skill["role"] == "attack":
                    if not self.click_current_target(state):
                        return self.cancel_attack_selection(state, now, "대상을 안전하게 클릭할 수 없음")
                else:
                    self.e.mouse.click(point, state)
                self.inputs += 1
                a["clicked"] = True
                a["click_time"] = now
                self.action_gate.start(now, skill.get("animation", 1.2))
                self.record("cast_click", now, skill=skill["id"], point=point)
            else:
                a["click_at"] = now + 0.15
        return True

    def adopt_target(self, target, state, now, reason):
        self.cluster_move_since = None
        self.loot_before_target = bool(self.tracker.scopes or self.tracker.tracked)
        self.priority_move_since = None
        self.target = target
        self.target_since = now
        self.last_hp = target["hp"]
        self.damage_at = now
        self.attack_started = None
        self.damage_observed = False
        self.missing_since = None
        self.approach_fail_since = None
        self.move_position = state["position"]
        self.move_at = now
        self.path_goal = None
        self.before_drops = {identity(i) for i in self.ground_items(state, now)}
        self.record(
            "target_select",
            now,
            target=identity(target),
            hp=target["hp"],
            target_position=target["position"],
            reason=reason,
        )

    def prefer_local_target(self, state, now):
        if (
            not self.target
            or self.damage_observed
            or self.scheduler.attempt
            or self.cluster_move_since is not None
        ):
            return
        if math.dist(self.target["position"], state["position"]) <= 192:
            return
        nearby = [
            m
            for m in self.approachable(self.huntable(self.mobs, state), now)
            if living(m)
            and identity(m) != identity(self.target)
            and math.dist(m["position"], state["position"]) <= LOCAL_SWITCH_COST * 0.8
            and (not self.defense_radius or math.dist(m["position"], self.defense_anchor) <= 224)
        ]
        if not nearby:
            return
        planner = HuntPlanner(self.e.terrain)
        target = planner.choose(
            state["position"],
            nearby,
            self.blacklist,
            now,
            self.settings["max_monster_hp"],
            self.settings["prefer_weak"],
        )
        current = max(self.path_cost, math.dist(self.target["position"], state["position"]))
        if target and planner.cost <= LOCAL_SWITCH_COST and planner.cost < current / 2:
            self.adopt_target(target, state, now, "가까운 대상 우선 (전투 시작 전)")
            self.current_path = planner.path
            self.path_cost = planner.cost
            self.planned_route = [dict(actor=target["actor"], id=target["id"], position=target["position"])]

    def position_area_attack(self, decision, state, now):
        # Drill defense stays near the work site. In combat keep the damaged
        # target inside the proposed area instead of dropping it to chase a pack.
        if len(self.mobs) < 2:
            return False
        if self.cluster_move_since is not None and now - self.cluster_move_since >= 2:
            return False
        for skill in sorted(
            (s for s in self.skills if s["enabled"] and s["role"] == "attack"), key=lambda s: s["slot"]
        ):
            reason = decision.blocked.get(skill["id"])
            if reason in ("mp", "cooldown"):
                if reason == "cooldown" and decision.wait_until == self.scheduler.next_use.get(
                    skill["id"], 0
                ):
                    return False
                continue
            if skill.get("cast") not in ("instant", "self", "ground"):
                return False
            if self.scheduler.next_use.get(skill["id"], 0) > now:
                return False
            eligible = [
                m
                for m in self.huntable(self.mobs, state)
                if self.blacklist.get(identity(m), 0) <= now
                and (not self.settings["max_monster_hp"] or m["max_hp"] <= self.settings["max_monster_hp"])
            ]
            leash = None
            if self.defense_radius:
                leash = (self.defense_anchor, self.defense_radius)
                eligible = [
                    m
                    for m in eligible
                    if math.dist(m["position"], self.defense_anchor) <= self.defense_radius
                ]
            drops = self.ground_items(state, now) + self.blockers()
            count = decision.plan["count"] if decision.skill == skill else 0
            plan = cluster_position(
                skill,
                state,
                self.mobs,
                eligible,
                self.target,
                self.e.terrain,
                self.players,
                drops,
                count,
                locked=bool(leash) or self.attack_started is not None or self.damage_observed,
                leash=leash,
            )
            if plan is None:
                if decision.skill == skill:
                    return False
                continue
            move = plan.position != tuple(state["position"])
            if move:
                if self.movement.should_send(plan.position, state["position"], now):
                    if not self.click_loot_ground(plan.position, state, drops):
                        return False
                    self.inputs += 1
                    self.record(
                        "cluster_move", now, slot=skill["slot"], point=plan.position, targets=plan.count
                    )
            since = self.cluster_move_since
            changed = identity(plan.primary) != identity(self.target)
            if changed:
                self.adopt_target(plan.primary, state, now, "범위 스킬 군집 선택")
            if move:
                self.cluster_move_since = now if since is None else since
                self.stage = f"F{skill['slot']} 범위에 {plan.count}마리가 들어오는 위치로 이동"
                self.next_input = now + 0.12
                return True
            # Re-enter target validation and skill selection for the new primary.
            if changed:
                self.cluster_move_since = now if since is None else since
                self.next_scan = 0
                return True
            return False
        return False

    def ready_for_action(self, state, now):
        e = self.e
        self.health = vitals(e.game, state)
        h = self.health
        if now < self.next_input:
            return False
        if now >= self.next_bar:
            page, slots = hotbar(e.game, state)
            if page != self.page or signature(slots) != self.bar_signature:
                e.pause("단축키 구성이 변경되었습니다. 사냥 설정에서 스킬 정보를 다시 읽어 주세요.")
                return False
            self.slots = slots
            self.next_bar = now + 0.6
        if h["hp"] == 0:
            if self.zero_hp_since is None:
                self.zero_hp_since = now
                self.scheduler.attempt = None
                e.notify("HP 0 — 회복되면 사냥을 이어갑니다.")
            if not self.zero_hp_potion_tried and not getattr(e, "drill_hp_managed", False):
                self.zero_hp_potion_tried = self.use_potion("hp", 10, now)
            self.stage = "HP 회복 대기"
            return False
        if self.zero_hp_since is not None:
            if self.trial_deadline:
                self.trial_deadline += now - self.zero_hp_since
            self.zero_hp_since = None
            self.zero_hp_potion_tried = False
            self.damage_at = self.move_at = self.target_since = now
            self.no_target_at = 0
            self.next_scan = 0
            e.notify("HP 회복 확인 — 사냥 재개")
        return True

    def use_needed_potion(self, now):
        for stat, category in [("hp", 10), ("mp", 11)]:
            if stat == "hp" and getattr(self.e, "drill_hp_managed", False):
                continue
            if stat == "mp" and self.scheduler.attempt:
                continue
            threshold = self.settings[stat + "_percent"] / 100
            if self.health[stat] < self.health["max_" + stat] * threshold and self.use_potion(
                stat, category, now
            ):
                return True
        return False

    def tick(self, state, now):
        e = self.e
        self.last_damage = False
        self.area_damage = False
        if not self.ready_for_action(state, now):
            return
        self.watch_auto_attack(state, now)
        h = self.health
        if e.trial and self.trial_deadline and now >= self.trial_deadline:
            e.pause("3분 안에 시범 처치를 완료하지 못해 정지했습니다. 대상 및 스킬 설정을 확인하세요.")
            return
        action_busy = self.action_gate.blocked(now, state.get("actor_phase", 0))
        if now >= self.next_players:
            self.players = e.game.other_characters(state)
            self.next_players = now + 0.25
        self.refresh_target(state, now)
        if self.patrol and state.get("position"):
            self.patrol.mark(state["position"], now)  # fights search the ground too
        if now < self.next_input:
            return
        if self.use_needed_potion(now):
            return
        if self.finish_trial:
            attempt = self.scheduler.attempt
            if attempt and not attempt["clicked"]:
                self.cancel_attack_selection(state, now, "시범 처치 수 도달")
                return
            self.scheduler.attempt = None
            if not action_busy and not self.collect(state, now):
                e.pause("3마리 처치 및 자동 줍기 시범 완료. 오버레이에서 사냥 시작으로 계속합니다.")
            return
        if self.scheduler.attempt and self.handle_cast(state, now):
            return
        if self.missing_since is not None:
            return
        if action_busy:
            self.stage = "현재 공격 동작 완료 대기"
            return
        if state["drill_mode"]:
            if state["phase"]:
                return
            if state["actor_phase"] not in (0, 1):
                return
            if now < self.mode_next:
                return
            if self.mode_retries >= 3:
                e.pause("드릴 모드 해제를 확인하지 못했습니다.")
                return
            self.key(0x44, now, 0.2)
            self.mode_retries += 1
            self.mode_next = now + 0.6
            return
        if self.target is None or (self.attack_started is None and self.loot_before_target):
            if self.collect(state, now):
                self.move_at = now
                return
        if self.target is None:
            only = self.monster_choice(state)
            if only == []:
                e.pause("잡을 몬스터 이름을 하나 이상 입력하세요. (자동사냥 → 잡을 몬스터)")
                return
            candidates = self.approachable(self.huntable(self.mobs, state), now)
            if self.defense_radius:
                candidates = [
                    m
                    for m in candidates
                    if math.dist(m["position"], state["position"]) <= self.defense_radius
                    and math.dist(m["position"], self.defense_anchor) <= 224
                ]
            self.target = self.planner.choose(
                state["position"],
                candidates,
                self.blacklist,
                now,
                self.settings["max_monster_hp"],
                self.settings["prefer_weak"],
                opening_radius=self.opening_radius(now),
            )
            self.planned_route = [
                {"actor": m["actor"], "id": m["id"], "position": m["position"]} for m in self.planner.route
            ]
            if self.target:
                self.current_path = self.planner.path
                self.path_cost = self.planner.cost
                self.target_since = now
                self.adopt_target(self.target, state, now, "경로 기준 새 대상")
                self.e.notify(
                    f"경로 기준 대상 {self.target.get('name') or '몬스터'} 선택 · 이동 {self.path_cost:.0f}px / 다음 {len(self.planned_route)}개 대상 계획"
                )
            else:
                if self.defense_radius:
                    self.defense_done = True
                    self.stage = "주변 정리 완료"
                    return
                if not self.no_target_at:
                    self.no_target_at = now
                if only is None:
                    self.stage = "탐색: 메모리에 유효한 몬스터 없음"
                    if now - self.no_target_at > 60:
                        e.pause("60초 동안 유효한 몬스터를 찾지 못했습니다. 맵과 대상 HP 제한을 확인하세요.")
                        return
                else:
                    # Chosen monsters can be rare or far: patrol longer before giving up.
                    wanted = ", ".join(only)
                    self.stage = f"탐색: {wanted} 찾는 중"
                    if now - self.no_target_at > FILTERED_SEARCH_SECONDS:
                        e.pause(
                            f"{FILTERED_SEARCH_SECONDS // 60}분 동안 {wanted}을(를) 찾지 못했습니다. "
                            "맵과 잡을 몬스터 설정을 확인하세요."
                        )
                        return
                if not self.patrol:
                    return
                # Walk on to the nearest ground not searched lately; keep that goal
                # until it is searched instead of turning back after every fight.
                cell = self.patrol.next(state["position"], now)
                if cell is None:
                    return
                point = (cell[0] * 16 + 8, cell[1] * 16 + 8)
                if math.dist(point, state["position"]) <= 24:
                    self.patrol.reached(now)
                elif not self.approach(point, state, now):
                    self.patrol.failed(now)
                return
        self.no_target_at = 0
        self.prefer_local_target(state, now)
        if self.read_attack_target(state) is None:
            return
        point = self.target["position"]
        distance = math.dist(point, state["position"])
        click = self.aim.point(self.target)
        # Defense encounters start close to a monster. Give them a pre-attack
        # buff window in addition to the normal hunt's out-of-combat window.
        defense_opening = self.defense_radius and self.attack_started is None
        out_of_combat = (
            distance > 240
            and state["actor_phase"] == 0
            and not any(living(m) and math.dist(m["position"], state["position"]) <= 200 for m in self.mobs)
        )
        if defense_opening or out_of_combat:
            active = self.read_active_buffs(state)
            buff = self.scheduler.choose(
                self.skills, h, now, distance, self.settings, buffs=True, active_buffs=active
            )
            if buff:
                self.key(0x6F + buff["slot"], now, 0.08)
                self.scheduler.begin(buff, h, None, now)
                self.last_action = "버프: " + buff["name"]
                self.stage = "버프 사용"
                self.record("buff_key", now, skill=buff["id"])
                return
        decision = self.choose_attack(state, now)
        if self.position_area_attack(decision, state, now):
            return
        attack, attack_plan = decision.skill, decision.plan
        next_ready, mana_blocked, blocked_skills = (
            decision.wait_until,
            decision.mana_blocked,
            decision.blocked,
        )
        if decision.approach and attack and self.attack_started is None:
            if self.priority_move_since is None:
                self.priority_move_since = now
            if now - self.priority_move_since < 2 and self.approach(point, state, now):
                self.stage = f"F{decision.approach['slot']} 사거리로 접근"
                return
        if attack is None and mana_blocked and next_ready is None and self.use_potion("mp", 11, now):
            self.stage = "공격 스킬용 MP 회복"
            return
        if attack is None and next_ready is not None:
            self.stage = "공격 스킬 재사용 대기"
            self.next_input = min(next_ready, now + 0.12)
            return
        if attack is None and (
            decision.approach
            or not self.visible(click, state)
            or not sight_clear(
                e.terrain,
                (state["position"][0] // 16, state["position"][1] // 16),
                (point[0] // 16, point[1] // 16),
            )
            or distance
            > max([s["range"] for s in self.skills if s["enabled"] and s["role"] == "attack"] or [64])
        ):
            if math.dist(state["position"], self.move_position or state["position"]) > 8:
                self.move_position = state["position"]
                self.move_at = now
            if now - self.move_at > 3 or (now - self.target_since > 25 and self.attack_started is None):
                if self.damage_observed:
                    log.info("공격 중이던 대상의 추격 경로가 막혀 다른 대상으로 넘어갑니다.")
                self.avoid_area(now)
                self.abandon(now, "추격 경로 정체", APPROACH_SKIP_SECONDS)
                return
            if self.approach(point, state, now):
                self.approach_fail_since = None
            else:
                self.approach_failed(now, "안전한 접근 경로 없음")
            return
        if self.attack_started is not None and now - self.damage_at > 12:
            if self.damage_observed:
                log.warning("공격 중이던 대상에 12초 동안 추가 피해가 없어 다른 대상으로 넘어갑니다.")
                self.abandon(now, "12초 동안 추가 피해 없음", APPROACH_SKIP_SECONDS)
                return
            self.no_damage_targets += 1
            self.abandon(now, "12초 동안 피해 없음")
            if self.no_damage_targets >= 3:
                e.pause("세 대상에서 피해를 확인하지 못했습니다. 공격 스킬과 대상 조건을 확인하세요.")
            return
        if attack:
            baseline = {identity(i) for i in self.ground_items(state, now)}
            planned_position = self.target["position"]
            fresh = self.read_attack_target(state)
            if fresh is None:
                return
            if fresh["position"] != planned_position:
                current = [fresh if identity(m) == identity(fresh) else m for m in self.mobs]
                attack_plan = plan_cast(
                    attack, state, current, fresh, e.terrain, require_target=True, empty_ground=True
                )
                if attack_plan is None:
                    self.next_scan = 0
                    return
            self.key(0x6F + attack["slot"], now, 0.06)
            self.scheduler.begin(attack, h, identity(self.target), now)
            self.cluster_move_since = None
            self.scheduler.attempt["before_drops"] = baseline
            mode = attack.get("cast", "target")
            if mode == "instant":
                self.scheduler.attempt["click_time"] = now
                self.action_gate.start(now, attack.get("animation", 1.2))
                self.remember_area(attack, attack_plan, state, now, baseline)
            self.scheduler.attempt["click_at"] = now + 0.16
            self.record(
                "cast_key",
                now,
                skill=attack["id"],
                slot=attack["slot"],
                distance=round(distance),
                higher_slots=blocked_skills,
            )
            if self.attack_started is None:
                self.damage_at = now
            self.attack_started = now
            self.last_action = "공격: " + attack["name"]
            return
        if self.settings["basic_attack"]:
            if distance > 64:
                if self.approach(point, state, now):
                    self.approach_fail_since = None
                else:
                    self.approach_failed(now, "기본 공격 접근 실패")
                return
            click, latest = self.fresh_click_target(state)
            if click is None or not self.visible(click, latest) or not clear_of_players(click, self.players):
                return
            if not self.click_current_target(latest, basic_at=now):
                return
            self.inputs += 1
            self.next_input = now + 0.18
            self.basic_aim = (self.target.copy(), self.aim.offset(self.target), now)
            self.action_gate.start(now, 0.65)
            self.record("basic_attack", now, point=click, skill_blocked=blocked_skills)
            if self.attack_started is None:
                self.damage_at = now
            self.attack_started = now
            self.stage = "전투"
            self.last_action = "기본 공격"
            self.animation_until = now + 0.65
        elif blocked_skills:
            self.stage = "공격 스킬 사용 조건 재확인"
            self.next_input = now + 0.08
        else:
            e.pause("사용할 공격 스킬이나 기본 공격이 지정되지 않았습니다.")
