# SPDX-License-Identifier: Apache-2.0
"""Direct str.__contains__ calls lower through the native membership lane."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_str_contains_dunder_is_strict_native(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "contains_dunder.py",
        """
def receiver() -> str:
    print("receiver")
    return "abc\\x00def"


def needle() -> str:
    print("needle")
    return "\\x00"


def main() -> int:
    print(repr("".__contains__("")))
    print(repr("abc".__contains__("\\x00")))
    print(repr("\\x00abc".__contains__("a")))
    print(repr("asd".__contains__("asdf")))
    print(repr(receiver().__contains__(needle())))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_str_contains_dunder_bad_shapes_still_fence() -> None:
    for source, needle in (
        ("def probe() -> bool:\n    return 'abc'.__contains__(1)\n", "in on str takes str"),
        ("def probe() -> bool:\n    return 'abc'.__contains__('a', 'b')\n", "expects 1 argument"),
        ("def probe() -> bool:\n    return 'abc'.__contains__(needle='a')\n", "keyword arguments are not lowered"),
    ):
        mod = lower_source(source)
        assert mod["fences"], source
        assert needle in mod["fences"][0]["message"], source
