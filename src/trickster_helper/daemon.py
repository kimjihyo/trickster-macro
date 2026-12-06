"""Background macro process for the Electron client.

Runs the Engine and the InputGuard without a window and serves a small
JSON API on 127.0.0.1 (stdlib only). The port and a per-run token are
written to ``%LOCALAPPDATA%/TricksterHelper/daemon.json``; every request
except ``/health`` must send the token in ``X-Token``. The client starts the
daemon elevated if it is not running and reconnects to an existing one.

Endpoints
- GET  /health            {ok, pid, version}
- GET  /state             compact status for the client
- GET  /events            Server-Sent Events: state / message / terrain / map / hunt
- POST /command           {cmd, value}: activity (drill|hunt; toggles), start (drill|hunt;
                          never toggles off), pause, prepare, shutdown
- POST /items/use         {name, count, tab?}: use an item from the inventory -> 202 {job}
- POST /items/list        {tab?}: names and quantities of one inventory tab -> 202 {job}
- POST /travel            {map} or {npc}: walk there through portals -> 202 {job}
- GET  /jobs/<id>         progress / result of an inventory or travel request
- GET  /terrain           map preview (cells base64, route targets)
- GET  /map               minimap content: NPC dots with names, portals (game/map_info.py)
- GET  /npcs              every map with NPCs and their names (from the maps' sign files)
- GET  /hunt, PUT /hunt   hunting settings and the skill list
- GET  /logs?lines=N      recent helper log lines
- GET  /logs/archive      zip of the log folder
"""

import base64
import ctypes as c
import io
import json
import os
import queue
import secrets
import sys
import threading
import time
import traceback
import zipfile
from ctypes import wintypes as w
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from trickster_helper import __version__
from trickster_helper.engine import Engine
from trickster_helper.game.inventory import TABS
from trickster_helper.hunt.settings import load_settings, policy, save_settings
from trickster_helper.input_guard import InputGuard
from trickster_helper.inventory_job import MAX_USES
from trickster_helper.logs import log, setup, write_status
from trickster_helper.navigation.world import world_graph
from trickster_helper.paths import LOG_DIR, STATUS_FILE
from trickster_helper.win32.process import find_game

DEFAULT_PORT = 47615
INFO_FILE = LOG_DIR.parent / "daemon.json"
ACTIVITIES = ("drill", "hunt")


def view(report, connected, message):
    """The part of the engine's status report the client shows."""
    r = report or {}
    health = r.get("health") or {}
    drill_health = r.get("drill_health") or {}
    return {
        "connected": connected,
        "running": bool(r.get("running")),
        "mode": r.get("mode"),
        "message": message,
        "map": r.get("map_index"),
        "map_name": r.get("map_name"),
        "position": r.get("position"),
        "drill": {
            "surveyed": r.get("surveyed_sites", 0),
            "targets": r.get("target_count", 0),
            "skipped": r.get("skipped", 0),
            "attempts": r.get("attempts", 0),
            "per_minute": r.get("completions_per_minute", 0),
            "life": r.get("life"),
            "swaps": (r.get("drill_swap") or {}).get("swaps", 0),
            "spacing": r.get("route_spacing"),
            "defense": r.get("drill_defense", True),
        },
        "hunt": {
            "kills": r.get("hunt_kills", 0),
            "monsters": r.get("hunt_visible_monsters", 0),
            "route": [m.get("position") for m in r.get("hunt_route") or [] if m.get("position")],
        },
        "pickups": r.get("pickups", 0),
        "job": job_view(r.get("inventory_job")),
        "health": {
            "hp": health.get("hp", drill_health.get("hp")),
            "max_hp": health.get("max_hp", drill_health.get("max_hp")),
            "mp": health.get("mp", drill_health.get("mp")),
            "max_mp": health.get("max_mp", drill_health.get("max_mp")),
        },
    }


def job_view(job):
    """The running app/MCP request, for the client's status line (None when idle)."""
    if not job:
        return None
    keys = ("id", "kind", "state", "stage", "target", "route", "hops", "name", "used", "requested")
    return {k: job[k] for k in keys if k in job}


def terrain_payload(terrain, targets, version):
    return {
        "version": version,
        "width": terrain.width,
        "height": terrain.height,
        "cells": base64.b64encode(bytes(terrain.cells)).decode("ascii"),
        "targets": [list(t) for t in targets[:: max(1, len(targets) // 4000)]],
    }


def skill_rows(catalog, settings):
    rows = []
    for meta in sorted(catalog, key=lambda m: (m.get("slot") or 99, m["id"])):
        p = policy(meta, settings)
        if p["kind"] == "passive" or not p.get("slot"):
            continue
        rows.append(
            {
                "id": p["id"],
                "name": p.get("name") or "이름을 읽지 못한 스킬",
                "slot": p.get("slot"),
                "level": p.get("level", 0),
                "role": p["role"],
                "enabled": bool(p["enabled"]),
            }
        )
    return rows


class Daemon:
    def __init__(self, port=DEFAULT_PORT, engine_factory=Engine, guard_factory=InputGuard):
        self.events = queue.Queue()
        self.engine = engine_factory(self.events)
        self.token = secrets.token_urlsafe(24)
        self.closed = False
        self.connected = False
        self.message = "게임 연결 대기"
        self.report = {}
        self.defense = load_settings()["drill_defense"]
        self.terrain = None
        self.terrain_version = 0
        self.map_info = None
        self.map_version = 0
        self.npc_maps = None
        self.lock = threading.Lock()
        self.subscribers = []
        self.guard = guard_factory(
            stop=lambda reason: self.engine.commands.put(("stop", reason)),
            pause=lambda reason: self.engine.commands.put(("manual_pause", reason)),
            allow_world_click=lambda x, y: bool(
                hasattr(self.engine, "mouse")
                and self.engine.last_state
                and self.engine.mouse.is_world_screen((x, y), self.engine.last_state)
            ),
        )
        self.engine.input_guard = self.guard
        self.server = self.make_server(port)
        self.port = self.server.server_address[1]

    # -- engine side -------------------------------------------------------

    def supervise(self):
        """Keep an engine attached to the game; wait while the game is closed."""
        while not self.closed:
            try:
                find_game()
            except RuntimeError, OSError:
                self.set_connected(False, "게임 실행 대기")
                time.sleep(2)
                continue
            self.engine.closed = False
            self.set_connected(True, None)
            self.engine.run()
            self.set_connected(False, "게임 연결이 끊어졌습니다")
            if not self.closed:
                time.sleep(1)

    def set_connected(self, connected, message):
        changed = connected != self.connected or (message and message != self.message)
        self.connected = connected
        if not connected:
            with self.lock:
                self.map_info = None
                self.npc_maps = None
        if message:
            self.message = message
        if changed:
            self.broadcast("state", self.state())

    def pump(self):
        """Forward engine events to the client streams."""
        while not self.closed:
            try:
                kind, value = self.events.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.handle_event(kind, value)
            except Exception:
                log.exception("이벤트 전달 실패: %s", kind)

    def handle_event(self, kind, value):
        if kind in ("message", "error"):
            self.message = value if kind == "message" else "엔진 오류 · 로그를 확인하세요"
            self.broadcast("state", self.state())
        elif kind == "state":
            self.report = dict(value, route_spacing=self.engine.route_spacing)
            if not value.get("running") and value.get("last_stop"):
                self.message = value["last_stop"]["message"]
            self.broadcast("state", self.state())
        elif kind == "terrain":
            terrain, targets, _ = value
            with self.lock:
                self.terrain_version += 1
                self.terrain = terrain_payload(terrain, targets, self.terrain_version)
            self.broadcast("terrain", {"version": self.terrain_version})
        elif kind == "map_info":
            with self.lock:
                self.map_version += 1
                self.map_info = dict(value, version=self.map_version) if value else None
            self.broadcast("map", {"version": self.map_version})
        elif kind == "npc_maps":
            with self.lock:
                self.npc_maps = value
        elif kind == "hunt_catalog":
            self.broadcast("hunt", {})

    def state(self):
        return view(dict(self.report, drill_defense=self.defense), self.connected, self.message)

    # -- client streams ----------------------------------------------------

    def subscribe(self):
        stream = queue.Queue(maxsize=256)
        with self.lock:
            self.subscribers.append(stream)
        return stream

    def unsubscribe(self, stream):
        with self.lock:
            if stream in self.subscribers:
                self.subscribers.remove(stream)

    def broadcast(self, kind, data):
        with self.lock:
            streams = list(self.subscribers)
        for stream in streams:
            try:
                stream.put_nowait((kind, data))
            except queue.Full:
                pass  # a stalled client misses intermediate states only

    # -- commands ----------------------------------------------------------

    def command(self, cmd, value):
        """Validate a client command and queue it; returns (status, body)."""
        if cmd == "shutdown":
            threading.Thread(target=self.close, name="shutdown", daemon=True).start()
            return 200, {"ok": True}
        if cmd == "pause":
            self.engine.commands.put(("pause", None))
            return 200, {"ok": True}
        if cmd == "defense":
            # Saved even without a game; the engine applies it when it next runs.
            settings = load_settings()
            settings["drill_defense"] = self.defense = bool(value)
            save_settings(settings)
            self.engine.commands.put(("drill_defense", self.defense))
            self.broadcast("state", self.state())
            return 200, {"ok": True}
        if not self.connected:
            return 409, {"error": "게임이 실행 중이 아닙니다."}
        if cmd in ("activity", "start"):
            if value not in ACTIVITIES:
                return 400, {"error": "알 수 없는 동작입니다."}
            self.engine.commands.put(("activity", (value, None)) if cmd == "activity" else ("start", value))
            return 200, {"ok": True}
        if cmd == "prepare":
            try:
                spacing = int(value if value is not None else self.engine.route_spacing)
            except TypeError, ValueError:
                return 400, {"error": "발굴 간격이 올바르지 않습니다."}
            if self.engine.running:
                return 409, {"error": "실행 중에는 지도를 다시 읽을 수 없습니다."}
            self.engine.commands.put(("prepare", max(16, min(128, spacing // 16 * 16))))
            return 200, {"ok": True}
        return 400, {"error": "알 수 없는 명령입니다."}

    def inventory_job(self, kind, body):
        """Queue an inventory request (MCP / app); poll GET /jobs/<id>."""
        if not self.connected:
            return 409, {"error": "게임이 실행 중이 아닙니다."}
        tab = body.get("tab") or "use"
        if tab not in TABS:
            return 400, {"error": f"탭은 {', '.join(TABS)} 중 하나여야 합니다."}
        spec = dict(kind=kind, tab=tab)
        if kind == "use":
            name = str(body.get("name") or "").strip()
            try:
                count = int(body.get("count", 1))
            except TypeError, ValueError:
                count = 0
            if not name:
                return 400, {"error": "아이템 이름이 필요합니다."}
            if not 1 <= count <= MAX_USES:
                return 400, {"error": f"개수는 1~{MAX_USES} 사이여야 합니다."}
            spec.update(name=name[:64], count=count)
        spec["id"] = secrets.token_hex(4)
        self.engine.jobs[spec["id"]] = dict(spec, state="queued", used=0)
        self.engine.commands.put(("inventory_job", spec))
        return 202, {"job": spec["id"]}

    def travel(self, body):
        """Queue a walk to a map ({map}) or an NPC ({npc}); poll GET /jobs/<id>."""
        if not self.connected:
            return 409, {"error": "게임이 실행 중이 아닙니다."}
        target = {k: str(body.get(k) or "").strip()[:64] for k in ("map", "npc")}
        target = {k: v for k, v in target.items() if v}
        if len(target) != 1:
            return 400, {"error": "map 또는 npc 중 하나만 지정하세요."}
        spec = dict(kind="travel", id=secrets.token_hex(4), **target)
        self.engine.jobs[spec["id"]] = dict(spec, state="queued", target=next(iter(target.values())))
        self.engine.commands.put(("inventory_job", spec))
        return 202, {"job": spec["id"]}

    def job(self, job_id):
        status = self.engine.jobs.get(job_id)
        if status is None:
            return 404, {"error": "알 수 없는 작업입니다."}
        return 200, dict(status)

    def current_map(self):
        if not self.connected:
            return 409, {"error": "게임이 실행 중이 아닙니다."}
        with self.lock:
            info = self.map_info
        if info is None:
            return 404, {"error": "맵 정보를 아직 읽지 못했습니다. 맵 이동 중이면 잠시 후 다시 요청하세요."}
        return 200, info

    def npcs(self):
        if not self.connected:
            return 409, {"error": "게임이 실행 중이 아닙니다."}
        with self.lock:
            found = self.npc_maps
        if found is None:
            return 404, {"error": "NPC 목록을 아직 읽는 중입니다. 잠시 후 다시 요청하세요."}
        names = world_graph().names
        return 200, {
            "maps": [
                dict(map=index, map_name=names.get(index), npcs=list(npcs))
                for index, npcs in sorted(found.items())
            ]
        }

    def hunt(self):
        catalog = list(self.engine.hunter.skill_catalog)
        if not catalog and self.connected and not self.engine.running:
            self.engine.commands.put(("hunt_refresh", None))
        settings = load_settings()
        return {
            "settings": {
                k: settings[k]
                for k in (
                    "basic_attack",
                    "hp_percent",
                    "mp_percent",
                    "monster_filter",
                    "item_filter",
                    "drill_item_filter",
                )
            },
            "skills": skill_rows(catalog, settings),
        }

    def save_hunt(self, body):
        settings = load_settings()
        # Filters: names typed by the user, or None for everything.
        for key in (
            "basic_attack",
            "hp_percent",
            "mp_percent",
            "monster_filter",
            "item_filter",
            "drill_item_filter",
        ):
            if key in body:
                settings[key] = body[key]
        for item in body.get("skills", []):
            key = str(int(item["id"]))
            current = dict(settings["skills"].get(key, {}))
            current["enabled"] = bool(item["enabled"])
            settings["skills"][key] = current
        saved = save_settings(settings)
        self.engine.commands.put(("hunt_settings", saved))
        return self.hunt()

    # -- HTTP --------------------------------------------------------------

    def make_server(self, port):
        daemon = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def send_json(self, status, body):
                data = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def authorized(self):
                if secrets.compare_digest(self.headers.get("X-Token", ""), daemon.token):
                    return True
                self.send_json(401, {"error": "unauthorized"})
                return False

            def body(self):
                size = int(self.headers.get("Content-Length") or 0)
                if size > 1_000_000:
                    raise ValueError("요청이 너무 큽니다.")
                return json.loads(self.rfile.read(size) or b"{}")

            def do_GET(self):
                url = urlparse(self.path)
                if url.path == "/health":
                    return self.send_json(200, {"ok": True, "pid": os.getpid(), "version": __version__})
                if not self.authorized():
                    return None
                if url.path == "/state":
                    return self.send_json(200, daemon.state())
                if url.path == "/events":
                    return self.stream()
                if url.path == "/terrain":
                    with daemon.lock:
                        terrain = daemon.terrain
                    return self.send_json(200 if terrain else 404, terrain or {"error": "지도 없음"})
                if url.path == "/map":
                    return self.send_json(*daemon.current_map())
                if url.path == "/npcs":
                    return self.send_json(*daemon.npcs())
                if url.path == "/hunt":
                    return self.send_json(200, daemon.hunt())
                if url.path.startswith("/jobs/"):
                    return self.send_json(*daemon.job(url.path.removeprefix("/jobs/")))
                if url.path == "/logs":
                    lines = int(parse_qs(url.query).get("lines", ["200"])[0])
                    return self.send_json(200, {"lines": tail_log(max(1, min(2000, lines)))})
                if url.path == "/logs/archive":
                    data = log_archive()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return None
                return self.send_json(404, {"error": "not found"})

            def do_POST(self):
                if not self.authorized():
                    return None
                try:
                    body = self.body()
                except ValueError as exc:
                    return self.send_json(400, {"error": str(exc)})
                path = urlparse(self.path).path
                if path == "/command":
                    status, out = daemon.command(body.get("cmd"), body.get("value"))
                    return self.send_json(status, out)
                if path in ("/items/use", "/items/list"):
                    return self.send_json(*daemon.inventory_job(path.removeprefix("/items/"), body))
                if path == "/travel":
                    return self.send_json(*daemon.travel(body))
                return self.send_json(404, {"error": "not found"})

            def do_PUT(self):
                if not self.authorized():
                    return None
                if urlparse(self.path).path != "/hunt":
                    return self.send_json(404, {"error": "not found"})
                try:
                    return self.send_json(200, daemon.save_hunt(self.body()))
                except (ValueError, TypeError, KeyError, OSError) as exc:
                    return self.send_json(400, {"error": str(exc)})

            def stream(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                stream = daemon.subscribe()
                try:
                    self.event("state", daemon.state())
                    if daemon.terrain:
                        self.event("terrain", {"version": daemon.terrain_version})
                    if daemon.map_info:
                        self.event("map", {"version": daemon.map_version})
                    while not daemon.closed:
                        try:
                            kind, data = stream.get(timeout=15)
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                            continue
                        self.event(kind, data)
                except BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError:
                    pass
                finally:
                    daemon.unsubscribe(stream)
                    self.close_connection = True

            def event(self, kind, data):
                payload = json.dumps(data, ensure_ascii=False, default=str)
                self.wfile.write(f"event: {kind}\ndata: {payload}\n\n".encode())
                self.wfile.flush()

        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        return server

    # -- lifecycle ---------------------------------------------------------

    def write_info(self):
        INFO_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = INFO_FILE.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"port": self.port, "token": self.token, "pid": os.getpid(), "version": __version__}),
            encoding="utf-8",
        )
        tmp.replace(INFO_FILE)

    def serve(self):
        self.write_info()
        threads = [
            threading.Thread(target=self.supervise, name="engine", daemon=True),
            threading.Thread(target=self.pump, name="events", daemon=True),
        ]
        for t in threads:
            t.start()
        log.info("데몬 시작: 127.0.0.1:%s", self.port)
        try:
            self.server.serve_forever(poll_interval=0.5)
        finally:
            self.close()
            for t in threads:
                t.join(timeout=2)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.engine.commands.put(("close", None))
        self.engine.closed = True
        self.guard.close()
        try:
            if json.loads(INFO_FILE.read_text(encoding="utf-8")).get("pid") == os.getpid():
                INFO_FILE.unlink()
        except OSError, ValueError:
            pass
        threading.Thread(target=self.server.shutdown, daemon=True).start()
        log.info("데몬 종료")


def tail_log(lines):
    path = LOG_DIR / "helper.log"
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - lines * 400))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]


def log_archive():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(LOG_DIR.glob("*")):
            if path.is_file() and (path.suffix in (".log", ".jsonl", ".json") or ".log." in path.name):
                try:
                    z.write(path, path.name)
                except OSError:
                    continue
    return buffer.getvalue()


def single_instance():
    """Mutex handle, or None if a daemon is already running."""
    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.argtypes = [c.c_void_p, w.BOOL, w.LPCWSTR]
    k.CreateMutexW.restype = w.HANDLE
    mutex = k.CreateMutexW(None, True, "Local\\TricksterHelperDaemon")
    if not mutex:
        raise c.WinError(c.get_last_error())
    if c.get_last_error() == 183:
        k.CloseHandle(mutex)
        return None
    return mutex


def main():
    setup("helper")
    try:
        if not c.windll.shell32.IsUserAnAdmin():
            raise RuntimeError("관리자 권한으로 실행하세요.")
        mutex = single_instance()
        if mutex is None:
            log.info("이미 실행 중인 데몬이 있어 종료합니다.")
            return 0
        c.windll.user32.SetProcessDPIAware()
        Daemon().serve()
        return 0
    except Exception:
        log.exception("데몬 시작 실패")
        write_status(STATUS_FILE, {"running": False, "error": traceback.format_exc()})
        return 1


if __name__ == "__main__":
    sys.exit(main())
