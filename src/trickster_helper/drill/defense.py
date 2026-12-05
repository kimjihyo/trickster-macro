"""Nearby combat detour that preserves the parent drill sweep and counters."""

import json
import math
import struct
import time
from collections import deque

from trickster_helper.game.actors import living, monsters
from trickster_helper.game.player import hotbar, vitals
from trickster_helper.hunt.hunter import Hunter
from trickster_helper.hunt.planner import HuntPlanner
from trickster_helper.logs import log
from trickster_helper.paths import LOG_DIR


class DefenseEngine:
    drill_hp_managed = True

    def __init__(self, parent):
        object.__setattr__(self, "parent", parent)
        object.__setattr__(self, "attempts", 0)
        object.__setattr__(self, "trial", None)
        object.__setattr__(self, "trial_start", 0)

    def __getattr__(self, key):
        return getattr(self.parent, key)

    def pause(self, text):
        self.parent.defense.retry(text)

    def __setattr__(self, key, value):
        if key in ("attempts", "trial", "trial_start"):
            object.__setattr__(self, key, value)
        else:
            setattr(self.parent, key, value)


class DrillHealth:
    death_log = LOG_DIR / "drill_deaths.jsonl"

    def __init__(self):
        self.health = {}
        self.events = deque(maxlen=80)
        self.sample_at = self.inspect_at = self.input_until = 0
        self.dead_checked = False
        self.error = ""
        self.last_defense = None

    def record(self, event, state, stage, **details):
        self.events.append(
            dict(
                time=time.time(),
                event=event,
                map=state["map_index"],
                position=state["position"],
                phase=state["phase"],
                actor_phase=state["actor_phase"],
                drill_mode=state["drill_mode"],
                defense=stage,
                hp=self.health.get("hp"),
                max_hp=self.health.get("max_hp"),
                **details,
            )
        )

    def check(self, engine, state, now):
        if now < self.sample_at:
            return self.health.get("hp") == 0 or now < self.input_until
        self.sample_at = now + 0.10
        stage = engine.defense.stage
        try:
            current = vitals(engine.game, state)
        except (OSError, ValueError, RuntimeError, struct.error) as exc:
            if self.error != str(exc):
                self.record("health_read_error", state, stage, error=str(exc))
            self.error = str(exc)
            return self.health.get("hp") == 0
        previous = self.health.get("hp")
        self.health = current
        hp = current["hp"]
        target = engine.defense.hunter.target if engine.defense.hunter else None
        defense = (
            stage,
            engine.defense.mode_tries,
            engine.defense.combat_ready,
            (target["actor"], target["id"]) if target else None,
        )
        if defense != self.last_defense:
            self.record(
                "defense_state",
                state,
                stage,
                mode_attempts=defense[1],
                combat_ready=defense[2],
                target=defense[3],
            )
            self.last_defense = defense
        if previous != hp:
            self.record("hp", state, stage, previous=previous)
            if previous is not None and hp < previous:
                engine.defense.next_scan = 0
        if hp:
            self.dead_checked = False
        guard = engine.hunter
        if (
            (hp == 0 or hp < current["max_hp"] * guard.settings["hp_percent"] / 100)
            and not self.dead_checked
            and now >= max(self.inspect_at, guard.next_potion.get("hp", 0))
        ):
            self.inspect_at = now + 0.4
            try:
                _, slots = hotbar(engine.game, state)
            except (OSError, ValueError, RuntimeError, struct.error) as exc:
                if self.error != str(exc):
                    self.record("slot_read_error", state, stage, error=str(exc))
                self.error = str(exc)
            else:
                self.error = ""
                guard.slots = slots
                stock = [(s["key"], s["count"]) for s in slots if s.get("category") == 10]
                if guard.use_potion("hp", 10, now):
                    self.input_until = now + 0.15
                    if engine.defense.hunter:
                        engine.defense.hunter.scheduler.attempt = None
                    self.record("hp_potion_key", state, stage, stock_before=stock)
                elif not self.events or self.events[-1]["event"] != "no_hp_potion":
                    self.record("no_hp_potion", state, stage, stock=stock)
                self.dead_checked = hp == 0
        if hp == 0:
            if previous != 0:
                engine.mouse.button(False)
                engine.controller.held = False
                self.record("death_observed", state, stage)
                log.warning("캐릭터 사망 감지 (위치 %s, 방어 단계 %s)", state["position"], stage)
                try:
                    self.death_log.parent.mkdir(parents=True, exist_ok=True)
                    with self.death_log.open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(list(self.events), ensure_ascii=False) + "\n")
                except OSError as exc:
                    self.error = str(exc)
            return True
        return now < self.input_until


class DrillDefense:
    def __init__(self, engine):
        self.e = engine
        self.stage = "idle"
        self.hunter = None
        self.anchor = None
        self.next_scan = 0
        self.next_mode = 0
        self.mode_tries = 0
        self.kills = 0
        self.episodes = 0
        self.return_at = 0
        self.combat_ready = False
        self.last_return = None
        # Shared with each episode's Hunter. A monster it gave up on (no safe
        # path, no damage, ...) must not restart defense the moment drilling
        # resumes, or the sweep never continues.
        self.blacklist = {}

    def ignore_target(self, now, seconds=20):
        target = self.hunter.target if self.hunter else None
        if target:
            self.blacklist[(target["actor"], target["id"])] = max(
                self.blacklist.get((target["actor"], target["id"]), 0), now + seconds
            )

    def retry(self, text):
        if not self.e.continuous_drill:
            self.e.pause(text)
            return
        self.ignore_target(time.monotonic())
        if self.hunter:
            self.kills += self.hunter.kills
        self.hunter = None
        self.stage = "idle"
        self.combat_ready = False
        self.e.wait_or_pause("방어 조건 재확인 · " + text, 1)

    def report(self):
        return dict(
            drill_defending=self.stage != "idle",
            drill_defense_stage=self.stage,
            drill_defense_kills=self.kills + (self.hunter.kills if self.hunter else 0),
            drill_defense_count=self.episodes,
            drill_defense_target=self.hunter.target if self.hunter else None,
            drill_defense_health=getattr(self.hunter, "health", {}),
            drill_defense_casts=self.hunter.scheduler.stats if self.hunter else {},
            drill_defense_events=list(self.hunter.trace)[-20:] if self.hunter else [],
            drill_defense_last_return=self.last_return,
        )

    def start(self, state, now, mobs):
        e = self.e
        self.anchor = tuple(state["position"])
        proxy = DefenseEngine(e)
        hunter = Hunter(proxy)
        hunter.planner = HuntPlanner(e.terrain)
        hunter.mobs = mobs
        hunter.next_scan = 0
        hunter.blacklist = self.blacklist
        hunter.defense_anchor = self.anchor
        hunter.defense_radius = 144
        hunter.defense_done = False
        hunter.reset()
        hunter.next_input = now
        self.hunter = hunter
        self.stage = "fighting"
        self.episodes += 1
        self.mode_tries = 0
        self.next_mode = now
        self.combat_ready = False
        e.pending = None
        e.was_active = False
        e.cycle_instant = False
        e.mouse.button(False)
        e.controller.held = False
        e.notify("주변 몬스터 대응 중 — 처치 후 현재 드릴 경로로 복귀합니다.")
        if hasattr(e, "trace"):
            e.trace("defense_start", monsters=len(mobs), anchor=self.anchor)

    def nearby_threat(self, state, now):
        e = self.e
        if now < self.next_scan:
            return None, []
        self.next_scan = now + 0.2
        nearby = [
            m
            for m in monsters(e.game, state)
            if living(m) and math.dist(m["position"], state["position"]) <= 144
        ]
        if not nearby:
            return None, []
        maximum = getattr(getattr(e, "hunter", None), "settings", {}).get("max_monster_hp", 0)
        planner = HuntPlanner(e.terrain)
        for key in [key for key, until in self.blacklist.items() if until <= now]:
            del self.blacklist[key]
        target = planner.choose(state["position"], nearby, self.blacklist, now, maximum)
        if target is None or planner.cost > 192:
            self.next_scan = now + 0.6
            return None, []
        return target, nearby

    def resume_drilling(self, state, now, reason):
        e = self.e
        pos = state["position"]
        if reason != "arrived" and e.index < len(e.targets):
            # Rotate only the unvisited part so neither completed nor deferred cells are lost.
            remaining = e.targets[e.index :]
            first = min(
                range(len(remaining)),
                key=lambda i: math.hypot(
                    remaining[i][0] * 16 + 8 - pos[0], remaining[i][1] * 16 + 8 - pos[1]
                ),
            )
            e.targets[e.index :] = remaining[first:] + remaining[:first]
        self.last_return = dict(reason=reason, position=pos, anchor=self.anchor)
        if hasattr(e, "trace"):
            e.trace("defense_end", reason=reason, anchor=self.anchor)
        self.kills += self.hunter.kills
        self.hunter = None
        self.stage = "idle"
        self.next_scan = now
        e.ready_at = now
        e.mode_guard.reset()
        e.notify(
            "주변 정리 완료 — 기존 드릴 순회 재개"
            if reason == "arrived"
            else "원래 드릴 지점 복귀를 건너뛰고 현재 위치 근처에서 순회를 재개합니다."
        )
        return False

    def return_to_drill(self, state, now):
        hunter = self.hunter
        if not hunter.ready_for_action(state, now) or hunter.use_needed_potion(now):
            return True
        pos = state["position"]
        target, mobs = self.nearby_threat(state, now)
        if target:
            hunter.defense_anchor = tuple(pos)
            hunter.defense_done = False
            hunter.mobs = mobs
            hunter.adopt_target(target, state, now, "드릴 복귀 중 접근한 몬스터")
            self.stage = "fighting"
            self.mode_tries = 0
            self.next_mode = now
            self.e.notify("드릴 복귀 중 몬스터 접근 — 방어 재개")
            return True
        if math.dist(pos, self.anchor) <= 24:
            return self.resume_drilling(state, now, "arrived")
        if math.dist(pos, self.return_position) >= 8:
            self.return_position = tuple(pos)
            self.progress_at = now
        if now - self.progress_at >= 3 or now - self.return_at >= 30:
            return self.resume_drilling(state, now, "return_stalled")
        if state["drill_mode"]:
            return self.resume_drilling(state, now, "already_drilling")
        if now >= hunter.next_players:
            hunter.players = self.e.game.other_characters(state)
            hunter.next_players = now + 0.25
        if not hunter.approach(self.anchor, state, now):
            return self.resume_drilling(state, now, "no_return_path")
        return True

    def tick(self, state, now, allow_start=False):
        e = self.e
        if self.stage in ("idle", "returning"):
            try:
                if self.stage == "returning":
                    return self.return_to_drill(state, now)
                if not allow_start:
                    return False
                target, nearby = self.nearby_threat(state, now)
                if target is None:
                    return False
                self.start(state, now, nearby)
            except (OSError, ValueError, struct.error) as exc:
                self.retry("드릴 주변 방어 정보 읽기 실패 · " + str(exc))
                return True
            if not e.running:
                return True
        if state["drill_mode"]:
            if state.get("gauge_visible") and 2 <= state["phase"] <= 6:
                e.mouse.button(e.controller.update(state["phase"], state["pressure"], state["band"]))
                return True
            if e.controller.held:
                e.mouse.button(False)
                e.controller.held = False
            if state["actor_phase"] not in (0, 1):
                return True
            if now < self.next_mode:
                return True
            e.mouse.tap_key(0x44)
            self.mode_tries += 1
            self.next_mode = now + (0.6 if self.mode_tries < 3 else 1.2)
            return True
        if self.stage == "fighting":
            if e.controller.held:
                e.mouse.button(False)
                e.controller.held = False
            if not self.combat_ready:
                self.hunter.inspect_skills(state)
                self.hunter.next_input = now
                self.combat_ready = True
                if not self.hunter.settings["basic_attack"] and not any(
                    s["enabled"] and s["role"] == "attack" for s in self.hunter.skills
                ):
                    self.retry("공격 스킬 또는 기본 공격 설정 대기")
                    return True
            self.hunter.tick(state, now)
            if self.hunter is None:
                return True
            if (
                e.running
                and self.hunter.defense_done
                and not self.hunter.target
                and not self.hunter.collector
            ):
                self.stage = "returning"
                self.return_at = self.progress_at = now
                self.return_position = tuple(state["position"])
                self.next_scan = now
                e.notify("주변 정리 완료 — 기존 드릴 지점으로 복귀 중")
            return True
        return False
