# MCP 서버 (Claude Code, Codex)

↑ [AGENTS](../AGENTS.md) · 관련: [architecture](architecture.md) · [drill-swap](drill-swap.md)

Claude Code나 Codex에서 "자동사냥 시작해줘", "500 겔더 쿠폰 3개 먹어줘"처럼 말로 도우미를 조작합니다.

## 구조
```
Claude Code / Codex ──stdio MCP──▶ TricksterMCP (일반 권한) ──HTTP·토큰──▶ 데몬 (관리자) ──▶ 게임
Electron 앱 ───────────────────────────────────────────────HTTP·토큰──▶ 데몬
```
- 게임에 손대는 것은 **데몬 하나뿐**입니다. 메모리를 읽고 입력을 보냅니다. MCP 서버와 Electron 앱은 같은 HTTP API를 부르는 요청자입니다.
- MCP 서버(`mcp_server.py`)는 `%LOCALAPPDATA%\TricksterHelper\daemon.json`에서 포트와 토큰을 읽습니다. 표준 라이브러리만 쓰고, JSON-RPC 2.0 메시지를 한 줄에 하나씩 주고받습니다.
- 데몬이 꺼져 있으면 앱을 켜 달라는 안내를 돌려줍니다. MCP 서버가 데몬을 직접 띄우지 않는 것은, 띄우면 터미널 작업 중에 UAC 창이 뜨기 때문입니다.
- 좌표 클릭이나 키 입력 같은 날것의 도구는 열지 않습니다. 메모리로 결과를 확인하는 높은 수준의 동작만 엽니다.

## 도구
| 도구 | 데몬 API | 동작 |
|---|---|---|
| `status` | `GET /state` | 연결, 실행 여부·모드, 맵, HP/MP, 드릴/사냥 통계 |
| `map_info` | `GET /map` | 지금 맵의 NPC 이름·좌표와 포탈 목적지·좌표. 좌표는 캐릭터 위치와 같은 맵 픽셀입니다 |
| `start_hunt` / `start_drill` | `POST /command {cmd:"start"}` | 시작합니다. 이미 같은 모드면 그대로 둡니다(`activity`와 달리 토글하지 않음). 실행될 때까지 최대 4초 기다립니다 |
| `stop` | `POST /command {cmd:"pause"}` | 일시정지 |
| `list_items(tab)` | `POST /items/list` → `GET /jobs/<id>` | 탭의 아이템 이름과 수량(사용 탭은 묶음 수량) |
| `use_item(name, count, tab)` | `POST /items/use` → `GET /jobs/<id>` | 이름이 같은(공백 무시) 아이템을 count번 더블클릭합니다. 수량이 줄었는지 매번 확인하고, 이름이 없으면 비슷한 이름 후보를 돌려줍니다 |

탭 이름: `use`(사용) · `equip`(장비) · `drill`(드릴) · `pet`(펫) · `etc`(기타).

## 인벤토리 작업 (`inventory_job.py`)
- 엔진 루프 안에서 틱마다 한 단계씩 진행합니다. 순서: I(열기) → 탭 클릭 → 이름으로 찾기 → 화면 밖이면 휠로 스크롤 → 더블클릭 → 수량 감소 확인 → 반복 → I(닫기). 진행 중에는 사냥과 드릴을 멈추고, 끝나면 이어서 합니다.
- 작업은 한 번에 하나만 돌고, 드릴 교체 중에는 받지 않습니다. 사용자가 직접 클릭하거나 ESC 등을 누르면 작업을 멈추고 인벤토리를 닫습니다.
- 더블클릭 뒤 1.2초 안에 수량이 줄지 않으면 다시 누릅니다. 3번 모두 실패하면 쿨타임이거나 지금 쓸 수 없는 아이템으로 보고 실패로 끝냅니다.
- **한 번 쓸 때마다 확인합니다.** 대상 칸의 수량이 정확히 1 줄고 다른 칸은 하나도 바뀌지 않았을 때만 1개 사용으로 셉니다. 목록은 갱신 도중에 읽힐 수 있어서, 예상과 다른 상태가 0.3초 넘게 이어질 때만 문제로 봅니다. 문제로 보면 더 누르지 않고 멈춥니다.
  - 대상이 칸에서 사라졌는데 수량상 남아 있어야 하면 커서에 집힌 것입니다. 원래 칸을 한 번 클릭해 내려놓고 멈춥니다.
  - 다른 칸이 바뀌었거나 수량이 2 이상 줄었으면 바로 멈춥니다.
  - 작업 중 맵이 바뀌면 다른 아이템(귀환날개 등)이 쓰인 것이므로 멈춥니다.
- 더블클릭 사이 간격은 `USE_GAP` = Windows 더블클릭 시간 + 0.15초(최소 0.6초)입니다. 2026-12-06 실게임에서 0.3초 간격으로 누르자 일부가 한 번 클릭(아이템 집기)으로 처리됐습니다. 그 결과 쿠폰이 커서에 집혀 "43장 사용"으로 잘못 셌고, 다음 클릭이 다른 아이템(귀환날개 → 맵 이동)을 썼습니다.
- `done`은 요청한 개수를 다 썼거나 아이템이 다 떨어졌을 때만 돌려줍니다. 중단, 읽기 오류, 사용자 입력으로 멈추면 `failed`이고, `used`에 실제로 쓴 개수가 들어갑니다.
- 인벤토리를 사용자가 열어 두었으면 열린 채로 둡니다.
- 결과(`GET /jobs/<id>`): `state`(queued/running/done/failed), `used`, `remaining`, `reason`, `candidates`, `items`.

## 등록
설치판에서는 `TricksterMCP.exe`가 앱의 `resources` 폴더에 있습니다. 설치 폴더 이름은 `productName`이 아니라 `client/package.json`의 `name`(`trickster-helper-client`)을 따릅니다. 사용자에게 보여 주는 등록 안내는 [README](../README.md#claude-code--codex에서-쓰기-mcp)에 있습니다.
```
%LOCALAPPDATA%\Programs\trickster-helper-client\resources\TricksterMCP.exe
```
Claude Code에서는 `--scope user`로 등록해야 모든 폴더에서 쓸 수 있습니다. 기본값인 `local`은 등록한 폴더에서만 보입니다. 소스에서 실행할 때는 exe 대신 `python <저장소>/scripts/trickster_mcp.py`를 씁니다.

## 업데이트
- 설치 경로 `%LOCALAPPDATA%\Programs\trickster-helper-client\resources\TricksterMCP.exe`는 업데이트해도 바뀌지 않으므로 **다시 등록할 필요가 없습니다**.
- Claude Code나 Codex 세션이 열려 있는 동안에는 exe가 실행 중이라 파일이 잠겨 있습니다. 그래서 앱은 업데이트를 설치하기 직전에 데몬을 끄고, 실행 중인 `TricksterMCP.exe`도 강제로 끕니다(`main.cjs` `stopMcpServers`). MCP 서버는 상태가 없어 꺼도 잃는 것이 없습니다.
- 업데이트 뒤에는 Claude Code의 `/mcp`로 다시 연결하거나, Codex 세션을 다시 시작하세요.

## 맵 정보 (`game/map_info.py`)
- 엔진이 루프마다 맵이 바뀌었는지 보고, 바뀌면 바로, 아니면 2초마다 다시 읽습니다. 내용이 바뀔 때만 `map_info` 이벤트를 보내고, 데몬이 이를 `GET /map`으로 내줍니다.
- NPC 이름은 두 곳에서 옵니다. 맵의 사인 파일 목록(`source: "map"`)과, 화면에 나온 NPC 객체(`source: "seen"`)입니다. 둘 다 없으면 `name`이 null입니다.
- 템플릿 → 이름 목록은 힙을 훑어야 해서(약 4초) 게임마다 한 번 백그라운드에서 읽습니다. 그동안은 이름 없이 나옵니다. 메모리 구조는 [game-memory](game-memory.md#미니맵-2026-12-06-조사)에 있습니다.

테스트: `tests/test_mcp_server.py`(프로토콜, 도구, 실제 데몬 HTTP 왕복), `tests/test_inventory_job.py`, `tests/test_map_info.py`.
