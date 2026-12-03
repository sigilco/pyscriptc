"""Kernel functions with binding-compatible signatures.

The first-cut ctypes binding covers `int`, `float` and `bool`
parameters and `int` / `float` / `bool` / `None` returns, so the
numeric kernels a GPU service hands off export cleanly; container
shaped functions stay in the host process (see gpu_host.py).
"""


def score(value: float, weight: float) -> float:
    return value * weight - 0.5 * (value * value)


def clamp(x: float, lo: float, hi: float) -> float:
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x


def alert_level(value: float, critical: float) -> int:
    if value >= critical:
        return 2
    if value >= critical * 0.75:
        return 1
    return 0
