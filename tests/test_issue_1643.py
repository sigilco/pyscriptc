# SPDX-License-Identifier: Apache-2.0
"""A function-local import of a stdlib class lowers (issue #1643).

`from pathlib import Path` inside a function body used to compile the
body's references against a class shape the IR never declared: the
module-level synthetic install ran before the body lowered, so `%cls.Path`
was missing and zig cc rejected the assembly. The install re-runs after
the bodies now, and the function-local form compiles exactly like the
module-level one.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_function_local_class_import_lowers(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "local_import.py",
        """
def main() -> int:
    from pathlib import Path
    p = Path("readme.md")
    print(str(p), p.suffix)
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
