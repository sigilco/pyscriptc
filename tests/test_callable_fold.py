# SPDX-License-Identifier: Apache-2.0
"""callable(x) folds statically: the subset's types are closed, so the
answer is the type's own fact - a func value or a class with a visible
__call__ is callable, everything else is not; dynval's closed sum
carries no callable arm. Island objects stay the honest fence."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run, oracle_run

ZIG = shutil.which("zig") is not None

PROBES = {
    "static_fold_surface": (
        """
def helper() -> int:
    return 1

class Callable2:
    def __call__(self) -> int:
        return 2

class Plain:
    pass

def main() -> None:
    print(callable(helper))
    inst = Callable2()
    print(callable(inst))
    p = Plain()
    print(callable(p))
    print(callable(42))
    print(callable("s"))
    xs: list[int] = [1]
    print(callable(xs))
    d: dict[str, int] = {}
    print(callable(d))
    print(callable(None))

main()
"""
    ),
}


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
@pytest.mark.parametrize("name", sorted(PROBES))
def test_callable_fold(tmp_path: Path, name: str) -> None:
    stdout, stderr, code = compile_and_run(tmp_path, name + ".py", PROBES[name])
    want_out, want_err, want_code = oracle_run(tmp_path, name + ".py", PROBES[name])
    assert (stdout, stderr, code) == (want_out, want_err, want_code)
