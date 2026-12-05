"""Launch the drill / hunt helper from a source checkout (also the exe entry)."""
import sys
from pathlib import Path

source=Path(__file__).resolve().parents[1]/'src'
if source.is_dir():sys.path.insert(0,str(source))

from trickster_helper.__main__ import run

run()
