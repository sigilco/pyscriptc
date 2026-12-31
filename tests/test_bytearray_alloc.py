# SPDX-License-Identifier: Apache-2.0
"""Bytearray exposes its implementation-specific allocation capacity."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_bytearray_alloc_invariants_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "bytearray_alloc.py",
        """
def main() -> int:
    b = bytearray()
    print(b.__alloc__() == 0)
    n = 0
    while n < 32:
        b += b"x"
        print(b.__alloc__() >= len(b))
        n += 1
    b.clear()
    print(b.__alloc__() >= len(b))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert got.stdout == "True\n" * 34 + "0\n"


def test_bytearray_alloc_shape_fences() -> None:
    mod = lower_source("def probe() -> int:\n    return bytearray(b'abc').__alloc__(1)\n")
    assert mod["fences"]
    assert "bytearray.__alloc__ expects 0 argument(s)" in mod["fences"][0]["message"]

    mod = lower_source("def probe() -> int:\n    return bytearray(b'abc').__alloc__(x=1)\n")
    assert mod["fences"]
