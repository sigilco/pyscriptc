"""Program entry: python -m keyringnative / compiled binary share it."""

from __future__ import annotations

import sys

from keyringnative import main

sys.exit(main(sys.argv))
