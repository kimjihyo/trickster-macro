# 구조

↑ [AGENTS](../AGENTS.md) · 관련: [game-memory](game-memory.md) · [drill](drill.md) · [hunt](hunt.md) · [input-and-safety](input-and-safety.md) · [logging](logging.md)

## 스레드
| 스레드 | 하는 일 | 코드 |
|---|---|---|
| Tk 메인 | 메인 창, 오버레이, 사냥 설정. 엔진 이벤트를 60ms마다 확인 | `ui/app.py`, `ui/overlay.py`, `ui/hunt_editor.py` |
| `engine` | 15ms 루프: 명령 처리 → 상태 읽기 → `tick` → 0.25초마다 `status.json` 기록 | `engine.py` `Engine.run` |
| `input-guard` | 키보드·마우스 저수준 훅. 입력을 막지 않고 관찰만 함 | `input_guard.py` |

대기 중에 맵이 바뀌면 `Engine.follow_map`이 지형을 다시 읽어 `terrain` 이벤트를 보내므로, 메인 창의 지도 미리보기가 따라 바뀝니다(맵 로딩 중이면 1초마다 재시도).

UI와 엔진은 큐 두 개로만 주고받습니다. UI→엔진은 `engine.commands`에 `(cmd, value)`를 넣고(`Engine.handle_command`), 엔진→UI는 `engine.events`에 `message`, `state`, `terrain`, `mode`를 넣습니다. 다른 스레드에서 엔진 상태를 직접 바꾸지 마세요.

## 패키지 (`src/trickster_helper/`)
- `win32/`: `api.py`(DLL 시그니처, 구조체), `process.py`(게임 창 찾기, 빌드 검증, read/pointer), `input.py`(Mouse: 클릭, 키 입력, Magpie 좌표 변환)
- `game/`: 메모리 → dict 스냅샷. `client.py`(Game.state, terrain, portal, item, player), `actors.py`(액터 테이블 순회, 몬스터), `player.py`(HP/MP, 퀵슬롯, 동작 phase), `skills.py`(스킬 정보, 버프)
- `navigation/`: `terrain.py`(충돌 격자, 순회 경로, A*), `geometry.py`(HUD 안전 영역, line_clear), `portal_escape.py`
- `drill/`: `workflow.py`(게이지 제어, phase 판정, 모드 가드), `defense.py`(드릴 중 몬스터 대응)
- `hunt/`: `hunter.py`, `planner.py`, `area.py`, `control.py`, `scheduler.py`, `settings.py`
- `loot.py`: 드롭 추적과 줍기 접근 → [loot](loot.md)
- `engine.py`: 드릴 tick과 모드 전환. 사냥 tick은 `Hunter.tick`에 맡김
- `paths.py`, `logs.py`: 설정 위치, 로그 → [logging](logging.md)
- `highlight.py`: 아이템 탐지 하이라이트 오버레이(별도 실행 도구, `scripts/start_highlight.ps1`)

## 상태 dict
`Game.state()`가 매 루프 새 dict를 돌려줍니다. 주요 키는 `position`, `camera`, `render`, `phase`(드릴 phase), `actor_phase`(캐릭터 동작), `drill_mode`, `life`, `crazy_*`, `gauge_visible`입니다. 각 키의 의미는 [game-memory](game-memory.md), 사용하는 곳은 [drill](drill.md)을 보세요.
