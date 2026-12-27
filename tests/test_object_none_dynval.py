# SPDX-License-Identifier: Apache-2.0
"""Optional spellings over object and Any erase to the dynamic value sum.

The tagged dynamic sum already carries None as an arm, so adding `| None` is
the same type rather than an opt_dynval wrapper. This is the JSON-loader shape
from issue #2675: dict narrowing and `in` work inside the producer, and the
consumer narrows the result with isinstance and `is None`.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run, oracle_run

ZIG = shutil.which("zig") is not None

SOURCE = """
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
"""


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_object_none_spellings_match_cpython(tmp_path: Path) -> None:
    got = compile_and_run(tmp_path, "object_none_dynval.py", SOURCE)
    want = oracle_run(tmp_path, "object_none_dynval.py", SOURCE)
    assert got == want
