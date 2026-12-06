# 입력과 안전장치

↑ [AGENTS](../AGENTS.md) · 관련: [architecture](architecture.md) · [drill](drill.md) · [testing](testing.md)

## 내보내는 입력 (`win32/input.py` `Mouse`)
- SendInput만 씁니다. 게임 창(또는 Magpie로 확대한 창)이 전경일 때만 입력하고, 아니면 `PermissionError`를 냅니다.
- 클릭은 `navigation/geometry.py` `safe_point`(HUD를 뺀 월드 영역) 안에서만 합니다. 이동(`travel_job.py`)만 고정 HUD 조각(`hud_rects`)만 뺀 더 넓은 `travel_point`를 쓰고, 열린 인벤토리 창은 따로 피합니다. 드릴 중에는 `allowed_click`이 맵이나 포탈 경계를 넘는 클릭을 거부합니다.
- 다른 플레이어 근처(`clear_of_players`)나 몬스터 위(`clear_of_monsters`)는 바닥 클릭 대상에서 뺍니다.
- **최종 클릭 검사**(`Mouse.blocked`): 모든 클릭은 보내기 직전에 두 가지를 확인합니다.
  1. `Engine.click_blocked`(`click_guard`): NPC·펫·플레이어의 실제 영역(`clear_of_actors`) 안이거나, 포탈 영역(+16px)이거나, 포탈을 가로지르는 이동(`portal_click_blocked`)이면 거부합니다. 드릴과 사냥 모두 적용됩니다.
  2. `Mouse.covered`: 그 화면 픽셀 위에 다른 창(도우미 클라이언트 등)이 있으면 거부합니다. 인게임 오버레이는 없앴습니다(예전에는 매크로의 클릭이 오버레이 버튼을 누를 수 있었습니다).
  - 거부된 마지막 사유는 `status.json`의 `last_click_refusal`에 남습니다.

## 시작과 정지
- 시작은 클라이언트의 하단 버튼으로 합니다. 전역 단축키는 없습니다. 데몬의 `Engine.focus_game`이 게임 창을 앞으로 가져온 뒤 시작합니다(`win32/focus.py`). → [architecture](architecture.md#데몬과-클라이언트)
- `input_guard.py` `InputGuard`는 입력을 관찰만 하고 막거나 바꾸지 않습니다.
  - ESC(게임이나 도우미 창이 전경일 때): `stop` 명령 → 자동 드릴 / 사냥 종료
  - Enter, 메뉴 키(I M C S K Q O T), HUD 직접 클릭: `manual_pause` → 연속 드릴은 3초 대기, 그 밖에는 일시정지
  - 도우미가 보낸 입력(injected)은 무시합니다.
- 다른 창으로 전환하면 엔진이 스스로 멈추거나 기다립니다(`Engine.tick`의 전경 검사).

테스트: `tests/test_input_guard.py`, `tests/test_runtime_smoke.py`(좌표 변환, 입력 거부) → [testing](testing.md)
