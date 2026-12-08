# SPDX-License-Identifier: Apache-2.0
"""posixpath.commonpath lowers component-wise.

The longest shared leading chain of components: the comparison never
falls bytewise (`/ab` and `/a` share only the root), and the runtime
raises CPython's ValueError for an empty sequence and mixed absolute and
relative paths. The differential probe probes/differential/os_commonpath.py
pins the shapes byte-exact.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_commonpath(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "cp.py",
        """
import os


def main() -> int:
    print(os.path.commonpath(["/usr/lib", "/usr/bin"]))
    print(repr(os.path.commonpath(["/ab", "/a"])))
    print(repr(os.path.commonpath(["a", "b"])))
    try:
        os.path.commonpath(["/a", "b"])
    except ValueError as e:
        print("VE:", e)
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
