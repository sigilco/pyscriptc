# SPDX-License-Identifier: Apache-2.0
"""The affix family lowers the [start [, end]] slice bounds."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_affix_family_with_slice_bounds(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "affix_ranges.py",
        """
def main() -> int:
    print("abcabc".startswith("bc", 1), "abcabc".startswith("bc", 1, 3))
    print("abcabc".startswith("", 0, 2), "abcabc".startswith("", 4), "abcabc".startswith("", 7))
    print("abcabc".endswith("bc", 1), "abcabc".endswith("bc", 1, 4), "abcabc".endswith("", 2, 2))
    print("héllo".startswith("l", 2), "héllo".startswith("é", -4, -1), "héllo".endswith("lo", -2))
    print("héllo".endswith("l", 0, 4), "héllo".endswith("é", 1, 2), "héllo".endswith("", 5))
    print(b"abcabc".startswith(b"bc", 1), b"abcabc".startswith(b"bc", 1, 3))
    print(b"abcabc".endswith(b"bc", 1), b"abcabc".endswith(b"bc", 1, 4), b"abcabc".startswith(b"", 7))
    print(b"abc".startswith(b"bc", -2), b"abc".endswith(b"ab", 0, 2), b"abc".endswith(b"", 3))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


@needs_zig
def test_tuple_affixes_with_slice_bounds(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "tuple_affix_ranges.py",
        """
def receiver() -> str:
    print("receiver")
    return "helloworld"


def byte_receiver() -> bytes:
    print("byte receiver")
    return b"helloworld"


def affix(value: str) -> str:
    print("affix", value)
    return value


def byte_affix(value: bytes) -> bytes:
    print("byte affix", value)
    return value


def bound(value: int) -> int:
    print("bound", value)
    return value


def main() -> int:
    print(receiver().startswith((affix("zz"), affix("hellowo"), affix("lowo")), bound(3), bound(7)))
    print(receiver().endswith((affix("zz"), affix("rld")), bound(-3)))
    print(receiver().startswith((), bound(1)))
    print(byte_receiver().startswith((byte_affix(b"zz"), byte_affix(b"lowo")), bound(3), bound(7)))
    print(byte_receiver().endswith((byte_affix(b"zz"), byte_affix(b"rld")), bound(-3)))
    print(byte_receiver().endswith((), bound(1)))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
