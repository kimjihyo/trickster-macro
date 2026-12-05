"""Where settings, status and logs live.

From source everything stays in ``<repo>/data`` (logs in ``data/logs``). In the
packaged exe ``__file__`` points into a temporary extraction folder that is
deleted on exit, so files are kept next to the exe instead.
"""

import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parents[2] / "data"
LOG_DIR = APP_DIR / "logs"
