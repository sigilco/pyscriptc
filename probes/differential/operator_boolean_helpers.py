# SPDX-License-Identifier: Apache-2.0
"""operator boolean, identity and membership aliases follow CPython evaluation order."""

import operator

events: list[str] = []


def seq() -> list[int]:
    events.append("seq")
    return [1]


def needle() -> int:
    events.append("needle")
    return 1


def probe_main() -> None:
    print(operator.not_(1), operator.not_(0), operator.truth(0), operator.truth(1))
    print(operator.is_(True, True), operator.is_(True, False))
    print(operator.is_not(True, True), operator.is_not(True, False))
    empty: list[int] = []
    full: list[int] = [1]
    print(operator.contains(empty, 1), operator.contains(full, 1))
    print(operator.contains([], 1), operator.contains([1], 1))
    print(operator.contains(seq(), needle()), events)


probe_main()
