# SPDX-License-Identifier: Apache-2.0
"""Direct bytes.join lists accept erased immutable memoryview elements."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_memoryview_join_elements_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "memoryview_join.py",
        """
def first() -> bytes:
    print("first")
    return b"ab"


def second() -> bytes:
    print("second")
    return b"cd"


def main() -> int:
    print(b".".join([memoryview(b"ab"), b"cd"]))
    print(b".".join([b"ab", memoryview(b"cd")]))
    print(b".".join([memoryview(first()), memoryview(second())]))
    print(repr(b",".join([memoryview(b"")])))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert got.stdout == "b'ab.cd'\nb'ab.cd'\nfirst\nsecond\nb'ab.cd'\nb''\n0\n"


def test_memoryview_join_wrong_source_fences() -> None:
    mod = lower_source("def probe() -> bytes:\n    return b'.'.join([memoryview('x')])\n")
    assert mod["fences"]
    assert "memoryview join elements are lowered for immutable bytes sources" in mod["fences"][0]["message"]


def test_memoryview_join_mutable_source_fences() -> None:
    mod = lower_source("def probe() -> bytes:\n    return b'.'.join([memoryview(bytearray(b'x'))])\n")
    assert mod["fences"]
    assert "memoryview join elements are lowered for immutable bytes sources" in mod["fences"][0]["message"]


def test_memoryview_join_non_list_and_stored_list_fence() -> None:
    non_list = lower_source("def probe() -> bytes:\n    return b'.'.join(memoryview(b'ab'))\n")
    stored_list = lower_source(
        "def probe() -> bytes:\n"
        "    xs: list[bytes] = [memoryview(b'ab')]\n"
        "    return b'.'.join(xs)\n"
    )
    assert non_list["fences"]
    assert stored_list["fences"]
