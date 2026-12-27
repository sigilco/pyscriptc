# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: UP007, UP045
"""object-or-None annotations erase to the dynamic value sum.

`object` already includes None in CPython's type lattice, so `object | None`,
`Optional[object]` and the `Any` spellings all name the same tagged sum. The
sum's isinstance and membership narrowing then applies without an opt_dynval
wrapper, and a bare or explicit None return boxes into the sum's None arm.
"""

from typing import Any, Optional, Union


def field(o: object, name: str) -> object | None:
    if isinstance(o, dict):
        if name in o:
            return o[name]
    return None


def identity(o: object | None) -> object | None:
    return o


def optional_object(o: Optional[object]) -> Optional[object]:
    return o


def union_object(o: Union[object, None]) -> Union[object, None]:
    return o


def pipe_any(o: Any | None) -> Any | None:
    return o


def optional_any(o: Optional[Any]) -> Optional[Any]:
    return o


def explicit_missing() -> object:
    return None


def bare_missing() -> object:
    return


def widen(v: object) -> object:
    x = None
    x = v
    return x


def side_effect() -> None:
    print("side")


def choose(flag: bool, v: object) -> object:
    picked = v if flag else side_effect()
    return picked


d: dict[str, object] = {"x": 3, "xs": [1, 2]}
x = field(d, "x")
if isinstance(x, int):
    print("x", x + 1)
xs = field(d, "xs")
if isinstance(xs, list):
    print("xs", len(xs))
print("absent", field(d, "absent") is None)
print("identity", identity(None) is None, identity(2))
print("optional", optional_object(None) is None, optional_object("x"))
print("union", union_object(None) is None, union_object(1.5))
print("any", pipe_any(None) is None, optional_any(False), optional_any([1]))
print("missing", explicit_missing() is None, bare_missing() is None)
print("widen", widen(3), widen(None) is None)
chosen = choose(True, 3)
print("choose-true", chosen)
chosen = choose(False, 3)
print("choose-false", chosen is None)
effect: object = side_effect()
print("effect", effect is None)
