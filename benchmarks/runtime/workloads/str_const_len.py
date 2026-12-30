"""Repeated length reads of one compile-time constant string."""


def bench(n: int) -> int:
    version: str = "abcdefghijklmnopqrstuvwxyz"
    total: int = 0
    i: int = 0
    while i < n:
        total = total + len(version)
        i = i + 1
    return total
