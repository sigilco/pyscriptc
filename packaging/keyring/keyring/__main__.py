"""Program entry: python -m keyring / compiled binary share it."""

from __future__ import annotations

import sys

from keyring import main

sys.exit(main(sys.argv))
