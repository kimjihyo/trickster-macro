# Trickster Helper

트릭스터 온라인(Trickster Don Cavalier) 클라이언트용 **자동 드릴 / 자동 사냥 도우미**입니다.

- 게임 메모리를 **읽기만** 하고(ReadProcessMemory), 입력은 일반 마우스·키보드 입력(SendInput)만 사용합니다. 게임 메모리 쓰기나 코드 주입은 하지 않습니다.
- 자동 드릴: 지도 전체를 순회하며 드릴하고, 게이지를 조절하고, 드롭을 줍고, 주변 몬스터를 처리한 뒤 드릴을 이어갑니다.
- 자동 사냥: 경로 기준으로 몬스터를 골라 스킬과 기본 공격으로 사냥하고, 회복약을 쓰고, 드롭을 줍습니다.

## 사용법

1. [Releases](../../releases/latest)에서 `TricksterHelper.exe`를 받아 실행합니다(관리자 권한 필요).
2. 게임에 접속한 상태에서 **[자동 드릴 시작]** 또는 **[자동 사냥 시작]**을 누릅니다. 게임 안의 토글 패널로도 시작하고 멈출 수 있습니다.
3. 게임에서 **ESC**를 누르면 자동 드릴 / 사냥이 종료됩니다. 채팅(Enter), 메뉴 키, HUD 클릭은 잠시 멈춤으로 처리합니다.
4. 사냥에 쓸 스킬과 회복 기준은 **[사냥 설정]**에서 정합니다.

## 문제 신고

**[로그 폴더 열기]**를 누르면 `%LOCALAPPDATA%\TricksterHelper\logs`가 열립니다. 그 안의 `helper.log`와 `status.json`(사냥 문제면 `hunt-events.jsonl`, 드릴 문제면 `drill-events.jsonl`도)을 함께 보내 주세요.

## 개발

```powershell
python -m unittest discover -s tests -t tests   # 테스트
python -m ruff check src tests                  # 린트 (ruff format으로 포맷)
scripts\start_helper.ps1                        # 소스에서 실행 (관리자 권한)
```

Python 3.14 이상이 필요하고 런타임 의존성은 없습니다. 구조, 규칙, 작업 방법은 [AGENTS.md](AGENTS.md)를 보세요.
