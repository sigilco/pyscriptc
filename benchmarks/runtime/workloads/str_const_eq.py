"""Repeated comparisons against one compile-time constant string."""


def bench(n: int) -> int:
    platform: str = "linux"
    total: int = 0
    i: int = 0
    while i < n:
        if platform == "linux":
            total = total + 1
        i = i + 1
    return total
