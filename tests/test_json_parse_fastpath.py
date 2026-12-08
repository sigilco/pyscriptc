# SPDX-License-Identifier: Apache-2.0
"""The json parser's scan fast path preserves byte-exact parse behavior.

The string scan fast path copies escape-free spans in one memcpy and the
float literals parse through a stack buffer; both must answer the same
bytes as the grow-byte walk and the heap copy they replaced. The committed
differential probe `probes/differential/json_parse_fastpath.py` pins the
parity against the oracle.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ROOT
from tests.test_runtime_divergences import compile_and_run

ZIG = shutil.which("zig") is not None
PROBE = ROOT / "probes" / "differential" / "json_parse_fastpath.py"


def _oracle() -> str:
    pinned = Path.home() / ".local/share/uv/python"
    candidates = sorted(pinned.glob("cpython-3.14.*-*/bin/python3"))
    if candidates:
        return str(candidates[-1])
    return sys.executable


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    source = PROBE.read_text(encoding="utf-8")
    path = tmp_path / "probe.py"
    path.write_text(source, encoding="utf-8")
    got = compile_and_run(tmp_path, "probe.py", source)
    want = subprocess.run(
        [_oracle(), str(path)],
        capture_output=True,
        timeout=120,
        cwd=tmp_path,
    )
    assert got == (want.stdout, want.stderr, want.returncode)
