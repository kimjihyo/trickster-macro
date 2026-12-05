# research/ (보관용)

↑ [AGENTS](../AGENTS.md) · 관련: [game-memory](../docs/game-memory.md) · [loot](../docs/loot.md)

메모리 구조를 분석하고 실제 게임에서 동작을 검증할 때 쓴 자료입니다. **유지보수하지 않습니다.**

- `scripts/`: 실제 게임 프로세스에 붙어서 실행하던 일회성 조사·검증 스크립트입니다. import는 새 패키지 경로로 바꿔 두었지만, 상태 파일 경로 같은 부분은 예전 `outputs/`, `work/` 구조를 가정하고 있어서 그대로는 동작하지 않을 수 있습니다. 쓰기 전에 코드를 읽어 보세요.
- `data/`: 메모리 덤프(`*.bin`), 조사 결과 JSON, 실제 플레이 로그(`loot-events.jsonl`, `drill-defense-live.jsonl` 등)입니다. 줍기나 방어 버그를 재현하는 회귀 테스트의 좌표가 여기서 나왔습니다.
- `results/`: 진단 도구(`tools/memory_check.py`)의 출력입니다.
- `백그라운드 입력 검증 기록.md`: 백그라운드 입력 검증 기록입니다.

새로 남기는 로그는 여기가 아니라 `%LOCALAPPDATA%\TricksterHelper\logs`에 쌓입니다. → [logging](../docs/logging.md)
