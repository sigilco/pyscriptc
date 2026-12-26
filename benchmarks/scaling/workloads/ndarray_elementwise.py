# SPDX-License-Identifier: Apache-2.0
"""Array-heavy workload for the optimization-regime spike."""

import pyscriptc_ndarray as np


def run() -> float:
    a: np.ndarray = np.arange(0.0, 1000000.0, 1.0)
    b: np.ndarray = a * 1.5
    c: np.ndarray = b + a
    total: float = 0.0
    i: int = 0
    while i < 10:
        d: np.ndarray = c * 1.0000001
        total = total + d.sum()
        c = d
        i = i + 1
    return total
