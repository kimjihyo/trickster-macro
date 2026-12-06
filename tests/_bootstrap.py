"""Imported first by every test module: use src/, keep logs and settings out of the real app."""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("TRICKSTER_HELPER_LOG_DIR", tempfile.mkdtemp(prefix="trickster-helper-test-logs-"))
# Never the app's own data/trickster_hunt_settings.json: saved filters there
# (e.g. an empty item list) silently changed what the hunt tests picked up.
os.environ["TRICKSTER_HELPER_SETTINGS"] = str(
    Path(tempfile.mkdtemp(prefix="trickster-helper-test-settings-")) / "trickster_hunt_settings.json"
)
