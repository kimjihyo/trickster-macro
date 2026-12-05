# 로그와 버그 리포트

↑ [AGENTS](../AGENTS.md) · 관련: [architecture](architecture.md) · [loot](loot.md) · [release](release.md)

위치는 `%LOCALAPPDATA%\TricksterHelper\logs`입니다(`paths.LOG_DIR`). 소스로 실행하든 exe로 실행하든 같고, 메인 창의 **[로그 폴더 열기]**로 바로 열 수 있습니다. 환경 변수 `TRICKSTER_HELPER_LOG_DIR`로 바꿀 수 있습니다(테스트가 이 방법을 씁니다).

| 파일 | 내용 | 기록하는 곳 |
|---|---|---|
| `helper.log` (2MB × 5개 순환) | 시작 정보(버전, OS, exe 여부), 상태 메시지, 정지 사유와 위치, 경고, 예외 traceback | `logs.setup`, `Engine.notify`/`pause`, `log.*` |
| `status.json` | 0.25초마다 덮어쓰는 엔진 상태 전체 | `Engine.status_report` → `write_status` |
| `hunt-events.jsonl` (5MB, 백업 1개) | 줍기·전투·이동 이벤트(대상 선택, 이동 클릭 지점, 캐릭터 위치) | `Hunter.record` → `append_jsonl` |
| `drill-events.jsonl` (5MB, 백업 1개) | 드릴 결정마다 한 줄: 클릭 지점, 결과(`gauge`/`no_gauge`/`crazy`), 보류 사유, D키(모드) 입력 사유, 줍기 이동, 방어 시작/종료 | `Engine.trace` |
| `drill_deaths.jsonl` | 사망 직전 HP 이벤트 | `DrillHealth` |
| `highlight.log`, `highlight_status.json` | 하이라이트 도구 | `highlight.run` |

- 버그 리포트에는 `helper.log`와 `status.json`을 받습니다. 줍기나 이동 문제라면 `hunt-events.jsonl`, 드릴 문제라면 `drill-events.jsonl`도 받습니다.
- 사용자 **설정**(사냥 설정)은 로그가 아니므로 `data/`(소스) 또는 exe 옆에 둡니다(`paths.APP_DIR`).
- 로그 쓰기에 실패해도 엔진은 멈추지 않습니다. 경고만 남깁니다.
