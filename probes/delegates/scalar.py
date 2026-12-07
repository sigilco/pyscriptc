# SPDX-License-Identifier: Apache-2.0
"""Scalar conformance corpus shared by foreign delegate targets.

The same program must byte-compare under CPython, Codon and MicroPython. It
uses the deliberately small common subset: integer arithmetic, loops, calls,
strings and print.
"""


def add(a: int, b: int) -> int:
    return a + b


def fib(n: int) -> int:
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)


total = 0
for i in range(10):
    total += i
print("delegate-scalar", add(20, 22), total, fib(8))
