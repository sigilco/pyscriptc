# SPDX-License-Identifier: Apache-2.0
"""Nonzero integer refinement proofs discharge division zero checks.

The proof is phantom data: it changes which runtime helper the compiler
emits, never the value or representation the program observes. Positive,
negative and zero fallback cases keep the CPython comparison honest, and
the rebinding case pins the proof invalidation rule.
"""


def after_zero_exit(a: int, b: int) -> int:
    if b == 0:
        return -1000
    return a // b * 10 + a % b


def branch_proven(a: int, b: int) -> int:
    if b != 0:
        return a // b
    return -2000


def inverted_truth(a: int, b: int) -> int:
    if not b:
        return -3000
    return a % b


def truthy_and(a: int, b: int, c: int) -> int:
    if b and c != 0:
        return a // b + a % c
    return -4000


def reversed_zero(a: int, b: int) -> int:
    if 0 != b:
        return a // b
    return -5000


def asserted(a: int, b: int) -> int:
    assert b != 0
    return a // b + a % b


def mod_edge(a: int, b: int) -> int:
    assert b != 0
    return a % b


def rebound(a: int, b: int) -> int:
    if b != 0:
        b = 0
        try:
            return a // b
        except ZeroDivisionError:
            return -6000
    return -7000


def main() -> int:
    pairs = [(7, 3), (-7, 3), (7, -3), (-7, -3), (5, 0)]
    for a, b in pairs:
        print(after_zero_exit(a, b))
    print(branch_proven(9, 2))
    print(branch_proven(9, 0))
    print(inverted_truth(9, 4))
    print(inverted_truth(9, 0))
    print(truthy_and(20, 3, 7))
    print(truthy_and(20, 0, 7))
    print(reversed_zero(11, 5))
    print(reversed_zero(11, 0))
    print(asserted(13, 5))
    print(mod_edge(-9223372036854775807 - 1, -1))
    print(rebound(7, 3))
    print(rebound(7, 0))
    return 0


print(main())
