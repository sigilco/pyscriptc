# SPDX-License-Identifier: Apache-2.0
"""dict[str, Any] and list[Any] box into the dynamic value sum (#2540).

Heterogeneous writes, unproven reads, annotation-narrowed reads, the
pass-through into a dynval parameter and arithmetic over the elements all
compile native and behave exactly like the oracle.
"""

from typing import Any


def show(d: Any) -> None:
    print(d)


def main() -> int:
    d: dict[str, Any] = {}
    d["a"] = 1
    d["b"] = "xy"
    d["c"] = 2.5
    x: Any = d["a"]
    print(x)
    n: int = d["a"]
    print(n + 1)
    s: str = d["b"]
    print(s.upper())
    show(d)
    xs: list[Any] = [1, "two", 3.5]
    total = 0
    for it in xs:
        if isinstance(it, int):
            total = total + it
    print(total)
    first: Any = xs[0]
    print(first)
    xs.append(True)
    print(len(xs))
    return 0


main()
