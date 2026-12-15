#!/bin/sh
cd "$(dirname "$0")"
PYSC=${PYSC:-$HOME/repos/pyscriptc/.venv/bin/python}
$PYSC -m pyscriptc compile app --program --skip-check --emit bin -o /tmp/ptylib-bin 2>&1
