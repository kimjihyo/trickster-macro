"""Worker loop for auto-drill and auto-hunt.

Reads the client with ReadProcessMemory and acts only through ordinary mouse
and keyboard input. Started and stopped from the Electron client through the
daemon (``daemon.py``); ESC in the game stops the current run. Requires the
analyzed Trickster client and administrator rights.
"""

import math
import os
import queue
import struct
import threading
import time
import traceback
from collections import deque

from trickster_helper.drill.defense import DrillDefense, DrillHealth
from trickster_helper.drill.swap import WAIT_TEXT as SWAP_WAIT_TEXT
from trickster_helper.drill.swap import DrillSwap
from trickster_helper.drill.workflow import (
    CompletionRate,
    DrillModeGuard,
    PressureController,
    instant_completed,
    instant_mode,
    request_completed,
    stale_gauge,
    workflow_phase,
)
from trickster_helper.game.actors import monsters
from trickster_helper.game.client import PET_KIND, Game
from trickster_helper.hunt.hunter import Hunter
from trickster_helper.inventory_job import InventoryJob
from trickster_helper.logs import append_jsonl, log, write_status
from trickster_helper.loot import (
    DropTracker,
    LootApproach,
    LootCollector,
    ground_outside_self,
    pickup_ground_safe,
)
from trickster_helper.navigation.geometry import (
    clear_of_actors,
    clear_of_monsters,
    clear_of_players,
    portal_click_blocked,
    safe_point,
)
from trickster_helper.navigation.portal_escape import exit_waypoint, route_entry
from trickster_helper.paths import STATUS_FILE
from trickster_helper.travel_job import TravelJob
from trickster_helper.win32.api import u
from trickster_helper.win32.focus import bring_to_front
from trickster_helper.win32.input import Mouse
from trickster_helper.win32.process import find_game

MAP_INFO_INTERVAL = 2.0  # s between re-reads of the minimap content (NPCs come and go)
NAMES_RETRY = 30.0  # s before trying the character name list again after a failure


class Engine:
    def __init__(self, events):
        self.events = events
        self.commands = queue.Queue()
        self.closed = False
        self.running = False
        self.terrain = None
        self.world = None
        self.map_index = None
        self.targets = []
        self.index = 0
        self.attempts = 0
        self.skipped = 0
        self.deferred_targets = set()
        self.route_spacing = 32
        self.next_portal_check = 0
        self.retry_at = 0
        self.wait_reason = ""
        self.next_route_read = 0
        self.reset_drill_mode = False
        self.portal_escape = None
        self.completion_rate = CompletionRate()
        self.pending = None
        self.was_active = False
        self.ready_at = 0
        self.trial = None
        self.controller = PressureController()
        self.text = "연결 중"
        self.last_log = 0
        self.loot = None
        self.loot_check_at = 0
        self.pickups = 0
        self.pickup_keys = 0
        self.loot_accounted = 0
        self.finish_trial = False
        self.crazy_events = 0
        self.instant_attempts = 0
        self.previous_crazy = False
        self.cycle_instant = False
        self.mode_guard = DrillModeGuard()
        self.mode_restores = 0
        self.mode = "hunt"
        self.hunter = Hunter(self)
        self.drill_defense = self.hunter.settings.get("drill_defense", True)
        self.map_names = {}  # map number -> name, from the client's map table
        self.input_guard = None
        self.drop_tracker = DropTracker()
        self.loot_skipped = 0
        self.players = []
        self.players_at = 0
        self.blockers = []
        self.map_retry_at = 0
        self.map_info = None  # minimap content of the current map (game/map_info.py)
        self.map_info_key = None
        self.map_info_at = 0
        self.character_names = None  # template -> name, scanned once per game process
        self.names_retry_at = 0
        self.names_thread = None
        self.names_generation = 0
        self.world_graph = None  # portal graph for travel (None: the bundled one)
        self.travel_portals = None  # while traveling: the portals the click guard avoids
        self.session = time.time_ns()
        self.empty_requests = 0
        self.late_check_at = 0
        self.loot_navigation = None
        self.items_cache = []
        self.items_cache_at = 0
        self.last_state = {}
        self.last_stop = None
        self.stop_history = deque(maxlen=12)
        self.pickup_target = None
        self.drill_seen = None
        self.orphan_request_since = None
        self.defense = DrillDefense(self)
        self.drill_health = DrillHealth()
        self.drill_swap = DrillSwap(self)
        self.job = None  # InventoryJob from the app or MCP; pauses the activity
        self.jobs = {}  # job id -> status dict (the last few)

    @property
    def drill_swaps(self):
        return self.drill_swap.swaps

    def scan_items(self, state, now):
        if now >= self.items_cache_at:
            self.items_cache = self.game.ground_items(state, radius=None)
            self.items_cache_at = now + 0.04
        return self.items_cache

    def begin_drill_pickup(self, now, *, late=False):
        self.loot = LootCollector(now, quick=late)
        if not late:
            self.loot.minimum = now + 0.25
        self.loot_check_at = 0
        self.loot_accounted = 0
        self.loot_navigation = None

    def collect_drill_drops(self, state, now):
        if now < self.loot_check_at:
            return True
        self.loot_check_at = now + 0.04
        visible = self.scan_items(state, now)
        # Unchosen drops (drill item filter) stay click obstacles via `visible`.
        items = [
            item
            for item in self.drop_tracker.eligible(self.hunter.wanted_items(visible), now)
            if math.dist(item["position"], state["position"]) <= (160 if self.pending is None else 32)
        ]
        near = self.loot.nearby(items, state["position"])
        moving_to_drop = self.loot_navigation is not None and state["actor_phase"] in (1, 2)
        if near and moving_to_drop and now < self.loot_navigation[1].started + 4:
            return True
        if items and state["actor_phase"] not in (0, 1, 2):
            if now >= self.loot.deadline:
                self.drop_tracker.skip(items, now)
                self.loot_skipped += len(items)
            return True

        action = self.loot.step(now, near, visible=visible)
        confirmed = len(self.loot.picked)
        self.pickups += confirmed - self.loot_accounted
        self.loot_accounted = confirmed
        if action == "key":
            self.mouse.tap_key(0x5A)
            self.pickup_keys += 1
            return True
        if action == "wait" and (near or self.loot.missing):
            return True
        if action == "skip":
            failed = self.loot.exhausted(near)
            self.trace("loot_skip", items=[i["position"] for i in failed])
            self.drop_tracker.skip(failed, now)
            self.loot_skipped += len(failed)
            items = [item for item in items if item not in failed]
            if self.loot.nearby(items, state["position"]):
                self.loot.focus = None
                return True

        if not near or action == "skip":
            if items and self.pending is None:
                self.approach_drill_drop(state, now, items, visible)
                return True
            if action == "wait":
                return True

        self.loot = None
        self.loot_navigation = None
        self.pickup_target = None
        self.ready_at = now
        if self.finish_trial:
            self.pause("3회 시범 및 자동 줍기 완료. 계속하려면 [자동 드릴 시작]을 누르세요.")
        return not self.running

    def approach_drill_drop(self, state, now, items, visible):
        target, self.loot_navigation = LootApproach.select(
            items, state["position"], self.loot_navigation, now
        )
        _, navigation = self.loot_navigation
        self.pickup_target = target
        if now - navigation.started >= 4:
            action, point = "blocked", None
        else:
            action, point = navigation.step(
                now, state, target, self.terrain, self.players, close=True, drops=visible + self.blockers
            )
        self.trace(
            "loot_walk",
            action=action,
            point=point,
            item=target["position"],
            distance=round(math.dist(target["position"], state["position"]), 1),
            reason=navigation.failure_reason if action == "blocked" else None,
        )
        if action == "blocked":
            self.drop_tracker.skip([target], now)
            self.loot_skipped += 1
            self.loot_navigation = None
            self.pickup_target = None
            return
        # Give a newly reached drop its full Z retry window.
        self.loot.deadline = max(self.loot.deadline, now + 1.4)
        if action == "mode":
            self.mouse.tap_key(0x44)
        elif action == "move" and not self.hunter.click_loot_ground(point, state, visible):
            if self.hunter.refused(point):
                navigation.refuse(point, now)
            else:
                navigation.cancel_move(point, now)

    def notify(self, text):
        if text != self.text:
            log.info(text)
        self.text = text
        self.events.put(("message", text))

    @property
    def continuous_drill(self):
        return self.mode == "drill" and self.running and self.trial is None

    def wait_or_pause(self, text, delay=0.6):
        if not self.continuous_drill:
            self.pause(text)
            return
        self.mouse.button(False)
        self.controller.held = False
        self.pending = None
        self.was_active = False
        self.cycle_instant = False
        self.mode_guard.reset()
        self.retry_at = time.monotonic() + delay
        if self.wait_reason != text:
            self.notify(text)
        self.wait_reason = text

    def pause(self, text):
        if self.running:
            log.warning("정지: %s (모드 %s, 위치 %s)", text, self.mode, self.last_state.get("position"))
        self.retry_at = 0
        self.wait_reason = ""
        self.reset_drill_mode = False
        if self.running:
            self.completion_rate.sample(time.monotonic(), self.attempts)
            self.completion_rate.started = None
            self.last_stop = {
                "message": text,
                "time": time.time(),
                "attempts": self.attempts,
                "position": self.last_state.get("position"),
                "phase": self.last_state.get("phase"),
                "actor_phase": self.last_state.get("actor_phase"),
                "pickup_target": self.pickup_target,
            }
            self.stop_history.append(self.last_stop.copy())
        self.running = False
        self.pending = None
        self.loot = None
        self.drill_swap.reset()
        self.mode_guard.reset()
        self.mouse.button(False)
        self.controller.held = False
        self.notify(text)

    def prepare(self, spacing, state=None):
        if state is None:
            state = self.game.state()
        terrain = self.game.terrain(state).avoiding_portals(
            self.game.portal_regions(state), state["position"]
        )
        targets = terrain.route(spacing, state["position"])
        self.terrain = terrain
        self.targets = targets
        self.route_spacing = spacing
        self.deferred_targets.clear()
        self.world = state["world"]
        self.map_index = state["map_index"]
        self.index = 0
        self.mouse.drill_map = (self.map_index, terrain) if self.mode == "drill" else None
        self.next_portal_check = time.monotonic() + 1
        self.attempts = 0
        self.skipped = 0
        self.pending = None
        self.defense = DrillDefense(self)
        self.pickups = 0
        self.pickup_keys = 0
        self.loot = None
        self.drop_tracker = DropTracker()
        self.loot_skipped = 0
        self.loot_navigation = None
        self.items_cache_at = 0
        self.crazy_events = 0
        self.instant_attempts = 0
        self.previous_crazy = False
        self.events.put(("terrain", (self.terrain, self.targets, state["position"])))
        self.notify(
            f"준비 완료: {len(self.targets):,}개 지점 / 이동 가능 영역 {len(self.terrain.reachable):,}칸. [자동 드릴 시작] 또는 [자동 사냥 시작]을 누르세요."
        )
        if self.mode == "hunt":
            self.hunter.prepare(state)

    def refresh_blockers(self, state):
        """NPCs, pets and other players: exact boxes for the click guard, feet
        positions (without pets, which hug the player) for route planning."""
        self.blockers = self.game.other_actors(state)
        self.players = [a["position"] for a in self.blockers if a["kind"] != PET_KIND]

    def click_blocked(self, world, state):
        """Mouse.click_guard: never talk to an NPC/pet/player or step into a portal."""
        if not clear_of_actors(world, self.blockers):
            return "NPC·펫·캐릭터 위"
        if self.travel_portals is not None:
            portals = self.travel_portals  # traveling: every portal except the next one
        else:
            portals = self.terrain.portals if self.terrain is not None else ()
        if portals and portal_click_blocked(state["position"], world, portals):
            return "포탈 영역"
        return None

    def attach_mouse(self, hwnd):
        self.mouse = Mouse(hwnd)
        self.mouse.click_guard = self.click_blocked
        if self.terrain is not None and self.mode == "drill":
            self.mouse.drill_map = (self.map_index, self.terrain)

    def trace(self, event, **details):
        """One line per drill decision in drill-events.jsonl (bug reports)."""
        state = self.last_state or {}
        append_jsonl(
            "drill-events.jsonl",
            dict(
                event=event,
                time=round(time.monotonic(), 3),
                session=self.session,
                map=state.get("map_index"),
                position=state.get("position"),
                drill_mode=state.get("drill_mode"),
                phase=state.get("phase"),
                actor_phase=state.get("actor_phase"),
                **details,
            ),
        )

    def defer_drill_target(self, now, reason="unspecified"):
        if self.index < len(self.targets):
            self.trace(
                "defer",
                reason=reason,
                target=self.targets[self.index],
                pending=self.pending["point"] if self.pending else None,
            )
        self.deferred_targets.add(self.targets[self.index])
        self.skipped = len(self.deferred_targets)
        self.index += 1
        self.pending = None
        self.ready_at = now

    def refresh_drill_portals(self, state, now, *, rebuild=False):
        if not rebuild and now < self.next_portal_check:
            return
        self.next_portal_check = now + 1
        regions = self.game.portal_regions(state)
        if not rebuild and regions == self.terrain.portals:
            return
        terrain = self.game.terrain(state).avoiding_portals(regions, state["position"])
        route = terrain.route(self.route_spacing, state["position"])
        allowed = set(route)
        known = set(self.targets)
        visited = [p for p in self.targets[: self.index] if p in allowed]
        remaining = [p for p in self.targets[self.index :] if p in allowed]
        self.targets[:] = visited + remaining + [p for p in route if p not in known]
        self.index = len(visited)
        self.deferred_targets.intersection_update(visited)
        self.skipped = len(self.deferred_targets)
        self.terrain = terrain
        self.mouse.drill_map = (self.map_index, terrain)
        if self.defense.hunter:
            self.defense.hunter.planner.terrain = terrain
            self.defense.hunter.path_goal = None
        if self.pending and not terrain.drill_segment_clear(state["position"], self.pending["point"]):
            self.pending = None
        self.events.put(("terrain", (terrain, self.targets, state["position"])))

    def resume_drill_route(self, state):
        start = tuple(v // 16 for v in state["position"])
        if state["world"] != self.world or state["map_index"] != self.map_index:
            self.prepare(self.route_spacing)
            return
        if self.game.portal_regions(state) != self.terrain.portals or (
            start not in self.terrain.reachable and not self.terrain.in_portal_margin(state["position"])
        ):
            self.refresh_drill_portals(state, time.monotonic(), rebuild=True)
        if self.index < len(self.targets):
            return
        self.repeat_route(start)

    def mark_drilled(self, position):
        """Remaining survey points on the spot just drilled count as visited."""
        for i in range(self.index, len(self.targets)):
            gx, gy = self.targets[i]
            if math.hypot(position[0] - (gx * 16 + 8), position[1] - (gy * 16 + 8)) <= 20:
                self.targets[self.index], self.targets[i] = self.targets[i], self.targets[self.index]
                self.index += 1

    def nearest_target(self, start, steps_limit):
        """Index of the remaining survey point nearest on foot (sweep order breaks ties)."""
        steps = self.terrain.distances(start, limit=steps_limit)
        best = None
        for i in range(self.index, len(self.targets)):
            tile = self.targets[i]
            n = steps.get(tile)
            if n is None or (best is not None and n >= best[0]):
                continue
            if clear_of_players((tile[0] * 16 + 8, tile[1] * 16 + 8), self.players):
                best = (n, i)
        return best[1] if best else None

    def repeat_route(self, start):
        # Preserve confirmed sites across retries. A fresh pass after genuine
        # completion starts at the nearest site in the existing sweep order.
        completed = []
        retry = []
        for point in self.targets:
            if self.deferred_targets and point not in self.deferred_targets:
                completed.append(point)
            else:
                retry.append(point)
        first = min(range(len(retry)), key=lambda i: math.dist(start, retry[i]))
        self.targets[:] = completed + retry[first:] + retry[:first]
        self.index = len(completed)
        self.deferred_targets.clear()
        self.skipped = 0

    def toggle(self, trial=None):
        if self.running:
            self.pause("일시정지했습니다.")
            return
        continuous = self.mode == "drill" and trial is None
        if not self.terrain and not continuous:
            self.notify("먼저 [지도 읽기 / 경로 준비]를 누르세요.")
            return
        if not self.mouse.foreground() and not continuous:
            self.notify("게임 창을 앞으로 가져오지 못했습니다. 게임 창을 클릭한 뒤 다시 시작하세요.")
            return
        if self.mode == "hunt":
            try:
                self.hunter.inspect_skills(self.game.state())
            except (OSError, ValueError, RuntimeError, struct.error) as exc:
                self.notify(f"현재 퀵슬롯을 읽지 못했습니다. {exc}")
                return
        elif not continuous:
            try:
                self.resume_drill_route(self.game.state())
            except (OSError, ValueError, RuntimeError, struct.error) as exc:
                self.notify(f"현재 위치에서 드릴 경로를 준비할 수 없습니다. {exc}")
                return
        self.trial = trial
        self.trial_start = self.attempts
        self.running = True
        self.pending = None
        self.portal_escape = None
        self.last_stop = None
        self.was_active = False
        self.controller.held = False
        self.ready_at = time.monotonic() + 0.3
        self.loot = None
        self.loot_check_at = 0
        self.loot_accounted = 0
        self.finish_trial = False
        self.cycle_instant = False
        self.mode_guard.reset()
        if self.mode == "hunt":
            self.hunter.reset()
            self.trial_start = self.hunter.kills
            self.loot = None
        else:
            self.defense = DrillDefense(self)
            self.drill_health = DrillHealth()
            self.drill_swap = DrillSwap(self)
        self.completion_rate.start(time.monotonic(), self.trial_start)
        self.notify("3회 시범 실행 중" if trial else "전체 지도 순회 중")

    def return_to_route(self, state, now, *, portal):
        pos = tuple(state["position"])
        if self.portal_escape is None:
            self.mouse.button(False)
            self.controller.held = False
            self.pending = None
            self.was_active = False
            self.cycle_instant = False
            self.portal_escape = dict(next_input=0, waypoint=None, position=pos, progress=now, blocked={})
            self.notify("포탈 주변에서 벗어나는 중" if portal else "이동 가능한 순회 영역으로 복귀 중")
        escape = self.portal_escape
        if state.get("gauge_visible") and 2 <= state["phase"] <= 6:
            self.mouse.button(self.controller.update(state["phase"], state["pressure"], state["band"]))
            return
        if self.controller.held:
            self.mouse.button(False)
            self.controller.held = False
        if now < escape["next_input"] or state["actor_phase"] not in (0, 1, 2):
            return
        if state["drill_mode"]:
            if state["actor_phase"] in (0, 1):
                self.mouse.tap_key(0x44)
                escape["next_input"] = now + 0.65
            return
        if math.dist(pos, escape["position"]) >= 4:
            escape.update(position=pos, progress=now)
        previous = escape["waypoint"]
        if previous and math.dist(pos, previous) > 10:
            if now - escape["progress"] < 1:
                return
            escape["blocked"][previous] = now + 4
        escape["next_input"] = now + 0.3
        escape["blocked"] = {p: t for p, t in escape["blocked"].items() if t > now}
        players = self.game.other_characters(state)
        mobs = monsters(self.game, state)
        drops = self.scan_items(state, now)
        cx, cy = state["camera"]

        def clickable(point):
            return (
                point not in escape["blocked"]
                and safe_point(point[0] - cx, point[1] - cy, *state["render"])
                and ground_outside_self(point, state)
                and clear_of_players(point, players)
                and clear_of_monsters(point, mobs)
                and pickup_ground_safe(point, drops)
            )

        terrain = self.terrain
        if portal:
            point = exit_waypoint(terrain.raw, terrain.portals, pos, terrain.walkable, clickable)
        else:
            point = route_entry(terrain, pos, clickable)
        escape["waypoint"] = None
        if point and self.mouse.click(
            point, state, **({"portal_exit": True} if portal else {"route_return": True})
        ):
            escape.update(waypoint=point, position=pos, progress=now)

    def orphan_request(self, state, phase, now):
        """A drill request (phase 1) that no longer belongs to this run.

        Defense, pauses and retries drop ``pending`` while the client may still
        report the abandoned request. Waiting on it never ends: with drill mode
        off nothing can finish it, so re-enable the mode now; with drill mode on
        an idle character is not walking to or drilling the spot any more.
        """
        if (
            phase != 1
            or self.pending is not None
            or self.was_active
            or state.get("gauge_visible")
            or state["actor_phase"] not in (0, 1, 2)
        ):
            self.orphan_request_since = None
            return phase
        if not state["drill_mode"]:
            return 0
        if state["actor_phase"] != 0:
            self.orphan_request_since = None
            return phase
        if self.orphan_request_since is None:
            self.orphan_request_since = now
        return 0 if now - self.orphan_request_since >= 1.0 else phase

    def tick(self, state):
        previous = self.last_state
        self.last_state = state
        now = time.monotonic()
        if self.continuous_drill:
            if not self.mouse.foreground():
                self.wait_or_pause("게임 창 활성화 대기")
                return
            if now < self.retry_at:
                if self.wait_reason.startswith((SWAP_WAIT_TEXT, "드릴 장착 대기 중")) and (
                    state["world"],
                    state["map_index"],
                ) == (self.world, self.map_index):
                    self.drill_health.check(self, state, now)
                return
            if (
                self.wait_reason == "직접 입력 대기"
                and now - getattr(self.input_guard, "last_physical_input", 0) < 3
            ):
                return
        if state["world"] != self.world or state["map_index"] != self.map_index:
            if self.continuous_drill:
                self.mouse.button(False)
                self.controller.held = False
                count = self.attempts
                self.prepare(self.route_spacing, state)
                self.attempts = count
                self.was_active = False
                self.finish_trial = False
                self.portal_escape = None
                self.mode_guard.reset()
                self.reset_drill_mode = False
                self.notify("맵 변경 확인 · 현재 맵에서 순회 재개")
                return
            self.pause("맵이 바뀌어 정지했습니다. 새 지도에서 경로를 다시 준비하세요.")
            self.last_stop.update(
                from_map=self.map_index, to_map=state["map_index"], from_position=previous.get("position")
            )
            self.stop_history[-1].update(self.last_stop)
            return
        if not self.mouse.foreground():
            self.wait_or_pause("게임 창 활성화 대기")
            return
        if now >= self.players_at:
            # Both modes: the click guard needs current NPC/pet/player boxes.
            self.refresh_blockers(state)
            self.players_at = now + 0.15
        if self.mode == "hunt":
            self.hunter.tick(state, now)
            return
        if self.drill_health.check(self, state, now):
            return
        if self.drill_swap.active:
            self.drill_swap.tick(state, now)
            return
        try:
            self.refresh_drill_portals(state, now)
        except (OSError, ValueError, RuntimeError, struct.error) as exc:
            self.wait_or_pause(f"포탈 경로 다시 확인 중 · {exc}")
            return
        if self.terrain.portals and self.terrain.in_portal_margin(state["position"]):
            self.return_to_route(state, now, portal=True)
            return
        tile = tuple(v // 16 for v in state["position"])
        if hasattr(self.terrain, "reachable") and tile not in self.terrain.reachable:
            if not self.terrain.walkable(tile) and self.portal_escape is None:
                self.next_route_read = now + 2
            if now >= self.next_route_read:
                self.next_route_read = now + 2
                self.refresh_drill_portals(state, now, rebuild=True)
            if self.terrain.in_portal_margin(state["position"]):
                self.return_to_route(state, now, portal=True)
                return
            if tile not in self.terrain.reachable:
                self.return_to_route(state, now, portal=False)
                return
        if self.portal_escape is not None:
            self.mouse.button(False)
            self.controller.held = False
            if tuple(v // 16 for v in state["position"]) not in self.terrain.reachable:
                self.refresh_drill_portals(state, now, rebuild=True)
            self.portal_escape = None
            self.mode_guard.reset()
            self.ready_at = now
            if (
                self.defense.hunter
                and self.defense.anchor
                and self.terrain.in_portal_margin(self.defense.anchor)
            ):
                self.defense.anchor = tuple(state["position"])
                self.defense.hunter.defense_anchor = self.defense.anchor
            self.notify("순회 영역 복귀 확인 · 드릴 재개")
        if self.reset_drill_mode:
            if not state["drill_mode"] or state["phase"] == 0:
                self.reset_drill_mode = False
            elif not state.get("gauge_visible") and state["actor_phase"] in (0, 1):
                self.mouse.tap_key(0x44)
                self.trace("mode_tap", reason="reset_stuck_request")
                self.retry_at = now + 0.7
                return
        if self.defense.stage != "idle" or state["phase"] != 0:
            defense_state = dict(state)
            if (state["phase"] in (7, 8) and not state.get("gauge_visible", False)) or stale_gauge(state):
                defense_state["phase"] = 0
            if self.defense.tick(defense_state, now, allow_start=self.drill_defense):
                return
        if not self.mouse.foreground():
            self.wait_or_pause("게임 창 활성화 대기")
            return
        phase = self.orphan_request(state, workflow_phase(state, self.pending, self.was_active), now)
        state["workflow_phase"] = phase
        crazy = bool(state.get("crazy_active"))
        if crazy and not self.previous_crazy:
            self.crazy_events += 1
        self.previous_crazy = crazy
        if self.pending and self.pending.get("wait_phase") != phase:
            self.pending["wait_phase"] = phase
            self.pending["phase_since"] = now
        if self.pending and phase == 1:
            self.pending["seen_request"] = True
        if self.pending and self.pending.get("crazy") and phase == 0 and now - self.pending["time"] >= 0.15:
            px, py = state["position"]
            tx, ty = self.pending["point"]
            if math.hypot(px - tx, py - ty) <= 24 and now >= self.pending.get("drop_check_at", 0):
                before = self.pending.get("items_before", set())
                self.pending["drop_seen"] = any(
                    (item["actor"], item["id"]) not in before
                    for item in self.game.ground_items(state, radius=48)
                )
                self.pending["drop_check_at"] = now + 0.12
        if instant_completed(self.pending, state, now):
            self.was_active = True
            self.cycle_instant = True
        if request_completed(self.pending, state, now):
            self.was_active = True
        if (
            phase == 0
            and state["phase"] in (7, 8)
            and state.get("life") == 0
            and self.pending
            and (self.pending.get("life") or 0) > 0
            and math.dist(self.pending["point"], state["position"]) <= 28
        ):
            self.was_active = True
        if 2 <= phase <= 6:
            if self.pending is None:
                # Starting/resuming during a gauge still needs a pre-drop scope.
                self.pending = {
                    "point": state["position"],
                    "time": now,
                    "life": state.get("life"),
                    "seen_request": True,
                    "items_before": {(i["actor"], i["id"]) for i in self.scan_items(state, now)},
                    "crazy": crazy,
                    "instant_pulsed": False,
                    "distance": 0,
                    "moved": now,
                    "retry": 0,
                }
            self.was_active = True
            self.active_at = now
            if self.pending is not None:
                self.pending["gauge"] = True
            if instant_mode(state):
                self.cycle_instant = True
                self.mouse.button(False)
                self.controller.held = False
                if self.pending and not self.pending.get("instant_pulsed"):
                    self.mouse.click(self.pending["point"], state)
                    self.pending["instant_pulsed"] = True
                return
            # The bonus may expire on the last click. The ordinary gauge takes
            # priority immediately when it returns.
            self.cycle_instant = False
            self.mouse.button(self.controller.update(phase, state["pressure"], state["band"]))
            return
        self.mouse.button(False)
        self.controller.held = False
        if phase in (1, 7, 8):
            if self.pending and self.pending.get("crazy") and phase in (7, 8):
                self.was_active = True
                self.cycle_instant = True
            if self.pending and now - self.pending.get("phase_since", now) > 8:
                self.reset_drill_mode = True
                self.wait_or_pause("드릴 응답 지연 · 모드 복구 대기")
            return
        if self.was_active:
            self.was_active = False
            self.attempts += 1
            self.ready_at = now
            if self.cycle_instant:
                self.instant_attempts += 1
            self.events.put(("attempt", self.attempts))
            if self.pending:
                outcome = (
                    "crazy" if self.cycle_instant else "gauge" if self.pending.get("gauge") else "no_gauge"
                )
                if outcome == "no_gauge":
                    # The character walked to the spot but the client never drilled.
                    self.empty_requests += 1
                    log.info(
                        "드릴 요청이 게이지 없이 끝남 (지점 %s, 누적 %d)",
                        self.pending["point"],
                        self.empty_requests,
                    )
                self.trace(
                    "drill_done",
                    outcome=outcome,
                    point=self.pending["point"],
                    elapsed=round(now - self.pending["time"], 2),
                    life=(self.pending.get("life"), state.get("life")),
                    retry=self.pending.get("retry"),
                )
                self.mark_drilled(state["position"])
                self.drop_tracker.add(state["position"], self.pending.get("items_before", set()), now)
            self.pending = None
            self.begin_drill_pickup(now)
            self.cycle_instant = False
            self.finish_trial = bool(self.trial and self.attempts - self.trial_start >= self.trial)
        if self.defense.tick(state, now, allow_start=self.drill_defense):
            return
        if self.loot and self.collect_drill_drops(state, now):
            return
        if now >= self.late_check_at:
            self.late_check_at = now + 0.10
            if (self.drop_tracker.scopes or self.drop_tracker.tracked) and any(
                math.dist(i["position"], state["position"]) <= (160 if self.pending is None else 32)
                for i in self.drop_tracker.eligible(
                    self.hunter.wanted_items(self.scan_items(state, now)), now
                )
            ):
                self.begin_drill_pickup(now, late=True)
                return
        if now < self.ready_at:
            return
        if state["life"] is not None and state["life"] <= 0:
            if not self.drill_swap.start(state, now):
                self.wait_or_pause(self.drill_swap.message)
            return
        if not state["drill_equipped"]:
            self.wait_or_pause("드릴 장착 대기 중")
            return
        if self.wait_reason:
            self.wait_reason = ""
            self.notify("조건 회복 · 드릴 순회 재개")
        equipped = state.get("equipped_drill")
        if equipped and equipped != self.drill_seen:
            self.drill_seen = equipped
            self.pending = None
            self.mode_guard.reset()
            if state.get("drill_swap_pending") and state["drill_mode"]:
                self.mouse.tap_key(0x44)
                self.ready_at = now + 0.12
                self.notify("교체한 드릴을 다시 확인하는 중")
                return
        action = self.mode_guard.update(state["drill_mode"], phase, state["actor_phase"], now)
        if action == "tap":
            self.mouse.button(False)
            self.controller.held = False
            self.mouse.tap_key(0x44)
            self.trace("mode_tap", reason="restore", retries=self.mode_guard.retries)
            self.pending = None
            self.ready_at = now + 0.08
            self.notify(f"드릴 모드 자동 복구 중 ({self.mode_guard.retries}/3)")
            return
        if action == "wait":
            return
        if action == "failed":
            self.wait_or_pause("드릴 모드 전환 재시도 대기")
            return
        if action == "restored":
            self.mode_restores += 1
            self.notify(
                "드릴 모드 복구 확인 — " + ("3회 시범 실행 중" if self.trial else "전체 지도 순회 중")
            )
        if self.pending:
            px, py = state["position"]
            tx, ty = self.pending["point"]
            distance = math.hypot(px - tx, py - ty)
            if not clear_of_players((tx, ty), self.players):
                self.defer_drill_target(now, "player_on_spot")
                return
            if distance < self.pending["distance"] - 4:
                self.pending["distance"] = distance
                self.pending["moved"] = now
            if distance <= 20 and now - self.pending["time"] > 0.7:
                if self.pending["retry"] == 0:
                    if self.mouse.click(self.pending["point"], state) is False:
                        self.defer_drill_target(now, "retry_click_refused")
                        return
                    self.trace("retry_click", point=self.pending["point"], drill_mode_ok=state["drill_mode"])
                    self.pending["retry"] = 1
                    self.pending["time"] = now
                else:
                    self.defer_drill_target(now, "arrived_without_drilling")
                    return
            elif now - self.pending["moved"] > 1.5:
                self.defer_drill_target(now, "walk_stalled")
            return
        if self.index >= len(self.targets):
            if self.continuous_drill:
                self.repeat_route(tile)
                self.ready_at = now + 0.3
                return
            if self.deferred_targets:
                self.pause(
                    f"순회 미완료 · 남은 지점 {len(self.deferred_targets):,}곳. 드릴 시작을 누르면 현재 위치에서 다시 시도합니다."
                )
            else:
                self.pause("이동 가능한 지도 영역의 순회를 마쳤습니다.")
            return
        goal = self.targets[self.index]
        px, py = state["position"]
        start = (px // 16, py // 16)
        if not clear_of_players((goal[0] * 16 + 8, goal[1] * 16 + 8), self.players):
            self.defer_drill_target(now, "player_on_target")
            return
        path = self.terrain.path(start, goal)
        if len(path) > 7:
            # The next sweep point is a walk away (a wall at a row boundary, or
            # loot pickup and fights moved the character): drill the remaining
            # point nearest on foot first, without losing the other one. Before,
            # the sweep walked back and forth across the map (drill-events
            # 2026-12-06, 신기루섬 필드4).
            best_index = self.nearest_target(start, len(path) - 3)
            if best_index is not None and best_index != self.index:
                self.targets[self.index], self.targets[best_index] = self.targets[best_index], goal
                goal = self.targets[self.index]
                path = self.terrain.path(start, goal)
        if not path:
            self.defer_drill_target(now, "no_path")
            return
        candidate = None
        rw, rh = state["render"]
        cx, cy = state["camera"]
        for tile in path[1:] or [goal]:
            point = (tile[0] * 16 + 8, tile[1] * 16 + 8)
            if math.hypot(point[0] - px, point[1] - py) > 96:
                break
            if (
                safe_point(point[0] - cx, point[1] - cy, rw, rh)
                and clear_of_players(point, self.players)
                and clear_of_actors(point, self.blockers)
                and (not self.terrain.portals or self.terrain.drill_segment_clear((px, py), point))
            ):
                candidate = point
        if candidate is None:
            # At a map boundary the avatar can be underneath the HUD. Rebase
            # to a visible safe target rather than ending the sweep after one drill.
            visible = [
                i
                for i in range(self.index, len(self.targets))
                if safe_point(self.targets[i][0] * 16 + 8 - cx, self.targets[i][1] * 16 + 8 - cy, rw, rh)
                and clear_of_players((self.targets[i][0] * 16 + 8, self.targets[i][1] * 16 + 8), self.players)
            ]
            if visible:
                new_index = min(
                    visible,
                    key=lambda i: math.dist(
                        (self.targets[i][0] * 16 + 8, self.targets[i][1] * 16 + 8), (px, py)
                    ),
                )
                goal = self.targets[new_index]
                path = self.terrain.path(start, goal)
                for tile in path[1:] or path:
                    point = (tile[0] * 16 + 8, tile[1] * 16 + 8)
                    if math.dist(point, (px, py)) > 320:
                        break
                    if (
                        safe_point(point[0] - cx, point[1] - cy, rw, rh)
                        and clear_of_players(point, self.players)
                        and clear_of_actors(point, self.blockers)
                        and (not self.terrain.portals or self.terrain.drill_segment_clear((px, py), point))
                    ):
                        candidate = point
                        break
                if candidate:
                    self.targets[self.index], self.targets[new_index] = goal, self.targets[self.index]
            if candidate is None:
                self.defer_drill_target(now, "no_visible_spot")
                self.wait_or_pause("화면에서 클릭 가능한 다음 지점 탐색 중")
                return
        before = {(item["actor"], item["id"]) for item in self.scan_items(state, now)}
        if self.mouse.click(candidate, state) is False:
            self.defer_drill_target(now, "click_refused")
            return
        self.pending = {
            "point": candidate,
            "time": now,
            "moved": now,
            "distance": math.hypot(candidate[0] - px, candidate[1] - py),
            "retry": 0,
            "crazy": crazy,
            "life": state.get("life"),
            "seen_request": False,
            "instant_pulsed": False,
            "drop_seen": False,
            "items_before": before,
        }
        self.trace(
            "click",
            point=candidate,
            goal=goal,
            on_route=math.dist(candidate, (goal[0] * 16 + 8, goal[1] * 16 + 8)) <= 20,
            refusal=getattr(self.mouse, "last_refusal", None),
        )

    def focus_game(self, timeout=1.5):
        """Bring the game (or its Magpie scaled window) to the front.

        Start buttons live in the Electron client, so the daemon borrows the
        foreground thread's input queue for the call (``win32/focus.py``).
        """
        if self.mouse.foreground():
            return True
        target = self.mouse.scaled_window() or self.hwnd
        deadline = time.monotonic() + timeout
        next_try = 0
        while time.monotonic() < deadline:
            if self.mouse.foreground():
                time.sleep(0.15)  # let the click that started us settle
                return True
            if time.monotonic() >= next_try:
                bring_to_front(target)
                next_try = time.monotonic() + 0.4
            time.sleep(0.03)
        return self.mouse.foreground()

    def start_activity(self, mode, trial):
        """Start ``mode`` (optionally as a trial), or pause it if it is running."""
        if self.running and self.mode == mode and not trial:
            self.pause("일시정지했습니다.")
            return
        if self.mode != mode:
            self.pause("동작 모드 변경")
            self.mode = mode
            self.hunter = Hunter(self)
            if mode == "drill" and not trial:
                self.world = None
            else:
                self.prepare(32)
            self.events.put(("mode", mode))
        elif mode != "drill" or trial:
            current = self.game.state()
            if current["world"] != self.world or current["map_index"] != self.map_index:
                self.prepare(32)
        if self.running:
            self.pause("시범 실행 준비")
        if not self.focus_game():
            self.notify("게임 창을 앞으로 가져오지 못했습니다. 게임 창을 클릭한 뒤 다시 시작하세요.")
            return
        self.toggle(trial)

    def begin_job(self, spec):
        """Start an inventory job (list a tab / use an item) between ticks."""
        job_id = spec["id"]

        def refuse(reason):
            self.jobs[job_id] = dict(id=job_id, kind=spec.get("kind"), state="failed", reason=reason, used=0)

        if self.job is not None and self.job.active:
            return refuse("다른 인벤토리 작업이 진행 중입니다.")
        if self.drill_swap.active:
            return refuse("드릴 교체 중입니다. 잠시 뒤 다시 요청하세요.")
        if spec["kind"] == "travel":
            if self.running:
                self.pause(f"이동 요청으로 자동 {'드릴' if self.mode == 'drill' else '사냥'}을 멈췄습니다.")
            job = TravelJob(
                self, job_id, map_query=spec.get("map"), npc_query=spec.get("npc"), graph=self.world_graph
            )
        else:
            job = InventoryJob(
                self,
                job_id,
                spec["kind"],
                tab=spec.get("tab", "use"),
                name=spec.get("name"),
                count=spec.get("count", 0),
            )
        self.jobs[job_id] = job.status
        for old in list(self.jobs)[:-20]:
            del self.jobs[old]
        if not self.focus_game():
            job.finish("게임 창을 앞으로 가져오지 못했습니다. 게임 창을 클릭한 뒤 다시 요청하세요.")
            return None
        job.start(self.game.state(), time.monotonic())
        self.job = job
        if job.status["kind"] == "travel":
            self.notify(f"이동 중 · {job.status['target']}")
        else:
            self.notify(
                "인벤토리 작업 중 · "
                + (f"{job.name} {job.count}개 사용" if job.kind == "use" else "목록 읽기")
            )
        return None

    def tick_job(self, state, now=None):
        job = self.job
        touched = getattr(self.input_guard, "last_physical_input", 0)
        if not self.mouse.foreground():
            job.finish("게임 창이 앞에 없어 중단했습니다.")
        elif job.status["kind"] == "travel" and touched > job.began:
            # The player clicked or pressed a key in the game: they take over.
            job.finish("직접 조작으로 중단했습니다")
        else:
            job.tick(state, time.monotonic() if now is None else now)
        if not job.active:
            self.job = None
            if job.status["kind"] == "travel":
                done = job.status["state"] == "done"
                self.notify(
                    f"이동 {'완료' if done else '중단'} · {job.status.get('target')}"
                    + ("" if done else f" · {job.status.get('reason', '')}")
                )
            elif self.running:
                self.notify("인벤토리 작업 끝 · 하던 일을 이어서 합니다")

    def handle_command(self, cmd, value):
        if self.job is not None and cmd in ("pause", "stop", "manual_pause", "emergency"):
            self.job.cancel(f"사용자 입력으로 중단 · {value or cmd}")
        if cmd == "inventory_job":
            self.begin_job(value)
        elif cmd == "start":
            # Idempotent start for MCP: "activity" toggles a running mode off.
            if self.running and self.mode == value:
                self.notify(f"이미 자동 {'드릴' if value == 'drill' else '사냥'} 중입니다.")
            else:
                self.start_activity(value, None)
        elif cmd == "prepare":
            self.wait_or_pause("지형 읽는 중")
            self.world = None
            self.route_spacing = value
            if not self.continuous_drill:
                self.prepare(value)
        elif cmd == "pause":
            self.pause("정지 — 마우스 버튼 해제됨")
        elif cmd == "stop":
            if self.running:
                self.pause(f"{value} — 자동 {'드릴' if self.mode == 'drill' else '사냥'}을 종료했습니다.")
        elif cmd == "manual_pause":
            if self.continuous_drill:
                self.wait_or_pause("직접 입력 대기", 3)
            else:
                self.pause("직접 조작으로 일시정지 — " + (value or "입력 감지"))
        elif cmd == "hunt_refresh":
            self.wait_or_pause("사냥 스킬 정보 읽는 중")
            self.hunter.inspect_skills(self.game.state())
            self.notify("사냥 스킬 정보를 읽었습니다. 사용 스킬을 설정하세요.")
        elif cmd == "drill_defense":
            # Off: drilling ignores nearby monsters (a fight already under way finishes).
            self.drill_defense = bool(value)
        elif cmd == "hunt_settings":
            # From the client while possibly hunting: apply without pausing.
            self.hunter.apply_settings(value)
        elif cmd == "hunt_apply":
            self.wait_or_pause("사냥 설정을 적용했습니다.")
            self.hunter.apply_settings(value)
        elif cmd == "mode":
            self.pause("동작 모드 변경")
            self.mode = value
            self.hunter = Hunter(self)
            self.prepare(32)
        elif cmd == "activity":
            self.start_activity(*value)
        elif cmd == "emergency":
            self.pause("긴급정지 — 마우스 버튼 해제됨")
        elif cmd == "close":
            self.closed = True

    def follow_map(self, state, now):
        """While idle, re-read the map after a map change so the preview follows.

        Map loading makes the terrain/portal tables briefly unreadable; retry
        once a second until they validate. The map number can also switch
        before the collision grid does, so a grid the player stands outside of
        is read again too.
        """
        same_map = (state["world"], state["map_index"]) == (self.world, self.map_index)
        if (same_map and self.terrain_fits(state)) or now < self.map_retry_at:
            return
        self.map_retry_at = now + 1
        try:
            self.prepare(self.route_spacing, state)
        except (OSError, ValueError, RuntimeError, struct.error) as exc:
            log.info("맵 변경 감지 · 지형 읽기 재시도 (%s)", exc)
            return
        log.info(
            "맵 변경 감지 · 지도 미리보기 갱신 (%s)", self.map_name(state["map_index"]) or "맵 이름 확인 중"
        )

    def refresh_map_info(self, state, now):
        """Re-read the minimap content: at once after a map change, else every few seconds.

        Only changes are sent (``map_info`` event). A failed read on a new map
        clears the old map's content and is retried a second later.
        """
        reader = getattr(self.game, "map_info", None)
        if reader is None or not state or "map_index" not in state:
            return
        key = (state.get("world"), state["map_index"])
        same_map = key == self.map_info_key
        if same_map and now < self.map_info_at:
            return
        self.load_character_names(now)
        previous = self.map_info if same_map else None
        self.map_info_key = key
        try:
            info = reader(state, self.character_names or {}, previous)
        except (OSError, ValueError, RuntimeError, struct.error) as exc:
            self.map_info_at = now + 1
            if not same_map and self.map_info is not None:
                self.map_info = None
                self.events.put(("map_info", None))
            log.debug("미니맵 정보 읽기 재시도 (%s)", exc)
            return
        self.map_info_at = now + MAP_INFO_INTERVAL
        if info != self.map_info:
            self.map_info = info
            self.events.put(("map_info", info))

    def load_character_names(self, now):
        """Scan for the template -> name list on a background thread (takes seconds).

        Until it is done, dots from the map file have no names. When it is
        done the map is read again at once. A scan that finishes after the game
        was reconnected (``reset_map_info``) is dropped.
        """
        busy = self.names_thread is not None and self.names_thread.is_alive()
        if self.character_names is not None or busy or now < self.names_retry_at:
            return
        scan = self.game.character_names
        generation = self.names_generation

        def work():
            try:
                names = scan()
            except (OSError, ValueError, RuntimeError, struct.error) as exc:
                self.names_retry_at = time.monotonic() + NAMES_RETRY
                log.warning("캐릭터 이름 목록 읽기 실패: %s", exc)
                return
            if generation != self.names_generation:
                return
            self.character_names = names
            self.map_info_at = 0
            log.info("캐릭터 이름 %d개 읽음", len(names))
            # Every map's NPC list (sign files), for "where is this NPC" (GET /npcs, MCP find_npc).
            try:
                npc_maps = self.game.npc_maps(names)
            except (OSError, ValueError, RuntimeError, struct.error) as exc:
                log.warning("맵별 NPC 목록 읽기 실패: %s", exc)
                return
            if generation == self.names_generation:
                self.events.put(("npc_maps", npc_maps))
                log.info("NPC가 있는 맵 %d개 읽음", len(npc_maps))

        self.names_thread = threading.Thread(target=work, name="character-names", daemon=True)
        self.names_thread.start()

    def reset_map_info(self):
        """A new game process: names and map content are read again."""
        self.names_generation += 1
        self.character_names = None
        self.names_retry_at = 0
        self.map_info_key = None

    def terrain_fits(self, state):
        """False when the player stands outside the loaded grid (stale map)."""
        width = getattr(self.terrain, "width", None)
        height = getattr(self.terrain, "height", None)
        position = state.get("position")
        if width is None or height is None or not position:
            return True
        return 0 <= position[0] // 16 < width and 0 <= position[1] // 16 < height

    def reconnect_if_closed(self):
        """Return False when the game window is gone and the run should end."""
        if u.IsWindow(self.hwnd):
            return True
        if not self.continuous_drill:
            self.pause("게임 창이 닫혔습니다.")
            return False
        self.wait_or_pause("게임 창 다시 연결 대기")
        hwnd, pid = find_game()
        game = Game(pid)
        self.game.close()
        self.game = game
        self.hwnd = hwnd
        self.attach_mouse(hwnd)
        self.world = None
        self.reset_map_info()
        return True

    def map_name(self, index):
        """The map's name as the client shows it; read once per map."""
        if index in self.map_names:
            return self.map_names[index]
        reader = getattr(self.game, "map_name", None)
        if index is None or reader is None:
            return None
        try:
            name = reader(index)
        except OSError, ValueError, struct.error:
            return None  # retried on the next report
        if name:
            self.map_names[index] = name
        return name

    def status_report(self, state):
        guard = self.input_guard
        return {
            "running": self.running,
            "mode": self.mode,
            **self.hunter.report(),
            **self.defense.report(),
            "drill_defense_enabled": self.drill_defense,
            "message": self.text,
            "attempts": self.attempts,
            "target_index": self.index,
            "manual_input_guard": bool(guard and guard.mouse_guard_installed),
            "input_guard_error": guard.error if guard else "",
            "last_stop": self.last_stop,
            "stop_history": list(self.stop_history),
            "pickup_target": self.pickup_target,
            "completions_per_minute": self.completion_rate.sample(time.monotonic(), self.attempts),
            "trial_limit": self.trial,
            "trial_start_count": getattr(self, "trial_start", 0),
            "drill_portal_regions": self.terrain.portals if self.mode == "drill" and self.terrain else (),
            "drill_health": self.drill_health.health,
            "drill_health_events": list(self.drill_health.events),
            "drill_health_error": self.drill_health.error,
            "drill_wait_reason": self.wait_reason,
            "inventory_job": dict(self.job.status) if self.job is not None else None,
            "drill_swap": dict(
                stage=self.drill_swap.stage, swaps=self.drill_swap.swaps, last=self.drill_swap.last
            ),
            "drill_portal_escape": self.portal_escape["waypoint"] if self.portal_escape else None,
            "last_mouse_event": guard.last_mouse_event if guard else {},
            "target_count": len(self.targets),
            "surveyed_sites": self.index - len(self.deferred_targets),
            "skipped": self.skipped,
            "mouse_held": self.mouse.held,
            "last_click_refusal": getattr(self.mouse, "last_refusal", None),
            "nearby_blockers": len(self.blockers),
            "drill_no_gauge_requests": self.empty_requests,
            "pickups": self.pickups,
            "pickup_keys": self.pickup_keys,
            "collecting": self.loot is not None,
            "loot_skipped": self.loot_skipped,
            "nearby_characters": len(self.players),
            "crazy_events": self.crazy_events,
            "instant_attempts": self.instant_attempts,
            "mode_restores": self.mode_restores,
            "mode_restore_retries": self.mode_guard.retries,
            "pid": os.getpid(),
            "time": time.time(),
            **state,
            "map_name": self.map_name(state.get("map_index")),
        }

    def run(self):
        try:
            self.hwnd, pid = find_game()
            self.game = Game(pid)
            self.reset_map_info()
            self.attach_mouse(self.hwnd)
            log.info("게임 연결: pid=%s hwnd=%s", pid, self.hwnd)
            try:
                self.prepare(32)
            except (OSError, ValueError, RuntimeError, struct.error) as exc:
                log.warning("지형 준비 실패: %s", exc)
                self.notify("지형 준비 대기 · 시작할 때 자동으로 다시 확인합니다.")
            state = {}
            while not self.closed:
                while not self.commands.empty():
                    cmd, value = self.commands.get()
                    try:
                        self.handle_command(cmd, value)
                    except (OSError, ValueError, RuntimeError, struct.error) as exc:
                        log.warning("명령 %s 처리 실패: %s", cmd, exc)
                        self.wait_or_pause("요청한 작업 재확인 · " + str(exc))
                if self.closed:
                    break
                try:
                    if not self.reconnect_if_closed():
                        break
                    self.mouse.flush_releases()
                    state = self.game.state()
                    if self.job is not None:
                        self.last_state = state
                        self.tick_job(state)
                    elif self.running:
                        self.tick(state)
                    else:
                        self.last_state = state
                        self.follow_map(state, time.monotonic())
                    self.refresh_map_info(state, time.monotonic())
                except (OSError, ValueError, RuntimeError, struct.error) as exc:
                    self.wait_or_pause("게임 상태 또는 입력 재시도 대기 · " + str(exc))
                    state = self.last_state
                    time.sleep(0.2)
                if time.monotonic() - self.last_log > 0.25:
                    report = self.status_report(state)
                    write_status(STATUS_FILE, report)
                    self.events.put(("state", report))
                    self.last_log = time.monotonic()
                time.sleep(0.015)
        except Exception:
            log.exception("엔진 오류로 종료")
            self.events.put(("error", traceback.format_exc()))
            write_status(STATUS_FILE, {"running": False, "error": traceback.format_exc()})
        finally:
            if hasattr(self, "mouse"):
                try:
                    self.mouse.button(False)
                    self.mouse.flush_releases()
                except OSError:
                    pass
            if hasattr(self, "game"):
                self.game.close()
