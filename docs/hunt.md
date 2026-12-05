# 자동 사냥

↑ [AGENTS](../AGENTS.md) · 관련: [drill](drill.md) · [loot](loot.md) · [game-memory](game-memory.md)

- `hunt/hunter.py` `Hunter.tick`: 회복약 → 스킬 시전 확인 → 줍기 → 대상 선택 → 버프 → 공격 순서입니다. 드릴 방어도 같은 `Hunter`를 반경 144px로 제한해서 씁니다(`defense_radius`).
- `hunt/planner.py` `HuntPlanner.choose`: 실제 경로 길이를 기준으로 대상을 고르고, 다음 대상까지 이어지는 동선도 봅니다.
- `hunt/area.py`: 범위 스킬의 시전 지점과 몇 마리가 들어오는지, 군집 위치를 계산합니다.
- `hunt/scheduler.py` `CastScheduler`: 쿨다운을 관리하고, MP 감소나 피해로 시전을 확인하며, 실패하면 백오프합니다.
- `hunt/settings.py`: 사용자 설정(`data/trickster_hunt_settings.json`, exe는 exe 옆)과 스킬별 정책(`policy`)입니다. 설정 창은 `ui/hunt_editor.py`입니다.
- `hunt/control.py`: `ActionGate`(공격 동작 중 입력 막기), `MovementLatch`(같은 지점 반복 클릭 막기), 조준 보정입니다.

공격 대상을 클릭할 때는 `Mouse.click_tracked`로 이동하는 몬스터를 4번 다시 읽어 맞춥니다. → [input-and-safety](input-and-safety.md)
