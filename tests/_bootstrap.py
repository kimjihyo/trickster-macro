"""Imported first by every test module: use src/ and keep logs out of %LOCALAPPDATA%."""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("TRICKSTER_HELPER_LOG_DIR", tempfile.mkdtemp(prefix="trickster-helper-test-logs-"))
