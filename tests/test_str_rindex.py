# SPDX-License-Identifier: Apache-2.0
"""str.rindex and bytes.rindex lower through the reverse scan.

rindex is the raising sibling of rfind: same scan from the end, a
ValueError where rfind answers -1. The str form answers the code-point
index of the byte-offset hit, and both raise messages are CPython's exact
words. The differential probe probes/differential/str_rindex.py pins the
scan byte-exact.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_rindex_scans_from_the_end_and_raises(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "rindex.py",
        """
def main() -> int:
    s: str = "abcabc"
    print(s.rindex("b"), s.rindex("a"), s.rindex(""))
    print("héllo".rindex("é"))
    print(b"abab".rindex(b"b"), b"ab".rindex(b""))
    try:
        s.rindex("x")
    except ValueError as e:
        print("str:", e)
    try:
        b"ab".rindex(b"x")
    except ValueError as e:
        print("bytes:", e)
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
