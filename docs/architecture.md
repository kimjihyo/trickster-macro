# 구조

↑ [AGENTS](../AGENTS.md) · 관련: [game-memory](game-memory.md) · [drill](drill.md) · [hunt](hunt.md) · [input-and-safety](input-and-safety.md) · [logging](logging.md)

## 스레드
| 스레드 | 하는 일 | 코드 |
|---|---|---|
| 데몬 메인 | 127.0.0.1 HTTP API (+ SSE). 클라이언트 요청을 명령 큐로 넘김 | `daemon.py` `Daemon.serve` |
| `events` | 엔진 이벤트(`state`, `message`, `terrain`, `hunt_catalog`)를 SSE 구독자에게 전달 | `Daemon.pump` |
| `engine` | 게임이 켜질 때까지 2초마다 확인(`Daemon.supervise`) 후 15ms 루프: 명령 처리 → 상태 읽기 → `tick` → 0.25초마다 `status.json` 기록 | `engine.py` `Engine.run` |
| `input-guard` | 키보드·마우스 저수준 훅. 입력을 막지 않고 관찰만 함 | `input_guard.py` |

대기 중에 맵이 바뀌면 `Engine.follow_map`이 지형을 다시 읽어 `terrain` 이벤트를 보내므로, 클라이언트의 미니맵이 따라 바뀝니다(맵 로딩 중이면 1초마다 재시도).

데몬과 엔진은 큐 두 개로만 주고받습니다. 데몬→엔진은 `engine.commands`에 `(cmd, value)`를 넣고(`Engine.handle_command`), 엔진→데몬은 `engine.events`에 `message`, `state`, `terrain`, `mode`를 넣습니다. 다른 스레드에서 엔진 상태를 직접 바꾸지 마세요.

## 패키지 (`src/trickster_helper/`)
- `win32/`: `api.py`(DLL 시그니처, 구조체), `process.py`(게임 창 찾기, 빌드 검증, read/pointer), `input.py`(Mouse: 클릭, 키 입력, Magpie 좌표 변환)
- `game/`: 메모리 → dict 스냅샷. `client.py`(Game.state, terrain, portal, item, player), `actors.py`(액터 테이블 순회, 몬스터), `player.py`(HP/MP, 퀵슬롯, 동작 phase), `skills.py`(스킬 정보, 버프)
- `navigation/`: `terrain.py`(충돌 격자, 순회 경로, A*), `geometry.py`(HUD 안전 영역, line_clear), `portal_escape.py`
- `drill/`: `workflow.py`(게이지 제어, phase 판정, 모드 가드), `defense.py`(드릴 중 몬스터 대응)
- `hunt/`: `hunter.py`, `planner.py`, `area.py`, `control.py`, `scheduler.py`, `settings.py`
- `loot.py`: 드롭 추적과 줍기 접근 → [loot](loot.md)
- `engine.py`: 드릴 tick과 모드 전환. 사냥 tick은 `Hunter.tick`에 맡김
- `daemon.py`: 백그라운드 매크로 프로세스(관리자). 엔진, 입력 감시, HTTP API → 아래 [데몬과 클라이언트](#데몬과-클라이언트)
- `paths.py`, `logs.py`: 설정 위치, 로그 → [logging](logging.md)
- `highlight.py`: 아이템 탐지 하이라이트 오버레이(별도 실행 도구, `scripts/start_highlight.ps1`)

## 상태 dict
`Game.state()`가 매 루프 새 dict를 돌려줍니다. 주요 키는 `position`, `camera`, `render`, `phase`(드릴 phase), `actor_phase`(캐릭터 동작), `drill_mode`, `life`, `crazy_*`, `gauge_visible`입니다. 각 키의 의미는 [game-memory](game-memory.md), 사용하는 곳은 [drill](drill.md)을 보세요.

## 데몬과 클라이언트
- **데몬** (`daemon.py`, 관리자 권한, 창 없음): `python -m trickster_helper` 또는 `scripts/helper.pyw`. 릴리스에서는 `TricksterDaemon.exe`입니다. 시작하면 `%LOCALAPPDATA%\TricksterHelper\daemon.json`에 `{port, token, pid}`를 씁니다(기본 포트 47615, 쓰고 있으면 아무 포트). `/health` 말고는 모든 요청에 `X-Token`이 필요합니다. 한 번에 하나만 실행됩니다(뮤텍스). 연결 중이면 화면 전체 로딩 스피너, 연결할 수 없으면 하단 모달(닫기 / 다시 시작)만 보이고 메인 화면에는 데몬 배너가 없습니다. 클라이언트 창을 닫으면 클라이언트가 `POST /command {"cmd":"shutdown"}`을 보내 데몬도 끝납니다(실행 중이던 매크로도 멈춤). 클라이언트만 비정상 종료되면 데몬은 남고, 다음 클라이언트가 다시 붙습니다.
- **클라이언트** (`client/`, Electron + React + Vite): 토스 앱 다크 테마, 375×812 창. 제목 줄에 현재 버전이 있고, 새 버전이 있으면 탭 위에 업데이트 배너(새 버전 번호, 업데이트하기)가 뜹니다 → [release](release.md). 탭은 자동드릴 · 자동사냥 · 미니맵 · 로그이고(미니맵 탭은 지도 위에 NPC 점과 포탈을 그리고 아래에 목록을 보여 줍니다), 탭마다 하단 고정 버튼이 하나 있습니다(시작/정지, 시작/정지, 미니맵 갱신, 로그 다운로드).
  - `electron/main.cjs`: 토큰을 들고 API와 SSE를 대신 호출해 렌더러로 넘깁니다(렌더러는 토큰을 모름). 데몬이 없으면 `Start-Process -Verb RunAs`로 띄웁니다. UAC는 한 번만 뜹니다. 개발 중에는 `pythonw.exe scripts/helper.pyw`를 쓰고(`TRICKSTER_PYTHON`으로 바꿀 수 있음), 패키지에서는 `resources/TricksterDaemon.exe`를 씁니다.
  - `src/App.jsx`(탭, 버튼, 연결 상태), `src/tabs.jsx`(탭 내용), `src/ui.jsx`(카드, 행, 스위치, 스테퍼), `src/styles.css`(색과 치수)
  - 시작 버튼 → `activity` 명령 → `Engine.start_activity` → `focus_game`이 `win32/focus.py` `bring_to_front`로 게임 창을 앞으로 가져온 뒤 시작합니다. 클라이언트가 전경이라 그냥 `SetForegroundWindow`는 막히므로, 전경 스레드의 입력 큐에 잠깐 붙습니다(키 입력 없음).
  - 실행: `cd client; npm install; npm start`(빌드 후 실행). 화면 확인: `TRICKSTER_SHOT=<폴더>`로 실행하면 탭별 캡처를 저장하고 종료합니다(개발 모드만).

| API | 내용 |
|---|---|
| `GET /state`, `GET /events` | 클라이언트용 요약 상태(`daemon.view`), SSE(`state`, `terrain`, `hunt`) |
| `POST /command` | `activity`(drill/hunt, 실행 중이면 정지), `start`(drill/hunt, 이미 실행 중이면 그대로 — MCP용), `pause`, `prepare`(발굴 간격, 실행 중 거부), `defense`(드릴 중 방어 on/off, 설정 파일 `drill_defense`에 저장), `shutdown` |
| `GET /terrain` | 미니맵: 충돌 격자(base64), 순회 지점 |
| `GET /map` | 지금 맵의 NPC 점(이름, 좌표)과 포탈(목적지 맵). 바뀌면 `map` 이벤트. 게임이 없으면 409, 아직 못 읽었으면 404 |
| `POST /items/use`, `POST /items/list`, `GET /jobs/<id>` | 인벤토리 아이템 사용, 탭 목록 읽기. 202로 작업 id를 돌려주고 결과는 `/jobs`로 확인 → [mcp](mcp.md) |
| `GET /npcs` | 맵마다 사인 파일에 있는 NPC 이름(`[{map, map_name, npcs}]`). NPC 이름 목록을 읽은 뒤 엔진이 한 번 보냄(`npc_maps` 이벤트). 게임이 없으면 409, 아직이면 404 |
| `POST /travel` | `{map}` 또는 `{npc}`: 포탈로 걸어서 이동(MCP 전용). 202로 작업 id. 진행 중인 작업은 `/state`의 `job` → [mcp](mcp.md#이동-travel_jobpy-navigationworldpy) |
| `GET/PUT /hunt` | 기본 공격, HP/MP 회복약 %, 몬스터 필터(`monster_filter`), 아이템 필터(`item_filter`), 자동드릴 아이템 필터(`drill_item_filter`): 직접 입력한 이름 목록, `null`이면 전부. 퀵슬롯 스킬 on/off. 저장해도 사냥을 멈추지 않음(`hunt_settings` 명령) |
| `GET /logs`, `GET /logs/archive` | `helper.log` 끝부분, 로그 폴더 zip |
