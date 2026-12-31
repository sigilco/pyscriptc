# SPDX-License-Identifier: Apache-2.0
"""Explicit None strip chars lower as the omitted whitespace form."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_strip_none_chars_is_strict_native(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "strip_none.py",
        """
def receiver() -> str:
    print("receiver")
    return " abc "


def none_chars() -> None:
    print("none")
    return None


def main() -> int:
    print(repr(receiver().strip(none_chars())))
    print(repr(" \\t\\nabc \\t\\n".strip(None)))
    print(repr(" \\t\\nabc \\t\\n".lstrip(None)))
    print(repr(" \\t\\nabc \\t\\n".rstrip(None)))
    print(repr(b" \\t\\nabc \\t\\n".strip(None)))
    print(bytearray(b" \\t\\nabc \\t\\n").strip(None).hex())
    print(repr("xyabcxy".strip("xy")))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_strip_non_none_wrong_type_still_fences() -> None:
    mod = lower_source("def probe() -> str:\n    return 'abc'.strip(1)\n")
    assert mod["fences"]
    assert "call of attribute is not lowered" in mod["fences"][0]["message"]
