"""Where settings, status and logs live.

From source they stay beside the scripts (logs in ../work). In the packaged
exe ``__file__`` points into a temporary extraction folder that is deleted on
exit, so everything is kept next to the exe instead.
"""
import sys
from pathlib import Path

FROZEN=bool(getattr(sys,'frozen',False))
APP_DIR=Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
LOG_DIR=APP_DIR/'logs' if FROZEN else APP_DIR.parent/'work'
