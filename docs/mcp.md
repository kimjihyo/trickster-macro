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
| `go_to_map(name)` | `POST /travel {map}` → `GET /jobs/<id>` | 그 맵까지 포탈을 따라 걸어갑니다. 최대 5분 기다리고, 그보다 길면 `state: "running"`으로 먼저 답합니다(진행은 `status`의 `job`) |
| `go_to_npc(name)` | `POST /travel {npc}` → `GET /jobs/<id>` | 그 NPC가 있는 맵까지 간 뒤 NPC 옆(56px 안)에 섭니다. 카운터 뒤처럼 바닥이 닿지 않는 NPC는 걸어갈 수 있는 가장 가까운 곳(160px 안)까지 갑니다. 말은 걸지 않습니다 |
| `find_monster(name)` | (없음, 내장 데이터) | 몬스터가 나오는 맵과 레벨. trickster-db `trickster.sqlite`(`monsters`, `monster_locations`, `monster_location_evidence`)에서 만든 `data/monster_spawns.json`(이름 1,384개, 이름이 같은 클라이언트 레코드는 합침) 기준이라 게임이 꺼져 있어도 됩니다. `source`: 일반(MonsterRegionInfo), 미션, 하르콘 수호전. 이름이 맞으면(공백·대소문자 무시) 그 몬스터만, 아니면 후보 5개 |
| `find_npc(name)` | `GET /npcs`(있으면) | NPC가 있는 맵과 맵 안의 배치 좌표(`positions`, 맵 픽셀). trickster-db `trickster.sqlite`(`npcs`, `npc_locations`)에서 만든 `data/npc_locations.json`(NPC 365명, 배치 1,651곳) 기준이라 게임이 꺼져 있어도 됩니다. 게임이 실행 중이면 게임 메모리의 맵별 사인 NPC 목록(`map_info.npc_maps`, NPC 이름을 읽은 직후 한 번 읽어 둔 것)도 합치고 `live: true`를 돌려줍니다. 게임 목록에만 있는 맵은 `positions`가 비어 있습니다. 클라이언트 배치 기준이라 퀘스트 진행이나 서버 이벤트에 따라 실제로는 없을 수 있습니다. 이름 맞추기는 `find_monster`와 같습니다 |
| `filters` | `GET /hunt` | 필터 3개: `hunt_monsters`(잡을 몬스터), `hunt_items`(사냥 중 주울 아이템), `drill_items`(드릴 중 주울 아이템). `null`은 전부, `[]`는 아무것도 아님 |
| `set_filters(hunt_monsters, hunt_items, drill_items, allow_unknown)` | `PUT /hunt` | 넘긴 필터만 바꿔 저장합니다. 실행 중인 사냥이나 드릴에도 바로 적용됩니다. 이름은 trickster-db 목록(`names.py`)과 공백·대소문자를 무시하고 맞춰 게임 표기로 고치고, 고친 것은 `corrected`에 알려 줍니다. 목록에 없는 이름이 하나라도 있으면 아무것도 바꾸지 않고 이름마다 후보 5개를 돌려줍니다. `allow_unknown: true`면 그대로 저장하고 `unknown`에 표시합니다 |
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

## 이동 (`travel_job.py`, `navigation/world.py`)
- 맵 연결은 `src/trickster_helper/data/map_graph.json`에 있습니다. 비공개 저장소 trickster-db의 `trickster.sqlite`(`map_nodes`, `map_edges`)에서 맵 이름과 걸어서 지나는 연결(`region_portal`, `door_portal`)만 남긴 것입니다(799개 맵, 1,116개 연결). 실행 중에 내려받지 않습니다. 갱신: `python tools/import_trickster_db.py <trickster-db 폴더>`.
- 맵 번호는 메모리의 `map_index`와 같습니다. 2026-12-06 아쿠아리스(43) 포탈 6개와 여관(44) 출구가 메모리 값과 픽셀 단위로 같았습니다.
- 경로는 포탈 수가 가장 적은 길입니다. 다른 층(`layer` ≠ 0) 포탈은 비용을 더 줍니다. NPC 순간이동과 귀환 아이템은 쓰지 않습니다.
- 맵 하나를 지날 때마다:
  1. 충돌 격자에서 다음 포탈을 뺀 나머지 포탈 칸을 막습니다.
  2. 포탈 안쪽 칸까지 A*로 길을 찾고, 그 길에서 가장 먼 클릭 가능한 칸(260px 안)을 누릅니다.
  3. 메모리의 맵 번호로 도착을 확인합니다. 예상과 다른 맵이면 그 자리에서 경로를 다시 짭니다.
- 클릭 영역은 드릴·사냥의 `safe_point`보다 넓은 `travel_point`입니다. 화면 가장자리 16px과 고정 HUD 조각(`geometry.hud_rects`: 왼쪽 위 상태창·파티, 미니맵, 퀘스트 창, 채팅창, 퀵슬롯, 메뉴 바)만 뺍니다. 작은 맵이나 맵 끝에서는 카메라가 멈춰 포탈이 화면 가장자리에 있습니다. 예를 들어 여관 출구는 화면 x 824~924에 있고, 맵 아래쪽 포탈은 화면 아래쪽에 있습니다. 예전에는 화면 아래 135px 전체를 뺐는데, 실제로 그 높이를 가리는 것은 왼쪽 채팅창뿐입니다(오른쪽은 메뉴 바 28px). 인벤토리가 열려 있으면 그 창 영역(+12px)은 누르지 않습니다.
- 포탈 안쪽 칸 중 지금 화면에서 누를 수 있는 칸을 먼저 목표로 삼습니다. 그래서 포탈 일부가 채팅창에 가려져도 보이는 쪽으로 들어갑니다. 멈춰 서면 그 목표 근처 칸을 빼고 포탈의 다른 부분으로 다시 길을 찾습니다. 남은 길이 모두 HUD에 가려져 있으면 "HUD에 가려져 클릭할 수 없습니다"라는 이유로 끝납니다. 멈출 때마다 `drill-events.jsonl`에 `travel_job` `stage: "stuck"`(카메라, 경로 끝, 가려짐 여부)을 남깁니다.
- NPC 찾기: 지금 맵의 미니맵 NPC를 먼저 보고, 없으면 모든 맵의 사인 NPC 목록(`map_info.npc_maps`)에서 이름을 찾습니다. 여러 맵에 있으면 가장 가까운 맵으로 갑니다.
- 다음 경우에 멈춥니다(`failed`):
  - 사용자가 게임에서 직접 클릭하거나 키를 누를 때, ESC를 누를 때, 게임 창이 뒤로 갈 때
  - 2.5초 동안 8px도 못 움직이는 일이 4번 넘을 때
  - 한 맵에서 150초를 넘길 때
- 사냥이나 드릴 중에 요청하면 그 활동을 멈춥니다. 이동이 끝나도 다시 시작하지 않습니다.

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

테스트: `tests/test_mcp_server.py`(프로토콜, 도구, 실제 데몬 HTTP 왕복), `tests/test_inventory_job.py`, `tests/test_map_info.py`, `tests/test_travel.py`(경로, 가짜 맵을 걷는 이동 작업, 클릭 영역).
