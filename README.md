# Trickster Helper

트릭스터 온라인(Trickster Don Cavalier) 클라이언트용 **자동 드릴 / 자동 사냥 도우미**입니다.

- 게임 메모리를 **읽기만** 하고(ReadProcessMemory), 입력은 일반 마우스·키보드 입력(SendInput)만 사용합니다. 게임 메모리 쓰기나 코드 주입은 하지 않습니다.
- 자동 드릴: 지도 전체를 순회하며 드릴하고, 게이지를 조절하고, 드롭을 줍고, 주변 몬스터를 처리한 뒤 드릴을 이어갑니다.
- 자동 사냥: 경로 기준으로 몬스터를 골라 스킬과 기본 공격으로 사냥하고, 회복약을 쓰고, 드롭을 줍습니다.

## 사용법

1. [Releases](../../releases/latest)에서 `TricksterHelper-Setup.exe`를 받아 설치합니다. 새 버전이 나오면 앱 위쪽에 **업데이트하기** 배너가 뜨고, 누르면 받아서 다시 시작합니다.
2. 처음 실행하면 매크로 데몬을 띄우기 위해 관리자 권한(UAC)을 한 번 묻습니다. 게임에 접속한 상태에서 **자동드릴** 또는 **자동사냥** 탭의 하단 버튼을 누르면 게임 창으로 전환되며 시작합니다.
3. 게임에서 **ESC**를 누르면 자동 드릴 / 사냥이 종료됩니다. 채팅(Enter), 메뉴 키, HUD 클릭은 잠시 멈춤으로 처리합니다.
4. 사냥에 쓸 스킬과 회복약 기준은 **자동사냥** 탭에서 정합니다.

## 문제 신고

**로그** 탭의 **로그 다운로드**로 받은 zip 파일을 보내 주세요(`%LOCALAPPDATA%\TricksterHelper\logs` 전체가 들어 있습니다).

## 개발

```powershell
python -m unittest discover -s tests -t tests   # 테스트
python -m ruff check src tests                  # 린트 (ruff format으로 포맷)
cd client; npm install; npm start              # 클라이언트 실행 (데몬은 자동으로 관리자 권한 실행)
```

데몬은 Python 3.14 이상, 런타임 의존성 없음. 클라이언트는 Node 22 + Electron + React(Vite)입니다. 구조, 규칙, 작업 방법은 [AGENTS.md](AGENTS.md)를 보세요.
