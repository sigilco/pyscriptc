# SPDX-License-Identifier: Apache-2.0
"""Slice bounds run after the object they select from.

The prints make the evaluation order observable across str, bytes, list and
bytearray slices. A stepped slice also proves the step runs after the stop
bound without running any operand twice.
"""


def mark(n: int) -> int:
    print("mark", n)
    return n


def slice_text() -> str:
    print("text")
    return "abcdef"


def slice_blob() -> bytes:
    print("blob")
    return b"abcdef"


def slice_items() -> list[int]:
    print("items")
    return [10, 20, 30, 40]


def slice_buffer() -> bytearray:
    print("buffer")
    return bytearray(b"abcdef")


def run() -> int:
    total = 0
    if slice_text()[mark(1) : mark(4)] == "bcd":
        total += 1
    if slice_blob()[mark(1) : mark(3)] == b"bc":
        total += 2
    items: list[int] = slice_items()[mark(1) : mark(3)]
    total += len(items) * 10 + items[0]
    buf: bytearray = slice_buffer()[mark(2) : mark(4)]
    total += len(buf) * 100 + buf[0]
    stepped: str = slice_text()[mark(0) : mark(6) : mark(2)]
    print("stepped", stepped, len(stepped))
    return total


print(run())
