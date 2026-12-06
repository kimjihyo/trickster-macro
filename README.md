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

설치하면 바탕화면과 시작 메뉴에 **TricksterHelper** 바로가기가 생깁니다.

## Claude Code · Codex에서 쓰기 (MCP)

설치 파일에는 MCP 서버(`TricksterMCP.exe`)가 들어 있습니다. 한 번 등록해 두면 Claude Code나 Codex에서 말로 조작할 수 있습니다.

> 자동사냥 시작해줘 · 자동드릴 시작해줘 · 멈춰 · 지금 상태 알려줘 · 인벤토리에서 500 겔더 쿠폰 3개 먹어줘 · 기타 탭에 뭐 있어?

MCP 서버는 실행 중인 TricksterHelper 앱에 요청을 전달할 뿐입니다. 그래서 **앱을 켜고 게임에 연결된 상태**여야 합니다(관리자 권한이 필요 없습니다). 아이템을 쓰거나 사냥을 시작하면 게임 창이 앞으로 나옵니다. 그동안 직접 클릭하거나 ESC를 누르면 하던 작업을 멈춥니다.

**Claude Code** (PowerShell, 모든 폴더에서 쓰도록 `--scope user`):
```powershell
claude mcp add trickster --scope user -- "$env:LOCALAPPDATA\Programs\trickster-helper-client\resources\TricksterMCP.exe"
```
등록됐는지는 `claude mcp list`나, Claude Code 안에서 `/mcp`로 확인합니다.

**Codex**: `%USERPROFILE%\.codex\config.toml`에 다음을 추가합니다. `<사용자>`는 Windows 사용자 폴더 이름으로 바꿉니다.
```toml
[mcp_servers.trickster]
command = 'C:\Users\<사용자>\AppData\Local\Programs\trickster-helper-client\resources\TricksterMCP.exe'
```

**업데이트할 때**: 설치 경로가 바뀌지 않으므로 다시 등록할 필요가 없습니다. 앱은 업데이트를 설치하기 직전에 실행 중인 MCP 서버를 끕니다. 업데이트가 끝나면 Claude Code에서는 `/mcp`로 다시 연결하거나 새 세션을 열고, Codex는 세션을 다시 시작하세요.

쓸 수 있는 도구는 `status`, `map_info`(지금 맵의 NPC와 포탈), `go_to_map`·`go_to_npc`(포탈로 걸어서 이동), `find_monster`·`find_npc`(몬스터 출현 맵, NPC가 있는 맵), `filters`·`set_filters`(사냥/드릴의 몬스터·아이템 필터), `start_hunt`, `start_drill`, `stop`, `list_items`, `use_item`입니다. 자세한 내용은 [docs/mcp.md](docs/mcp.md)에 있습니다.

## 문제 신고

**로그** 탭의 **로그 다운로드**로 받은 zip 파일을 보내 주세요(`%LOCALAPPDATA%\TricksterHelper\logs` 전체가 들어 있습니다).

## 개발

```powershell
python -m unittest discover -s tests -t tests   # 테스트
python -m ruff check src tests                  # 린트 (ruff format으로 포맷)
cd client; npm install; npm start              # 클라이언트 실행 (데몬은 자동으로 관리자 권한 실행)
```

데몬은 Python 3.14 이상, 런타임 의존성 없음. 클라이언트는 Node 22 + Electron + React(Vite)입니다. 구조, 규칙, 작업 방법은 [AGENTS.md](AGENTS.md)를 보세요.
