# 브랜치, CI, exe

↑ [AGENTS](../AGENTS.md) · 관련: [testing](testing.md) · [logging](logging.md)

- 기본 브랜치는 `develop`이고 모든 작업을 여기서 합니다. `main`에 머지하면 `.github/workflows/release.yml`이 실행됩니다.
  1. `windows-latest`에서 Python 3.14로 전체 테스트를 돌립니다.
  2. PyInstaller로 `scripts/helper.pyw`를 진입점 삼아 `TricksterHelper.exe`를 만듭니다(onefile, 콘솔 없음, 관리자 권한 요청).
  3. `v<날짜>-<실행번호>` 태그로 GitHub Release에 올립니다. 최신 exe는 `releases/latest/download/TricksterHelper.exe`입니다.
- 버전은 `src/trickster_helper/__init__.py`의 `__version__`이고, 로그 첫 줄에 남습니다.
- exe로 실행할 때(`paths.FROZEN`): 설정은 exe 옆, 로그는 `%LOCALAPPDATA%`에 둡니다. → [logging](logging.md)
- 로컬 빌드:
  ```powershell
  python -m PyInstaller --onefile --windowed --uac-admin --name TricksterHelper --paths src scripts/helper.pyw
  ```
- 소스로 실행하려면 `scripts/start_helper.ps1`을 씁니다(관리자 권한, Python 경로가 스크립트에 고정돼 있음).
