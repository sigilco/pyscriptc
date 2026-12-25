"""Interpolating dynamic values in f-strings (issue #2540 follow-up).

`Any`-container elements erase to the tagged dynamic value, and the
plain field stringifies eagerly: str form for the bare field and `!s`,
repr form for `!r`/`!a` and the `{x=}` debug spelling. A format spec
keeps its fence - per-arm numeric formatting is the dynamic-dispatch
feature, not this.
"""

from typing import Any


def main() -> int:
    d: dict[str, Any] = {}
    d["n"] = 42
    d["f"] = 2.5
    d["s"] = "hi"
    d["b"] = True
    d["l"] = [1, "a", 2.5]
    d["d"] = {"k": 7}
    d["z"] = None
    n: Any = d["n"]
    s: Any = d["s"]
    l: Any = d["l"]
    dd: Any = d["d"]
    z: Any = d["z"]
    print(f"n={n} f={d['f']} b={d['b']}")
    print(f"s={s} l={l} d={dd} z={z}")
    print(f"r:{n!r} {s!r} {l!r} {z!r}")
    print(f"s:{n!s} {s!s}")
    print(f"a:{s!a}")
    print(f"{n=} {s=} {z=}")
    print(f"pre {n} mid {s!r} post")
    x: Any = 17
    print(f"{x} {x!r} {x!s}")
    return 0


main()
