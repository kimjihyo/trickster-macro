"""Where settings and logs live.

Settings: ``<repo>/data`` when run from source. When frozen, the daemon exe
is unpacked by the client's portable exe into a temporary folder, so
settings go to ``%LOCALAPPDATA%/TricksterHelper`` (beside the logs folder).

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


def local_app_dir():
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / "AppData" / "Local") / APP_NAME


def default_log_dir():
    override = os.environ.get("TRICKSTER_HELPER_LOG_DIR")
    if override:
        return Path(override)
    return local_app_dir() / "logs"


APP_DIR = local_app_dir() if FROZEN else Path(__file__).resolve().parents[2] / "data"


LOG_DIR = default_log_dir()
STATUS_FILE = LOG_DIR / "status.json"
