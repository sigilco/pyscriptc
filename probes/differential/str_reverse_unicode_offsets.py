# SPDX-License-Identifier: Apache-2.0
"""Reverse unicode indexing and slicing use the bidirectional offset memo.

The mixed-width string exercises one-, two- and four-byte code points in
both negative-index and descending positive-index forms. The checksum also
alternates forward and backward random-access walks so the memo cannot win
by handling only one direction.
"""


def run() -> int:
    s: str = "aé😀b"
    total: int = 0
    for k in range(4):
        j: int = 3 - k
        total += ord(s[j])
        if s[j : j + 1] == s[j]:
            total += 1
    print(s[-1], s[-2], s[-3], s[-4])
    print(s[2:], s[1:3], s[-3:-1], s[::-1])

    u: str = "aé😀b€𐍈c" * 20
    n: int = len(u)
    x: int = 1
    for k in range(160):
        x = (x * 1103515245 + 12345) % n
        if k % 2 == 0:
            total = (total + ord(u[x])) % 1000003
        else:
            total = (total + ord(u[x - n])) % 1000003
    return total


print(run())
