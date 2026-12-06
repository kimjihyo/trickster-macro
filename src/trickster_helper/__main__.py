"""``python -m trickster_helper``: start the background macro daemon."""

import sys

from trickster_helper.daemon import main

if __name__ == "__main__":
    sys.exit(main())
