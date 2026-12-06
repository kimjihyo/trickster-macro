# AGENTS.md — 지도

이 파일은 목차입니다. 자세한 내용은 링크된 노트에 있고, 각 노트도 관련 노트와 코드로 다시 연결됩니다. 작업할 영역의 노트만 따라가서 읽으세요.

## 반드시 지킬 것
- 게임 메모리는 **읽기만** 합니다. 쓰기, 주입, 후킹은 하지 않습니다. 입력은 `win32/input.py`의 SendInput만 씁니다. → [input-and-safety](docs/input-and-safety.md)
- 메모리 오프셋은 분석한 클라이언트 빌드 하나에만 맞습니다. 검증 없이 바꾸지 말고, 바꿀 때는 `FakeMemory` 테스트를 함께 고칩니다. → [game-memory](docs/game-memory.md)
- 동작을 바꾸기 **전에** 회귀 테스트를 먼저 씁니다. 모든 변경 뒤에 전체 테스트와 ruff를 실행합니다. → [testing](docs/testing.md)
- 로그와 런타임 파일은 저장소에 넣지 않습니다(`%LOCALAPPDATA%\TricksterHelper\logs`). → [logging](docs/logging.md)
- `main`에 머지하면 exe가 릴리스됩니다. 작업은 `develop`에서 합니다. → [release](docs/release.md)

## 지도
| 주제 | 노트 | 코드 |
|---|---|---|
| 전체 구조, 스레드, 데이터 흐름 | [architecture](docs/architecture.md) | `src/trickster_helper/` |
| 데몬 API, Electron 클라이언트 | [architecture](docs/architecture.md#데몬과-클라이언트) | `daemon.py`, `client/` |
| 메모리 구조와 검증 | [game-memory](docs/game-memory.md) | `game/`, `win32/process.py` |
| 자동 드릴 (게이지, phase, 방어, 포탈) | [drill](docs/drill.md) | `engine.py`, `drill/`, `navigation/` |
| 자동 사냥 (대상 선택, 스킬, 설정) | [hunt](docs/hunt.md) | `hunt/` |
| 아이템 줍기 | [loot](docs/loot.md) | `loot.py` |
| 드릴 자동 교체 (인벤토리) | [drill-swap](docs/drill-swap.md) | `drill/swap.py`, `game/inventory.py`, `tools/try_drill_swap.py` |
| MCP 서버, 인벤토리 아이템 사용 | [mcp](docs/mcp.md) | `mcp_server.py`, `inventory_job.py`, `scripts/trickster_mcp.py` |
| 입력, ESC 정지, 수동 입력 감지 | [input-and-safety](docs/input-and-safety.md) | `win32/input.py`, `input_guard.py` |
| 로그와 버그 리포트 | [logging](docs/logging.md) | `logs.py`, `paths.py` |
| 테스트와 가짜 객체 | [testing](docs/testing.md) | `tests/` |
| 브랜치, CI, exe | [release](docs/release.md) | `.github/workflows/`, `scripts/` |
| 과거 조사 자료 (보관용) | [research/README](research/README.md) | `research/` |

## 자주 쓰는 명령
```powershell
python -m unittest discover -s tests -t tests
python -m ruff check src tests ; python -m ruff format src tests
python -m coverage run -m unittest discover -s tests -t tests ; python -m coverage report
```
