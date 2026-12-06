# 자동 드릴

↑ [AGENTS](../AGENTS.md) · 관련: [drill-swap](drill-swap.md) · [architecture](architecture.md) · [loot](loot.md) · [hunt](hunt.md) · [game-memory](game-memory.md) · [input-and-safety](input-and-safety.md)

## 흐름 (`Engine.tick`, `engine.py`)
1. 맵이 바뀌면 경로를 다시 준비하고 계속합니다. 포탈 근처나 순회 영역 밖이면 `return_to_route`로 돌아옵니다.
2. 몬스터가 144px 안에 있으면 `DrillDefense`가 전투를 맡습니다. 끝나면 원래 지점으로 돌아와 순회를 이어갑니다. → `drill/defense.py` 클라이언트의 **방어** 토글을 끄면(`Engine.drill_defense`, 설정 `drill_defense`) 새 전투를 시작하지 않고 몬스터가 붙어도 드릴을 계속합니다. 이미 시작된 전투는 끝까지 갑니다.
3. `workflow_phase`와 `Engine.orphan_request`로 phase를 해석합니다. 2–6이면 `PressureController`로 게이지를 조절합니다. 크레이지 보너스 중이면 클릭 한 번으로 처리합니다.
4. 드릴이 끝나면 `LootCollector`로 드롭을 줍습니다. → [loot](loot.md)
5. 다음 순회 지점(`Terrain.route`, 지그재그)까지 경로를 찾아 화면 안의 안전한 지점을 클릭합니다.
   - 다음 지점까지 7칸 넘게 걸어야 하면(벽이 있는 줄 끝, 줍기나 전투로 밀려난 뒤) 남은 지점 중 걸어서 가장 가까운 곳(`Engine.nearest_target`, `Terrain.distances`)을 먼저 팝니다. 다른 지점은 순서만 바뀌고 빠지지 않습니다. 예전에는 지그재그 순서를 그대로 따라 맵을 가로질러 오가거나, 화면 밖의 먼 지점을 0.6초마다 하나씩 미루며 서 있었습니다(2026-12-06 신기루섬 필드4 로그: 18개를 미루는 동안 11초 정지).
   - 판 자리에서 20px 안의 남은 지점은 모두 방문한 것으로 칩니다(`Engine.mark_drilled`). 같은 자리를 또 파지 않습니다.

## 아이템 필터 (`drill_item_filter`)
- 자동드릴 탭의 **주울 아이템**에서 정합니다. 사냥의 `item_filter`와는 따로 저장합니다(설정 파일, `PUT /hunt`). `None`이면 전부 줍고, 목록이면 그 이름만 줍고, 빈 목록이면 아무것도 줍지 않습니다. 이름은 앞뒤 공백을 뺀 정확한 이름으로 비교합니다. 입력란 자동완성은 [hunt](hunt.md#몬스터-필터와-아이템-필터)와 같습니다.
- `collect_drill_drops`와 늦게 떨어진 드롭 확인(`late_check_at`)은 모두 `Hunter.wanted_items`를 거칩니다. 그래서 고르지 않은 드롭 때문에 줍기를 시작하지 않고, 바로 다음 발굴로 넘어갑니다. 고르지 않은 드롭도 클릭할 때 피할 장애물(`visible`)로는 계속 셉니다.
- 드릴 중 방어로 잡은 몬스터의 드롭도, 드릴 모드에서는 `drill_item_filter`를 따릅니다(`wanted_items`가 `engine.mode`를 봅니다).
- 한계: Z는 게임이 가까운 아이템부터 줍습니다. 고른 드롭 바로 옆에 다른 드롭이 있으면 그것도 주워질 수 있습니다.

## 기록
`Engine.trace` → `drill-events.jsonl`. 드릴 클릭마다 결과가 하나씩 남습니다. `drill_done`(게이지 여부), `defer`(사유), `loot_walk`, `mode_tap`(D키 사유)입니다. 드릴 모드에서 클릭했는데 게이지 없이 대기로 돌아오면(`no_gauge`) 엔진은 완료로 셉니다. 이 경우 `helper.log`에도 남고, 개수는 `status.json`의 `drill_no_gauge_requests`에 쌓입니다. "드릴 없이 짧게 움직임" 같은 신고는 이 기록으로 줍기 이동인지, 게이지 없는 요청인지, 보류인지 구분합니다.

## 실수하기 쉬운 부분
- **고아 요청**: 방어 시작, 일시정지, 재시도는 `pending`을 지웁니다. 이때 게임은 phase 1을 계속 보고할 수 있습니다. 드릴 모드가 꺼져 있으면 즉시, 켜져 있으면 캐릭터가 1초간 멈춰 있을 때 phase 0으로 봅니다. 이 처리가 없으면 영원히 기다립니다. (`orphan_request`, 회귀 테스트 `test_resume_and_loot_regressions.py`)
- **남은 게이지 phase**: 게이지 중에 맞아서 드릴이 끊기면, 클라이언트가 phase 6 같은 값을 계속 보고할 수 있습니다(드릴 모드 꺼짐, 게이지 안 보임). `workflow.stale_gauge`가 이 상태를 0으로 봅니다. 이 처리가 없으면 엔진이 게이지 중이라고 보고 마우스를 계속 누릅니다. 드릴 모드가 꺼진 상태라 캐릭터가 커서 쪽으로 걸어가거나, 그 자리에 서서 맞기만 하고 다시 드릴하지 않습니다(2026-12-06 로그, 회귀 테스트 `StaleGaugeAfterHitTests`).
- 내구도가 0이 되면 인벤토리에서 자동 교체합니다. → [drill-swap](drill-swap.md)
- **방어 블랙리스트**: 사냥 쪽에서 포기한 몬스터는 `DrillDefense.blacklist`에 20초 동안 남습니다. 방어가 끝날 때마다 지워지면 같은 몬스터 때문에 드릴이 다시 멈춥니다.
- `DrillModeGuard`는 D키를 누른 뒤 실제로 모드가 바뀌었는지 확인합니다. D는 캐릭터의 `actor_phase`가 0/1일 때만 먹힙니다.
- 클릭은 `Mouse.allowed_click`이 포탈을 가로지르지 않는지 확인한 뒤에만 나갑니다. → [input-and-safety](input-and-safety.md)
