# SPDX-License-Identifier: Apache-2.0
"""strip, lstrip and rstrip take the optional chars argument.

The chars argument is a set of code points, not an affix: the str scan
decodes the edge code point and tests membership in the set, the bytes
scan tests byte membership. The differential probe
probes/differential/str_strip_chars.py pins the scans byte-exact,
including unicode chars sets and the empty set.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_strip_chars_is_a_set_scan(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "stripc.py",
        """
def main() -> int:
    print(repr("xyabxy".strip("xy")))
    print(repr("éabé".strip("é")))
    print(repr("abc".strip("")))
    print(repr("abc".lstrip("ca")), repr("abc".rstrip("ca")))
    print(repr(b"xabx".strip(b"x")), repr(b"abc".lstrip(b"ca")))
    print(repr("aaa".replace("a", "b", 2)), repr("abc".replace("", "x", 2)))
    print(repr(b"aaa".replace(b"a", b"b", 1)))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
