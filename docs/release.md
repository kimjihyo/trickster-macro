# 브랜치, CI, exe

↑ [AGENTS](../AGENTS.md) · 관련: [testing](testing.md) · [logging](logging.md)

- 기본 브랜치는 `develop`이고 모든 작업을 여기서 합니다. `main`에 머지하면 `.github/workflows/release.yml`이 실행됩니다.
  1. `windows-latest`에서 Python 3.14로 전체 테스트를 돌립니다.
  2. PyInstaller로 `scripts/helper.pyw`를 진입점 삼아 `TricksterDaemon.exe`를 만듭니다(onefile, 콘솔 없음, 관리자 권한 요청). 이어서 `scripts/trickster_mcp.py`로 `TricksterMCP.exe`를 만듭니다(onefile, 콘솔, 일반 권한; stdio MCP 서버 → [mcp](mcp.md)).
  3. `client/`에서 `npm run dist`(electron-builder NSIS)로 데몬과 MCP exe를 `resources`에 품은 `TricksterHelper-Setup.exe`를 만듭니다. 그 전에 버전을 `연.(월*100+일).실행번호`(예: 2026.1206.5)로 `client/package.json`과 `__init__.py`에 찍습니다. 버전이 항상 커져야 자동 업데이트가 비교할 수 있습니다. 설치 폴더는 `%LOCALAPPDATA%\Programs\trickster-helper-client`이고, 이름은 package.json의 `name`을 따릅니다. **`name`을 바꾸면 설치 폴더가 바뀌어 등록해 둔 MCP 경로가 끊기므로 바꾸지 마세요.** 설치할 때 바탕화면과 시작 메뉴에 `TricksterHelper` 바로가기를 만듭니다. 바탕화면 바로가기 설정 `nsis.createDesktopShortcut`은 `true`가 아니라 `"always"`여야 합니다. `true`이면 one-click 설치 파일을 이미 설치된 PC에서 다시 실행할 때 기존 바로가기 상태를 그대로 두므로, 없어진 바탕화면 바로가기를 다시 만들지 않습니다(2026-12-06 제보, 재현함). `"always"`이면 Setup.exe를 직접 실행할 때 없는 바로가기를 다시 만들고, 자동 업데이트(`--updated`)에서는 사용자가 지운 바로가기를 다시 만들지 않습니다. 설정 확인: `tests/test_packaging.py`.
  4. `v<버전>` 태그로 GitHub Release에 설치 파일, `.blockmap`, `latest.yml`을 올립니다. 설치된 클라이언트는 `electron-updater`로 최신 릴리스의 `latest.yml`을 확인합니다. 시작할 때와 창이 포커스될 때(최소 5분 간격) 확인합니다(저장소가 공개라 토큰이 필요 없음). 업데이트하기를 누르면 받은 뒤 데몬을 끄고, 실행 중인 `TricksterMCP.exe`도 끈 뒤(둘 다 리소스의 exe가 잠겨 있으므로) 설치하고 다시 시작합니다. 개발 모드에서는 `TRICKSTER_FAKE_UPDATE=1`로 배너만 볼 수 있습니다. 확인하는 동안에는 배너 자리에 "업데이트 확인 중"이 뜨고, 새 버전이 없거나 실패하면 사라집니다. 확인 결과와 오류는 `logs/updater.log`에 남으므로 로그 다운로드 zip에 들어갑니다. 개발 모드 클라이언트는 데이터 폴더(`userData`-dev)를 따로 써서, 설치된 앱과 단일 실행 잠금을 공유하지 않습니다. v2026.12.05-x 이전(Tk) 버전은 업데이트 기능이 없으므로 설치 파일을 한 번 직접 받아야 합니다.
- 버전은 `src/trickster_helper/__init__.py`의 `__version__`이고, 로그 첫 줄에 남습니다.
- exe로 실행할 때(`paths.FROZEN`): 설정은 exe 옆, 로그는 `%LOCALAPPDATA%`에 둡니다. → [logging](logging.md)
- 로컬 빌드:
  ```powershell
  python -m PyInstaller --onefile --windowed --uac-admin --name TricksterDaemon --paths src --add-data "src/trickster_helper/data/map_graph.json:trickster_helper/data" scripts/helper.pyw
  python -m PyInstaller --onefile --console --name TricksterMCP --paths src --add-data "src/trickster_helper/data/monsters.json:trickster_helper/data" --add-data "src/trickster_helper/data/items.json:trickster_helper/data" --add-data "src/trickster_helper/data/monster_spawns.json:trickster_helper/data" --add-data "src/trickster_helper/data/npc_locations.json:trickster_helper/data" scripts/trickster_mcp.py
  cd client; npm install; npm run dist   # client/release/TricksterHelper-Setup.exe
  ```
- 소스로 실행하려면 `cd client; npm start`를 씁니다. 클라이언트가 데몬(`scripts/helper.pyw`)을 관리자 권한으로 띄웁니다. 데몬만 띄우려면 `scripts/start_helper.ps1`을 씁니다.
