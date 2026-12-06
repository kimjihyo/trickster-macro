"""User-configurable hunting settings and per-skill cast policy."""

import json
import math
import os
from pathlib import Path

from trickster_helper.game.skills import SKILL_KINDS
from trickster_helper.paths import APP_DIR

# Tests point this elsewhere: the developer's own saved filters (an empty item
# filter picks up nothing) must not change test results.
SETTINGS = Path(os.environ.get("TRICKSTER_HELPER_SETTINGS") or APP_DIR / "trickster_hunt_settings.json")
DEFAULTS = {
    "basic_attack": True,
    "drill_defense": True,
    "prefer_weak": True,
    "hp_percent": 60,
    "mp_percent": 30,
    "mp_reserve_percent": 20,
    "max_monster_hp": 0,
    "skills": {},
    # Names typed by the user, matched exactly on every map.
    # None = every monster / every item; a list = only those names.
    "monster_filter": None,
    "item_filter": None,
    # Auto drill: drill drops and drops of monsters fought while drilling.
    "drill_item_filter": None,
}
MAX_FILTER_NAMES = 200
CAST_MODES = ("auto", "target", "instant", "ground", "self")
AREA_SKILLS = {2111, 2109}


def load_settings():
    settings = dict(DEFAULTS, skills={})
    if SETTINGS.exists():
        try:
            settings.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
        except OSError, ValueError:
            pass
    try:
        return validate_settings(settings)
    except ValueError, TypeError, AttributeError:
        return validate_settings(DEFAULTS)


def validate_settings(settings):
    out = dict(DEFAULTS, skills={})
    out["basic_attack"] = bool(settings.get("basic_attack", True))
    out["drill_defense"] = bool(settings.get("drill_defense", True))
    out["prefer_weak"] = bool(settings.get("prefer_weak", True))
    for key in ("hp_percent", "mp_percent", "mp_reserve_percent"):
        value = float(settings.get(key, DEFAULTS[key]))
        if not math.isfinite(value) or not 0 <= value <= 100:
            raise ValueError("HP/MP 비율은 0~100입니다.")
        out[key] = value
    out["max_monster_hp"] = max(0, int(settings.get("max_monster_hp", 0)))
    for key in ("monster_filter", "item_filter", "drill_item_filter"):
        value = settings.get(key)
        out[key] = names_list(value) if isinstance(value, list) else None
    for key, value in settings.get("skills", {}).items():
        role = value.get("role", "auto")
        if role not in ("auto", "attack", "buff", "passive", "off"):
            raise ValueError("스킬 분류가 올바르지 않습니다.")
        interval = float(value.get("interval", 120 if role == "buff" else 5))
        reach = float(value.get("range", 80))
        animation = float(value.get("animation", 1.2))
        if not math.isfinite(interval) or not 0.5 <= interval <= 3600:
            raise ValueError("스킬 간격은 0.5~3600초입니다.")
        if not math.isfinite(reach) or not 24 <= reach <= 500:
            raise ValueError("스킬 거리는 24~500픽셀입니다.")
        if not math.isfinite(animation) or not 0 <= animation <= 10:
            raise ValueError("동작 대기는 0~10초입니다.")
        cast = value.get("cast", "auto")
        if cast not in CAST_MODES:
            raise ValueError("스킬 입력 방식이 올바르지 않습니다.")
        radius = float(value.get("radius", 96))
        minimum = int(value.get("min_targets", 1))
        if not math.isfinite(radius) or not 16 <= radius <= 500:
            raise ValueError("범위 반경은 16~500픽셀입니다.")
        if not 1 <= minimum <= 20:
            raise ValueError("최소 대상 수는 1~20입니다.")
        out["skills"][str(int(key))] = {
            "cast": cast,
            "radius": radius,
            "min_targets": minimum,
            "enabled": bool(value.get("enabled", True)),
            "role": role,
            "interval": interval,
            "range": reach,
            "animation": animation,
            "target": value.get("target", "self") if value.get("target") in ("self", "instant") else "self",
        }
    return out


def names_list(values):
    """Unique, non-empty names in order."""
    out = []
    for value in values:
        if isinstance(value, str) and value.strip() and value.strip() not in out:
            out.append(value.strip()[:64])
    return out[:MAX_FILTER_NAMES]


def save_settings(settings):
    out = validate_settings(settings)
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SETTINGS)
    return out


def policy(meta, settings):
    override = settings.get("skills", {}).get(str(meta["id"]), {})
    actual_kind = SKILL_KINDS.get(meta["id"], meta["kind"])
    role = override.get("role", "auto")
    kind = actual_kind if role == "auto" else role
    # Passive classification from the client is authoritative, even if a stale
    # saved profile previously called the same ID an attack skill.
    if meta["kind"] == "passive":
        kind = "passive"
    animation = override.get("animation", {1103: 2.8, 1104: 1.8, 1004: 1.0}.get(meta["id"], 1.2))
    # Without a configured minimum, retry after the action window. The scheduler
    # separately backs off casts that the game does not confirm.
    base_interval = max(0.5, animation) if kind == "attack" else (120 if kind == "buff" else 5)
    auto_cast = (
        ("instant" if meta.get("target_mode") == 0 else "self")
        if kind == "buff"
        else {0: "instant", 2: "target", 3: "ground"}.get(meta.get("target_mode", 2))
    )
    cast = override.get("cast", "auto")
    if cast == "auto":
        cast = override.get("target", auto_cast) if kind == "buff" else auto_cast
    enabled = override.get("enabled", actual_kind in ("attack", "buff") and cast is not None)
    enabled = (
        enabled
        and kind in ("attack", "buff")
        and cast is not None
        and meta.get("slot") is not None
        and meta.get("level", 0) > 0
    )
    reach = override.get("range", {2111: 96, 2109: 160}.get(meta["id"], 80))
    return dict(
        meta,
        kind=actual_kind,
        role=kind,
        enabled=enabled,
        interval=override.get("interval", base_interval),
        cast=cast,
        radius=override.get("radius", 96),
        min_targets=override.get("min_targets", 1),
        area=meta["id"] in AREA_SKILLS or (kind == "attack" and cast in ("instant", "ground", "self")),
        range=reach,
        animation=animation,
        target=override.get("target", "instant" if meta.get("target_mode") == 0 else "self"),
    )
