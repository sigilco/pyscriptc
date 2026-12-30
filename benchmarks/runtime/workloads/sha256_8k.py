# SPDX-License-Identifier: Apache-2.0
"""Large-block SHA-256 workload for the baseline data gate."""

from __future__ import annotations

import hashlib


def bench(n: int) -> int:
    data: bytes = b"x" * (n * 64)
    total: int = 0
    round_index: int = 0
    while round_index < 8:
        digest: str = hashlib.sha256(data).hexdigest()
        total = total + len(digest)
        round_index = round_index + 1
    return total
