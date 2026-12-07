# SPDX-License-Identifier: Apache-2.0
"""str.isidentifier answers from the generated XID range tables.

The tables are derived mechanically from the host CPython's answers: the
start set is XID_Start plus the underscore, the continue set
XID_Continue, both compressed into sorted ranges the runtime
binary-searches. The differential probe probes/differential/str_isidentifier.py
pins the scan byte-exact, including the identifier-ish characters that
fall outside the letter categories.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_isidentifier_matches_the_xid_scan(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "ident.py",
        """
def main() -> int:
    print("abc".isidentifier(), "_ab".isidentifier(), "1a".isidentifier())
    print("".isidentifier(), "a b".isidentifier(), "é".isidentifier())
    print("℘".isidentifier(), "ª".isidentifier(), "²".isidentifier(), "a²".isidentifier())
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
