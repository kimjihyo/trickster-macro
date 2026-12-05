"""Where settings and logs live.

Settings: ``<repo>/data`` when run from source, next to the exe when frozen
(PyInstaller's ``__file__`` points into a temporary folder deleted on exit).

Logs: the per-user application-data folder Windows programs normally use,
``%LOCALAPPDATA%/TricksterHelper/logs``, for source and exe alike, so users
can attach them to bug reports. ``TRICKSTER_HELPER_LOG_DIR`` overrides it
(tests point it at a temporary folder).
"""

import os
import sys
from pathlib import Path

APP_NAME = "TricksterHelper"
FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parents[2] / "data"


def default_log_dir():
    override = os.environ.get("TRICKSTER_HELPER_LOG_DIR")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / "AppData" / "Local"
    return base / APP_NAME / "logs"


LOG_DIR = default_log_dir()
STATUS_FILE = LOG_DIR / "status.json"
