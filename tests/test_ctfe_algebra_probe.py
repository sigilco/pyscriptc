"""The constant-algebra differential probe (issue #1773).

`probes/differential/ctfe_constant_algebra.py` exercises constant
expressions in fold positions — arithmetic inside `abs`/`chr`/`str`/`len`
arguments, comparisons and `not` in branch conditions — and must
byte-match the pinned CPython on stdout, stderr and the exit code. The
probe is the consolidation contract: the shared evaluator's answers are
indistinguishable from the runtime computation the positions used before.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts.gen_divergence_ledger import oracle_bin
from tests.test_gates import run_cli

ROOT = Path(__file__).resolve().parents[1]

PROBE = ROOT / "probes" / "differential" / "ctfe_constant_algebra.py"


def test_probe_matches_cpython(tmp_path: Path) -> None:
    want = subprocess.run([oracle_bin(), str(PROBE)], capture_output=True, text=True, encoding="latin-1", cwd=str(ROOT))
    assert want.returncode == 0, want.stderr
    got = run_cli("compile", str(PROBE), "--run", "-o", str(tmp_path / "probe"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == want.stdout
    assert got.stderr == want.stderr


def test_enum_constants_probe_matches_cpython(tmp_path: Path) -> None:
    probe = ROOT / "probes" / "differential" / "ctfe_enum_constants.py"
    want = subprocess.run([oracle_bin(), str(probe)], capture_output=True, text=True, encoding="latin-1", cwd=str(ROOT))
    assert want.returncode == 0, want.stderr
    got = run_cli("compile", str(probe), "--run", "-o", str(tmp_path / "probe_enum"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == want.stdout
    assert got.stderr == want.stderr
