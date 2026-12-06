"""Launch the macro daemon from a source checkout (also the daemon exe entry)."""

import sys
from pathlib import Path

source = Path(__file__).resolve().parents[1] / "src"
if source.is_dir():
    sys.path.insert(0, str(source))

from trickster_helper.daemon import main  # noqa: E402

sys.exit(main())
