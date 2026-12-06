# 자동 사냥

↑ [AGENTS](../AGENTS.md) · 관련: [drill](drill.md) · [loot](loot.md) · [game-memory](game-memory.md)

- `hunt/hunter.py` `Hunter.tick`: 회복약 → 스킬 시전 확인 → 줍기 → 대상 선택 → 버프 → 공격 순서입니다. 드릴 방어도 같은 `Hunter`를 반경 144px로 제한해서 씁니다(`defense_radius`).
- `hunt/planner.py` `HuntPlanner.choose`: 실제 경로 길이를 기준으로 대상을 고르고, 다음 대상까지 이어지는 동선도 봅니다.
- `hunt/area.py`: 범위 스킬의 시전 지점과 몇 마리가 들어오는지, 군집 위치를 계산합니다.
- `hunt/scheduler.py` `CastScheduler`: 쿨다운을 관리하고, MP 감소나 피해로 시전을 확인하며, 실패하면 백오프합니다.
- `hunt/settings.py`: 사용자 설정(`data/trickster_hunt_settings.json`, exe는 `%LOCALAPPDATA%\TricksterHelper`)과 스킬별 정책(`policy`)입니다. 클라이언트의 자동사냥 탭에서 기본 공격, 회복약 %, 스킬 on/off만 바꿉니다(`daemon.py` `/hunt`). 나머지 항목은 설정 파일로 조정합니다.
- `hunt/control.py`: `ActionGate`(공격 동작 중 입력 막기), `MovementLatch`(같은 지점 반복 클릭 막기), 조준 보정입니다.

## 지형 (실수하기 쉬운 부분)
- **걷기**와 **공격**은 기준이 다릅니다. 이동 구간은 `line_clear`(모든 칸이 걸을 수 있어야 함)로, 공격 가능 여부는 `sight_clear`(마지막 칸은 소품이나 가장자리여도 됨)로 판정합니다. 예전에는 공격에도 `line_clear`를 써서, 걸을 수 없는 칸에 선 몬스터를 영원히 공격하지 못했습니다. 플레이 로그의 대상 포기 742건 중 715건이 이 때문이었고, 엉뚱한 움직임의 주원인이었습니다.
- 접근 목표는 `HuntPlanner.stand`입니다. 몬스터가 **보이는** 걸을 수 있는 칸만 고르기 때문에, 얇은 벽 반대편으로 돌아가지 않습니다. 이런 칸이 없는 몬스터는 대상에서 빠집니다.
- 사냥 지형도 포탈 주변을 막은 지형(`avoiding_portals`)을 씁니다. → [drill](drill.md)
- **몬스터를 지나치지 않게**: 화면 안의 이동 후보가 모두 막혀도 경로 옆 칸으로 우회합니다. 그래도 없으면 `APPROACH_GRACE`(1.5초)까지 기다렸다가 포기하고, 포기한 대상은 `APPROACH_SKIP_SECONDS`(8초) 동안만 제외합니다. 예전에는 즉시 포기하고 20초 동안 제외해서, 가까운 몬스터를 차례로 제외한 채 먼 몬스터로 걸어갔습니다. 먼 대상으로 가는 중에 경로 비용 `LOCAL_SWITCH_COST`(200px) 안이면서 현재 대상의 절반보다 가까운 몬스터가 있으면 그쪽으로 바꿉니다.
- 공격하던 대상에 접근할 수 없거나 12초 동안 피해가 없으면, 사냥 전체를 멈추지 않고 그 대상만 포기합니다(`helper.log`에 사유를 남김).
- **평타 방지**: 바닥 이동 클릭은 몬스터 영역에서 `MOVE_CLEARANCE`(12px) 이상 떨어진 곳만 씁니다. 클릭한 지점에 몬스터가 들어오면 게임은 그 몬스터를 평타로 계속 공격합니다. 도우미가 지시하지 않은 동작은 `auto_attack_seen`(동작 코드, 직전 클릭)으로 기록합니다.
- 이동, 대상 선택, 포기 기록은 `hunt-events.jsonl`에 위치와 함께 남습니다. → [logging](logging.md)

공격 대상을 클릭할 때는 `Mouse.click_tracked`로 이동하는 몬스터를 4번 다시 읽어 맞춥니다. → [input-and-safety](input-and-safety.md)
