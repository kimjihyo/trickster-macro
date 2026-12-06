"""Entry point for the TricksterHelper MCP server (stdio).

From source:  python scripts/trickster_mcp.py
Packaged:     TricksterMCP.exe (console, no admin rights; see release.yml)
"""

import sys
from pathlib import Path

source = Path(__file__).resolve().parents[1] / "src"
if source.is_dir():
    sys.path.insert(0, str(source))

from trickster_helper.mcp_server import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
