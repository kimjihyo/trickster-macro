"""MCP server (stdio) for Claude Code, Codex and other MCP clients.

The daemon is the only process that touches the game: it runs elevated,
reads memory and sends input, and opens its commands as a local HTTP API.
This server is just another client of that API, like the Electron app. It
runs without admin rights, reads the daemon's port and token from
``%LOCALAPPDATA%/TricksterHelper/daemon.json``, and never starts the daemon
itself (that would raise a UAC prompt in the middle of a terminal session).

Only verified, high-level actions are exposed. There are no raw clicks or
keys. Protocol: JSON-RPC 2.0, one message per line on stdin/stdout.

Register:
    claude mcp add trickster -- <path>/TricksterMCP.exe
    (Codex, ~/.codex/config.toml)  [mcp_servers.trickster]  command = "<path>/TricksterMCP.exe"
From source: ``python scripts/trickster_mcp.py`` instead of the exe.
"""

import json
import sys
import time
import urllib.error
import urllib.request

from trickster_helper import __version__
from trickster_helper.names import NameList, monster_spawns, name_list, npc_places
from trickster_helper.paths import LOG_DIR

INFO_FILE = LOG_DIR.parent / "daemon.json"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
TABS = ("use", "equip", "drill", "pet", "etc")
NOT_RUNNING = "TricksterHelper 앱(데몬)이 실행 중이 아닙니다. 앱을 켜서 게임에 연결한 뒤 다시 요청하세요."


class DaemonError(Exception):
    pass


class Daemon:
    """HTTP client for the running daemon (port and token from daemon.json)."""

    def __init__(self, info_file=INFO_FILE):
        self.info_file = info_file

    def request(self, method, path, body=None, timeout=5):
        try:
            info = json.loads(self.info_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DaemonError(NOT_RUNNING) from exc
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{info['port']}{path}",
            data=data,
            method=method,
            headers={"X-Token": info["token"], "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return json.loads(res.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                message = json.loads(exc.read()).get("error")
            except ValueError:
                message = None
            raise DaemonError(message or f"데몬 오류 ({exc.code})") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise DaemonError(NOT_RUNNING) from exc


def tool(name, description, properties=None, required=()):
    schema = {"type": "object", "properties": properties or {}, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return {"name": name, "description": description, "inputSchema": schema}


TAB_PROPERTY = {
    "type": "string",
    "enum": list(TABS),
    "description": "인벤토리 탭: use(사용), equip(장비), drill(드릴), pet(펫), etc(기타). 기본 use.",
}

# MCP argument -> (daemon setting, name list). A filter is a list of exact game
# names; null means everything, [] means nothing.
FILTERS = {
    "hunt_monsters": ("monster_filter", "monsters"),
    "hunt_items": ("item_filter", "items"),
    "drill_items": ("drill_item_filter", "items"),
}
FILTER_PROPERTY = {
    "anyOf": [{"type": "array", "items": {"type": "string"}, "maxItems": 200}, {"type": "null"}],
}
TRAVEL_WAIT = 300  # s an MCP call waits for a walk before answering "still running"
TRAVEL_NOTE = (
    "포탈만 걸어서 지나갑니다(NPC 순간이동, 귀환 아이템은 쓰지 않음). 사냥/드릴 중이면 멈춥니다. "
    "가는 동안 게임 창이 앞에 있어야 하고, 사용자가 마우스/키보드를 쓰면 중단됩니다. "
    "오래 걸리면 state=running으로 먼저 답하니 status로 진행 상황을 확인하세요."
)

TOOLS = [
    tool(
        "status",
        "트릭스터 도우미 상태: 게임 연결, 자동사냥/자동드릴 실행 여부, 맵, HP/MP, 진행 중인 인벤토리 작업.",
    ),
    tool(
        "map_info",
        "지금 맵의 미니맵 내용: NPC 이름과 좌표, 포탈과 목적지 맵. 좌표는 게임 맵 픽셀(캐릭터 위치와 같은 단위)입니다. "
        "이름이 null인 NPC는 맵 파일에 없고 아직 화면에 나온 적이 없는 NPC입니다.",
    ),
    tool(
        "go_to_map",
        "지정한 맵까지 포탈을 따라 걸어서 이동합니다. 이름은 공백을 무시하고 비교하며, 일부만 맞는 이름이 여러 개면 "
        "후보를 돌려줍니다. " + TRAVEL_NOTE,
        {"name": {"type": "string", "description": "맵 이름, 예: 메갈로폴리스 광장"}},
        required=("name",),
    ),
    tool(
        "go_to_npc",
        "지정한 NPC 옆까지 이동합니다. 지금 맵에 없으면 그 NPC가 있는 맵을 찾아 포탈로 걸어간 뒤 NPC 옆에 섭니다"
        "(말을 걸지는 않음). " + TRAVEL_NOTE,
        {"name": {"type": "string", "description": "NPC 이름, 예: 돈 주반니"}},
        required=("name",),
    ),
    tool(
        "find_monster",
        "몬스터가 나오는 맵(출현 지역)과 레벨을 알려 줍니다. trickster-db의 클라이언트 데이터 기준이며 게임이 꺼져 "
        "있어도 됩니다. 이름이 정확히 맞으면(공백·대소문자 무시) 그 몬스터만, 아니면 비슷한 이름 최대 5개를 돌려줍니다. "
        "source: 일반(지역 출현), 미션, 하르콘 수호전. maps가 비어 있으면 출현 맵 정보가 없는 몬스터입니다.",
        {"name": {"type": "string", "description": "몬스터 이름, 예: 코라퓨퓨"}},
        required=("name",),
    ),
    tool(
        "find_npc",
        "NPC가 있는 맵과 그 맵의 배치 좌표(positions, 맵 픽셀)를 알려 줍니다. trickster-db의 클라이언트 배치 "
        "데이터 기준이라 게임이 꺼져 있어도 되고, 게임이 실행 중이면 게임 메모리의 맵별 NPC 목록도 합칩니다(live). "
        "퀘스트 진행이나 서버 이벤트에 따라 실제로는 없을 수 있습니다. 이름이 정확히 맞으면(공백·대소문자 무시) 그 "
        "NPC만, 아니면 비슷한 이름 최대 5개를 돌려줍니다. 지금 맵의 NPC는 map_info, 그 NPC에게 가려면 go_to_npc.",
        {"name": {"type": "string", "description": "NPC 이름, 예: 돈 주반니"}},
        required=("name",),
    ),
    tool(
        "filters",
        "자동사냥/자동드릴 필터: hunt_monsters(사냥할 몬스터), hunt_items(사냥 중 주울 아이템), "
        "drill_items(드릴 중 주울 아이템). null이면 전부, 빈 목록이면 아무것도 아님, 목록이면 그 이름만.",
    ),
    tool(
        "set_filters",
        "자동사냥/자동드릴 필터를 바꿉니다. 넘긴 항목만 바뀌고 저장되며, 실행 중인 사냥/드릴에도 바로 적용됩니다. "
        "각 항목은 정확한 게임 이름 목록이거나 null(전부)입니다. 빈 목록은 아무것도 아님(몬스터가 빈 목록이면 사냥이 "
        "멈춤). 이름은 trickster-db 목록과 공백·대소문자를 무시하고 맞춰 게임 표기로 고칩니다. 목록에 없는 이름이 "
        "있으면 아무것도 바꾸지 않고 비슷한 이름 후보를 돌려줍니다(allow_unknown=true면 그대로 저장).",
        {
            "hunt_monsters": {**FILTER_PROPERTY, "description": "사냥할 몬스터 이름 목록, null이면 전부"},
            "hunt_items": {**FILTER_PROPERTY, "description": "사냥 중 주울 아이템 이름 목록, null이면 전부"},
            "drill_items": {**FILTER_PROPERTY, "description": "드릴 중 주울 아이템 이름 목록, null이면 전부"},
            "allow_unknown": {"type": "boolean", "description": "DB에 없는 이름도 그대로 저장 (기본 false)"},
        },
    ),
    tool(
        "start_hunt",
        "자동사냥을 시작합니다(앱에 저장된 사냥 설정과 필터 사용, 필터는 set_filters로 바꿈). 이미 사냥 중이면 그대로 둡니다. "
        "게임 창이 앞으로 나옵니다.",
    ),
    tool(
        "start_drill",
        "자동드릴을 시작합니다. 이미 드릴 중이면 그대로 둡니다. 게임 창이 앞으로 나옵니다.",
    ),
    tool("stop", "자동사냥/자동드릴을 멈춥니다(일시정지)."),
    tool(
        "list_items",
        "인벤토리 한 탭의 아이템 이름과 수량을 읽습니다. 인벤토리를 잠깐 열었다 닫습니다. "
        "use_item에 쓸 정확한 이름을 확인할 때 씁니다.",
        {"tab": TAB_PROPERTY},
    ),
    tool(
        "use_item",
        "인벤토리에서 이름이 같은 아이템(공백 무시)을 count번 사용합니다(더블클릭). 쓸 때마다 수량이 줄었는지 "
        "확인하고 실제로 쓴 개수를 돌려줍니다. 사냥/드릴 중이면 잠깐 멈췄다가 이어갑니다. 이름이 없으면 비슷한 "
        "이름 후보를 돌려줍니다.",
        {
            "name": {"type": "string", "description": "게임에 표시되는 아이템 이름, 예: 500 겔더 쿠폰"},
            "count": {"type": "integer", "minimum": 1, "maximum": 100, "description": "사용할 개수 (기본 1)"},
            "tab": TAB_PROPERTY,
        },
        required=("name",),
    ),
]


class Server:
    def __init__(self, daemon=None, *, sleep=time.sleep, clock=time.monotonic):
        self.daemon = daemon or Daemon()
        self.sleep = sleep
        self.clock = clock

    # -- tools ----------------------------------------------------------------

    def call(self, name, args):
        handler = getattr(self, "tool_" + name, None)
        if handler is None or name not in {t["name"] for t in TOOLS}:
            raise DaemonError(f"알 수 없는 도구: {name}")
        return handler(**args)

    def tool_status(self):
        state = self.daemon.request("GET", "/state")
        hunt = dict(state.get("hunt") or {})
        hunt.pop("route", None)
        return {
            k: v
            for k, v in dict(state, hunt=hunt).items()
            if k
            in (
                "connected",
                "running",
                "mode",
                "message",
                "map_name",
                "health",
                "drill",
                "hunt",
                "pickups",
                "job",
            )
        }

    def tool_map_info(self):
        info = self.daemon.request("GET", "/map")
        return {
            "map": info.get("map"),
            "map_name": info.get("map_name"),
            "npcs": [dict(name=n.get("name"), position=n.get("position")) for n in info.get("npcs", [])],
            "portals": [
                dict(
                    destination=p.get("destination_name"),
                    map=p.get("destination"),
                    position=p.get("position"),
                )
                for p in info.get("portals", [])
            ],
        }

    def start(self, mode):
        self.daemon.request("POST", "/command", {"cmd": "start", "value": mode})
        deadline = self.clock() + 4
        state = {}
        while self.clock() < deadline:
            self.sleep(0.3)
            state = self.daemon.request("GET", "/state")
            if state.get("running") and state.get("mode") == mode:
                return {"started": True, "mode": mode, "message": state.get("message")}
        return {"started": False, "mode": mode, "message": state.get("message")}

    def tool_start_hunt(self):
        return self.start("hunt")

    def tool_start_drill(self):
        return self.start("drill")

    def tool_stop(self):
        self.daemon.request("POST", "/command", {"cmd": "pause"})
        return {"stopped": True}

    def wait_job(self, job_id, timeout):
        deadline = self.clock() + timeout
        while True:
            status = self.daemon.request("GET", f"/jobs/{job_id}")
            if status.get("state") in ("done", "failed"):
                return status
            if self.clock() >= deadline:
                return dict(
                    status, state="timeout", reason="시간 안에 끝나지 않았습니다. status로 확인하세요."
                )
            self.sleep(0.2)

    def tool_list_items(self, tab="use"):
        job = self.daemon.request("POST", "/items/list", {"tab": tab})["job"]
        status = self.wait_job(job, 20)
        out = {"tab": tab, "state": status.get("state"), "items": status.get("items", [])}
        if status.get("reason"):
            out["reason"] = status["reason"]
        return out

    def tool_use_item(self, name, count=1, tab="use"):
        job = self.daemon.request("POST", "/items/use", {"name": name, "count": count, "tab": tab})["job"]
        status = self.wait_job(job, 20 + 4 * count)
        keys = ("state", "name", "requested", "used", "remaining", "reason", "candidates")
        return {k: status[k] for k in keys if status.get(k) is not None}

    def tool_find_monster(self, name):
        found = monster_spawns().find(name)
        if not found["monsters"]:
            return {"state": "failed", "reason": f"몬스터를 찾지 못했습니다: {name}"}
        return found

    def tool_find_npc(self, name):
        # The client's placement files (bundled), plus what the running game lists.
        places = {
            npc: [dict(spot, positions=list(spot["positions"])) for spot in spots]
            for npc, spots in npc_places().items()
        }
        try:
            live = self.daemon.request("GET", "/npcs")["maps"]
        except DaemonError:
            live = None
        for entry in live or []:
            for npc in entry["npcs"]:
                spots = places.setdefault(npc, [])
                if all(spot["map"] != entry["map"] for spot in spots):
                    spots.append(dict(map=entry["map"], map_name=entry["map_name"], positions=[]))
        names = NameList(sorted(places))
        exact = names.resolve(name)
        hits = [exact] if exact else names.suggest(name)
        if not hits:
            return {"state": "failed", "reason": f"NPC를 찾지 못했습니다: {name}"}
        return {
            "exact": exact is not None,
            "live": live is not None,
            "npcs": [dict(name=n, maps=places[n]) for n in hits],
        }

    def tool_filters(self):
        settings = self.daemon.request("GET", "/hunt")["settings"]
        return {arg: settings.get(key) for arg, (key, _) in FILTERS.items()}

    def tool_set_filters(self, allow_unknown=False, **filters):
        if not filters:
            raise DaemonError("바꿀 필터(hunt_monsters, hunt_items, drill_items)를 하나 이상 넘기세요.")
        body, corrected, unknown = {}, {}, {}
        for arg, value in filters.items():
            if arg not in FILTERS:
                raise DaemonError(f"알 수 없는 필터: {arg}")
            key, kind = FILTERS[arg]
            if value is None:
                body[key] = None
                continue
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise DaemonError(f"{arg}는 이름 목록이거나 null이어야 합니다.")
            names = []
            for typed in value:
                if not typed.strip():
                    continue
                name = name_list(kind).resolve(typed)
                if name is None:
                    unknown[typed.strip()] = name_list(kind).suggest(typed)
                    name = typed.strip()
                elif name != typed:
                    corrected[typed] = name
                if name not in names:
                    names.append(name)
            body[key] = names
        if unknown and not allow_unknown:
            return {
                "state": "failed",
                "reason": "목록에 없는 이름이 있어 아무것도 바꾸지 않았습니다. 후보 중에서 고르거나 allow_unknown=true로 "
                "다시 요청하세요.",
                "candidates": unknown,
            }
        settings = self.daemon.request("PUT", "/hunt", body)["settings"]
        out = {arg: settings.get(key) for arg, (key, _) in FILTERS.items()}
        if corrected:
            out["corrected"] = corrected
        if unknown:
            out["unknown"] = list(unknown)
        return out

    def travel(self, body):
        job = self.daemon.request("POST", "/travel", body)["job"]
        status = self.wait_job(job, TRAVEL_WAIT)
        if status.get("state") == "timeout":
            status = dict(status, state="running", reason="아직 이동 중입니다. status의 job으로 확인하세요.")
        keys = (
            "state",
            "target",
            "destination",
            "map_name",
            "route",
            "hops",
            "stage",
            "reason",
            "candidates",
        )
        return {k: status[k] for k in keys if status.get(k) not in (None, [])} | {"job": job}

    def tool_go_to_map(self, name):
        return self.travel({"map": name})

    def tool_go_to_npc(self, name):
        return self.travel({"npc": name})

    # -- JSON-RPC -------------------------------------------------------------

    def handle(self, message):
        """Response dict for one request, or None for notifications."""
        method = message.get("method")
        if "id" not in message:
            return None
        rid = message["id"]
        params = message.get("params") or {}
        if method == "initialize":
            wanted = params.get("protocolVersion")
            result = {
                "protocolVersion": wanted if wanted in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "trickster-helper", "version": __version__},
                "instructions": (
                    "트릭스터 온라인 도우미. 자동사냥/자동드릴 시작·정지, 상태 확인, 지금 맵의 NPC·포탈, 인벤토리 아이템 사용, 포탈로 이동, 사냥/드릴 필터. "
                    "아이템 이름이 확실하지 않으면 list_items로 먼저 확인하세요. 필터는 정확한 게임 이름으로만 맞으므로 set_filters가 "
                    "돌려주는 후보에서 고르세요."
                ),
            }
            return {"jsonrpc": "2.0", "id": rid, "result": result}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": rid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
        if method == "tools/call":
            try:
                result = self.call(params.get("name"), params.get("arguments") or {})
                failed = isinstance(result, dict) and result.get("state") in ("failed", "timeout")
                text, error = json.dumps(result, ensure_ascii=False), failed
            except DaemonError as exc:
                text, error = str(exc), True
            except TypeError as exc:
                text, error = f"잘못된 인자: {exc}", True
            content = {"content": [{"type": "text", "text": text}], "isError": error}
            return {"jsonrpc": "2.0", "id": rid, "result": content}
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "error": {"code": -32601, "message": f"method not found: {method}"},
        }

    def serve(self, stdin=None, stdout=None):
        stdin = stdin or sys.stdin.buffer
        stdout = stdout or sys.stdout.buffer
        for line in stdin:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
            else:
                reply = self.handle(message) if isinstance(message, dict) else None
            if reply is not None:
                stdout.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
                stdout.flush()


def main():
    Server().serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
