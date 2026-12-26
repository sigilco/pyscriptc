# SPDX-License-Identifier: Apache-2.0
# Issue #2540: values in Any containers are tagged dynamic cells. Mixed
# writes, dynamic-position boxing and typed read projections stay byte-exact.
from typing import Any


def main() -> int:
    d: dict[str, Any] = {}
    d["a"] = 1
    d["b"] = "xy"
    x: Any = d
    print(x)
    v: int = d["a"]
    print(v)

    xs: list[Any] = []
    xs.append(2)
    xs.append("z")
    y: Any = xs
    print(y)
    w: str = xs[1]
    print(w)
    return 0


print(main())
