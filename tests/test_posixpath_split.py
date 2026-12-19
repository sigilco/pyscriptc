# SPDX-License-Identifier: Apache-2.0
"""posixpath.split/splitext/splitdrive return tuples, not lists (issue #2267).

CPython types the split family as tuple[str, str]; the lowering used to
materialize them as list[str], which diverged on `len`, iteration typing
and the repr. The halves answer as scalar runtime calls (split's halves
are exactly dirname/basename — CPython defines them as split()[0] and
split()[1]) and the tuple materializes in the lowering, the math.modf
shape. len of a fixed tuple constant-folds to the arity. The differential
probe probes/differential/posixpath_split.py pins the shapes byte-exact.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_split_family_tuples(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "posixpath_split.py"
    path = write_case(tmp_path, "split.py", probe.read_text(encoding="utf-8"))
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
