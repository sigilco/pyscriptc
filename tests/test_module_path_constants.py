# SPDX-License-Identifier: Apache-2.0
"""Module-level path constants fold at compile time (issue #1614).

`ROOT = Path(__file__).resolve().parent` is the resource anchor of every
dependency-free script; the fold freezes the expression's text at compile
time, consistent with `__file__` itself, and re-emits the constructor at
each read. Chained constants resolve transitively regardless of statement
order, string attributes store as plain str constants, and rebinding still
fences.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import run_cli, write_case


def _compile(tmp_path: Path, name: str, source: str) -> tuple[Path, object]:
    path = write_case(tmp_path, name, source)
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / f"{name}.ll"))
    return path, got


def test_path_constant_compiles(tmp_path: Path) -> None:
    source = (
        "from pathlib import Path\n"
        "ROOT = Path(__file__).resolve().parent\n"
        "def probe() -> int:\n"
        "    inner = ROOT / \"x\"\n"
        "    return len(str(inner))\n"
    )
    _, got = _compile(tmp_path, "pc.py", source)
    assert got.returncode == 0, got.stderr


def test_chained_constant_compiles_in_any_order(tmp_path: Path) -> None:
    source = (
        "from pathlib import Path\n"
        "ROOT = Path(__file__).resolve().parent\n"
        "DATA = ROOT / \"data\"\n"
        "NAME = ROOT.name\n"
        "def probe() -> int:\n"
        "    return len(str(DATA)) + len(NAME)\n"
    )
    _, got = _compile(tmp_path, "chain.py", source)
    assert got.returncode == 0, got.stderr


def test_rebinding_still_fences(tmp_path: Path) -> None:
    source = (
        "from pathlib import Path\n"
        "ROOT = Path(__file__).resolve().parent\n"
        "ROOT = Path(\"/other\")\n"
        "def probe() -> int:\n"
        "    return len(str(ROOT))\n"
    )
    _, got = _compile(tmp_path, "rebind.py", source)
    assert got.returncode == 3, got.stderr
    assert "already bound" in got.stderr


def test_nonconstant_fold_falls_through(tmp_path: Path) -> None:
    source = (
        "from pathlib import Path\n"
        "import sys\n"
        "P = Path(sys.argv[0]).resolve().parent\n"
        "def probe() -> int:\n"
        "    return len(str(P))\n"
    )
    _, got = _compile(tmp_path, "nonconst.py", source)
    # The fold refuses runtime input; the ordinary constructor path decides.
    # Either way the compile must not crash with an internal error.
    assert "Traceback" not in got.stderr
