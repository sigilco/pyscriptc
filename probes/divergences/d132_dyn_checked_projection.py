# SPDX-License-Identifier: Apache-2.0
from typing import Any


def read(d: dict[str, Any]) -> Any:
    return d["a"]


def main() -> int:
    d: dict[str, Any] = {}
    d["a"] = "xy"
    x: int = read(d)
    print(x)
    return 0


main()
