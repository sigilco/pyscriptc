# SPDX-License-Identifier: Apache-2.0
"""Large JSON object parse workload for the baseline data gate."""

from __future__ import annotations

import json


def bench(n: int) -> int:
    d: dict[str, int] = {}
    i: int = 0
    while i < n:
        d[str(i)] = i
        i = i + 1
    raw: str = json.dumps(d)
    parsed: dict[str, int] = json.loads(raw)
    return len(parsed)
