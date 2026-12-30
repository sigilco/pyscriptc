# SPDX-License-Identifier: Apache-2.0
"""Structured worker-pool mapping through the pyscriptc veneer."""

from pyscriptc import pool_map as pmap


def square(value: int) -> int:
    if value == 4:
        raise ValueError("bad four")
    return value * value


def shout(text: str) -> str:
    return text.upper()


def width(data: bytes) -> int:
    return len(data)


def brittle(value: int) -> int:
    if value == 2 or value == 4:
        raise ValueError("bad " + str(value))
    return value


def main() -> int:
    ints: list[int] = pmap(square, [1, 2, 3], 2)
    print("ints", ints)
    texts: list[str] = pmap(fn=shout, xs=["aa", "b", "ccc"], workers=4)
    print("texts", texts)
    widths: list[int] = pmap(width, xs=[b"x", b"yz"], workers=2)
    print("widths", widths)
    source: list[int] = []
    empty: list[int] = pmap(square, source, 3)
    print("empty", empty)
    try:
        pmap(square, [1], 0)
    except ValueError as exc:
        print("workers", str(exc))
    try:
        pmap(square, [1, 2, 3, 4, 5], 2)
    except ValueError as exc:
        print("error", str(exc))
    try:
        pmap(brittle, [1, 2, 3, 4, 5], 2)
    except ValueError as exc:
        print("first error", str(exc))
    return 0


print("exit", main())
