# SPDX-License-Identifier: Apache-2.0
"""The walrus binding (language-feature parity).

The committed differential probe `probes/differential/walrus_binding.py`
pins the byte-exact oracle parity across the shapes; these tests cover
the binding semantics and the rebind fence directly.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run

pytestmark = pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain required")


def test_walrus_binds_inside_the_if_body(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "wif.py",
        "data: str = 'hello'\nif (n := len(data)) > 3:\n    print('big', n)\nprint('after', n)\n",
    )
    assert got[0] == b"big 5\nafter 5\n"
    assert got[2] == 0


def test_walrus_binds_in_expression_position(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "wexpr.py",
        "data: str = 'hello'\nm: int = (k := len(data) + 1)\nprint(k, m)\n",
    )
    assert got[0] == b"6 6\n"
    assert got[2] == 0


def test_walrus_binds_across_a_while_test(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "wwhile.py",
        "count: int = 0\nwhile (count := count + 1) < 3:\n    print('loop', count)\nprint('done', count)\n",
    )
    assert got[0] == b"loop 1\nloop 2\ndone 3\n"
    assert got[2] == 0


def test_walrus_rebind_of_the_same_type(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "wrebind.py",
        "n: int = 10\nif (n := 7) > 3:\n    print(n)\n",
    )
    assert got[0] == b"7\n"
    assert got[2] == 0


def test_walrus_type_mismatch_fences(tmp_path: Path) -> None:
    import subprocess
    import sys

    from tests.test_gates import write_case

    path = write_case(tmp_path, "wbad.py", "n: int = 10\nif (n := 'x') != '':\n    print(n)\n")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(tmp_path / "wbad.bin"),
        ],
        capture_output=True,
    )
    # `--skip-check` bypasses the checker preflight, so the lowering's own
    # rebind fence is what rejects the mistyped walrus value.
    assert proc.returncode != 0
    assert b"PS1003" in proc.stderr
