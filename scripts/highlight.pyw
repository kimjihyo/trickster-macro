"""Launch the item-detector highlight overlay from a source checkout."""
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))

from trickster_helper.highlight import run

run()
