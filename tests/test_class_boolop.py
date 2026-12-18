# SPDX-License-Identifier: Apache-2.0
"""and/or joins over class instances: the deciding operand keeps its own
value the way CPython answers it, the truthiness rides the same dispatch
conditions already use - __bool__, then __len__, then default-true.
Mixed-type joins in value position keep the honest E3c fence."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run, oracle_run

ZIG = shutil.which("zig") is not None

PROBES = {
    "dunder_bool_joins": (
        """
class Box:
    def __init__(self, v: int) -> None:
        self.v = v

    def __bool__(self) -> bool:
        return self.v != 0

def main() -> None:
    a = Box(1)
    b = Box(2)
    z = Box(0)
    x: Box = a or b
    print(x.v)
    y: Box = z or b
    print(y.v)
    w: Box = a and b
    print(w.v)
    n: Box = z and a
    print(n.v)
    if a and b:
        print("cond-chain")

main()
"""
    ),
    "len_and_default_truthiness": (
        """
class Plain:
    def __init__(self, v: int) -> None:
        self.v = v

class Sized:
    def __init__(self, n: int) -> None:
        self.n = n

    def __len__(self) -> int:
        return self.n

def main() -> None:
    p1 = Plain(1)
    p2 = Plain(2)
    x: Plain = p1 or p2
    print(x.v)
    s0 = Sized(0)
    s2 = Sized(2)
    y: Sized = s0 or s2
    print(y.n)
    z: Sized = s2 or s0
    print(z.n)
    w: Sized = s2 and s0
    print(w.n)
    if s0:
        print("s0 truthy")
    else:
        print("s0 falsy")
    if p1:
        print("p1 truthy")

main()
"""
    ),
}


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
@pytest.mark.parametrize("name", sorted(PROBES))
def test_class_boolop(tmp_path: Path, name: str) -> None:
    stdout, stderr, code = compile_and_run(tmp_path, name + ".py", PROBES[name])
    want_out, want_err, want_code = oracle_run(tmp_path, name + ".py", PROBES[name])
    assert (stdout, stderr, code) == (want_out, want_err, want_code)
