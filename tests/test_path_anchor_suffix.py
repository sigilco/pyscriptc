# SPDX-License-Identifier: Apache-2.0
"""Path.anchor, with_suffix and print of a Path lower.

anchor is the root of an absolute path — POSIX keeps exactly two leading
slashes — and empty for a relative one. with_suffix swaps the basename's
last suffix with CPython's ValueError messages. print of a Path answers
its str form. The differential probe probes/differential/path_anchor_suffix.py
pins the shapes byte-exact.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_path_anchor_with_suffix_and_print(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "anchor.py",
        """
from pathlib import Path


def main() -> int:
    print(repr(Path("/a/b").anchor), repr(Path("//a/b").anchor), repr(Path("rel").anchor))
    print(Path("readme.md").with_suffix(".txt"), Path("x/r.md").with_suffix(""))
    print(Path("/usr/lib/sys.py"))
    try:
        print(Path("readme.md").with_suffix("txt"))
    except ValueError as e:
        print("VE:", e)
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
