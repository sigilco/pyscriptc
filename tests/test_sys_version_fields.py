# SPDX-License-Identifier: Apache-2.0
"""sys.version_info's named fields lower as the target's constants.

major, minor and micro fold against the declared target's CPython (the
way the version-compare fold does), releaselevel answers 'final' and
serial 0. The differential probe probes/differential/sys_version_fields.py
pins the answers byte-exact.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_version_info_named_fields(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "vi.py",
        """
import sys


def main() -> int:
    print(sys.version_info.major, sys.version_info.minor, sys.version_info.micro)
    print(sys.version_info.releaselevel, sys.version_info.serial)
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    # The micro digit is the declared target's, which need not be the oracle
    # host's: pin it against target.json, and the stable fields against the
    # oracle.
    from pyscriptc.target import TARGET_VERSION_INFO

    lines = got.stdout.splitlines()
    assert lines[0] == f"3 14 {TARGET_VERSION_INFO[2]}"
    assert lines[1] == "final 0"
