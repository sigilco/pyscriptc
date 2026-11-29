# SPDX-License-Identifier: Apache-2.0
"""Sweep cache temp leftovers a killed compile left behind (issue #1431).

Every pyscriptc cache writes entries to a temp path and renames them into
place, and unlinks the temp on a clean failure — but a compile killed by a
signal or an OOM never reaches either, so its temp file stays in the cache
dir forever. A temp file is never a valid cache entry, so the sweep deletes
the leftovers, keeping only files young enough to belong to a compile that
may still be running (an active writer keeps the mtime fresh, so nothing
live is ever removed; the killed process's file stops moving and ages out
on a later open).

`rtcache` owns the shared helper; the infer/dep-IR/run caches reuse it over
their own dirs when they open a write path.
"""

from __future__ import annotations

import time
from pathlib import Path

# A temp file older than this belongs to no live compile: a writer touches
# the mtime while it works, so a killed process's leftover ages out minutes
# after the kill.
STALE_TEMP_AGE_S = 600.0


def sweep_stale_temps(root: Path, suffix: str, now: float | None = None) -> int:
    """Delete temp files named `*{suffix}` under `root` older than STALE_TEMP_AGE_S.

    Best effort: an unreadable dir sweeps nothing and a file another process
    removes first unlinks as `missing_ok`. Returns the number of files removed.
    """
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    if now is None:
        now = time.time()
    removed = 0
    for entry in entries:
        if not entry.name.endswith(suffix):
            continue
        try:
            if now - entry.stat().st_mtime < STALE_TEMP_AGE_S:
                continue
            entry.unlink()
        except OSError:
            continue
        removed += 1
    return removed
