# SPDX-License-Identifier: Apache-2.0
"""Static binding of import-only optional-dependency guards (#1337)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "app.py"
    path.write_text(text, encoding="utf-8")
    return path


def test_except_branch_module_and_from_imports_bind(tmp_path: Path) -> None:
    script = _write(
        tmp_path,
        """try:
    import pickle as codec
except ImportError:
    import json as codec

try:
    from ujson import loads
except ImportError:
    from json import loads

print(codec.dumps({'a': 1}))
decoded: dict[str, int] = loads('{\\"b\\": 2}')
print(decoded['b'])
""",
    )
    got = _run_cli("compile", str(script), "--skip-check", "--run", "-o", str(tmp_path / "app.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == '{"a": 1}\n2\n'
    assert "PS3098 (pickle)" in got.stderr
    assert "PS3098 (ujson)" in got.stderr
    assert "not a local or parameter" not in got.stderr


def test_a_closed_try_import_wins_over_the_fallback(tmp_path: Path) -> None:
    script = _write(
        tmp_path,
        """try:
    import json as codec
except ImportError:
    import csv as codec

print(codec.dumps({'a': 1}))
""",
    )
    got = _run_cli("compile", str(script), "--skip-check", "--run", "-o", str(tmp_path / "app.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == '{"a": 1}\n'
    assert "PS3098" not in got.stderr


def test_capability_flag_folds_false_for_a_missing_module(tmp_path: Path) -> None:
    script = _write(
        tmp_path,
        """try:
    import uvloop
    HAS_UVLOOP = True
except ImportError:
    HAS_UVLOOP = False

if HAS_UVLOOP:
    print('uvloop')
else:
    print('no uvloop')
""",
    )
    got = _run_cli("compile", str(script), "--skip-check", "--run", "-o", str(tmp_path / "app.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "no uvloop\n"
    assert "PS3098 (uvloop)" in got.stderr


def test_capability_flag_folds_true_for_a_closed_module(tmp_path: Path) -> None:
    script = _write(
        tmp_path,
        """try:
    import json
    HAS_JSON = True
except ImportError:
    HAS_JSON = False

if HAS_JSON:
    print('json yes')
else:
    print('json no')
""",
    )
    got = _run_cli("compile", str(script), "--skip-check", "--run", "-o", str(tmp_path / "app.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "json yes\n"
    assert "PS3098" not in got.stderr


def test_none_fallback_binding_compiles(tmp_path: Path) -> None:
    script = _write(
        tmp_path,
        """try:
    import uvloop
except ImportError:
    uvloop = None

if uvloop is None:
    print('no uvloop')
else:
    print('uvloop')
""",
    )
    got = _run_cli("compile", str(script), "--skip-check", "--run", "-o", str(tmp_path / "app.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "no uvloop\n"


def test_annotated_capability_flag_folds(tmp_path: Path) -> None:
    script = _write(
        tmp_path,
        """try:
    import uvloop
    HAS_UVLOOP: bool = True
except ImportError:
    HAS_UVLOOP: bool = False

if HAS_UVLOOP:
    print('uvloop')
else:
    print('no uvloop')
""",
    )
    got = _run_cli("compile", str(script), "--skip-check", "--run", "-o", str(tmp_path / "app.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "no uvloop\n"


def test_a_computed_except_assignment_is_not_a_probe_guard(tmp_path: Path) -> None:
    script = _write(
        tmp_path,
        """try:
    import uvloop
except ImportError:
    fallback = 'x' + 'y'

print('done')
""",
    )
    got = _run_cli("compile", str(script), "--skip-check", "--run", "-o", str(tmp_path / "app.bin"))
    assert "PS3098" not in got.stderr
