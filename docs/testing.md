# 테스트

↑ [AGENTS](../AGENTS.md) · 관련: [game-memory](game-memory.md) · [input-and-safety](input-and-safety.md) · [release](release.md)

```powershell
python -m unittest discover -s tests -t tests       # 전부 (CI와 같음)
python -m unittest discover -s tests -t tests -k loot
python -m coverage run -m unittest discover -s tests -t tests ; python -m coverage report
cd client ; npm test                                # 클라이언트 순수 로직 (node --test, client/test/*.test.js)
```

- 모든 테스트 모듈은 맨 앞에서 `import _bootstrap`을 합니다. `src/`를 경로에 넣고, 로그를 임시 폴더로 보냅니다. 새 테스트 파일도 똑같이 하세요.
- 게임 없이 돌아갑니다. 쓰는 가짜 객체:
  - `test_memory_parsers.FakeMemory`: 바이트 단위 가짜 주소 공간. 메모리 파서 테스트용 → [game-memory](game-memory.md)
  - `test_drill_flow.DrillFlow.make()`: 가짜 Mouse, Game, Terrain을 붙인 `Engine`. `tick(e, now)`로 시간을 진행
  - `test_runtime_smoke`: Win32 함수 패치, `Engine.run` 한 바퀴
  - `test_daemon`: 실제 HTTP 서버(포트 0)에 가짜 엔진을 붙여 인증, 명령, SSE, 사냥 설정을 확인
- 실제 로그에서 찾은 버그는 그 로그의 좌표를 그대로 써서 회귀 테스트로 만듭니다(예: `test_resume_and_loot_regressions.py`).
- 큰 변경 전에는 커버리지를 확인하고, 빠진 부분을 먼저 특성화 테스트로 고정합니다. 포맷만 바꿀 때는 AST가 같은지 비교하는 방법도 씁니다.
- 실제 게임으로 확인하는 일회성 스크립트는 `research/scripts/`에 있습니다(보관용).
