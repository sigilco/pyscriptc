# SPDX-License-Identifier: Apache-2.0
"""The lowering-rows validation gates (issue #2232).

The rows are the declared stdlib surface; the validator cross-checks them
against the wiring, the runtime symbols, and the probes, so a coverage
edit that misses one of the wiring points fails here with the named gate
instead of silently shipping a dead row.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "scripts" / "gen_lowering.py"


def _validate(cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GEN), "validate"],
        capture_output=True,
        text=True,
        cwd=str(cwd),
    )


def test_committed_rows_validate_clean() -> None:
    result = _validate(ROOT)
    assert result.returncode == 0, result.stderr


def test_validator_catches_a_never_emitted_symbol(tmp_path: Path) -> None:
    rows = (ROOT / "lowering" / "secrets.toml").read_text()
    assert "ps_secrets_token_hex" in rows
    broken = rows.replace("ps_secrets_token_hex", "ps_secrets_token_missing", 1)
    (tmp_path / "lowering").mkdir()
    (tmp_path / "lowering" / "secrets.toml").write_text(broken)
    result = subprocess.run(
        [sys.executable, str(GEN), "validate", str(tmp_path / "lowering")],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 1
    assert "never-emitted-symbol gate" in result.stderr
