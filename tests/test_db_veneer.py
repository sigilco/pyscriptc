"""The db veneer end-to-end (issue #1872).

`db_query`/`db_query_one`/`db_execute` desugar into the probe-proven
composition at compile time and run as ordinary Python under CPython — the
same source, the same stdout, both worlds. The compile side runs against
the vendored sqlite adapter; the oracle side is the pinned CPython over
stdlib sqlite3.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "packaging" / "adapters" / "pyscriptc-sqlite"

ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
ZIG = shutil.which("zig") is not None

pytestmark = pytest.mark.skipif(not ZIG, reason="zig not on PATH")

PROGRAM = """
import sqlite3
from dataclasses import dataclass
from pyscriptc import db_query, db_query_one, db_execute


@dataclass
class User:
    id: int
    name: str
    score: float | None


def main() -> None:
    db: sqlite3.Connection = sqlite3.connect(":memory:")
    db_execute(db, "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, score REAL)")
    db_execute(db, "INSERT INTO users (name, score) VALUES ('ada', 1.5)")
    db_execute(db, "INSERT INTO users (name, score) VALUES ('bo', NULL)")
    users: list[User] = db_query(User, db, "SELECT id, name, score FROM users ORDER BY id")
    for u in users:
        print("row", u.id, u.name, u.score)
    one: User | None = db_query_one(User, db, "SELECT id, name, score FROM users WHERE id = 1")
    if one is not None:
        print("one", one.name)
    missing: User | None = db_query_one(User, db, "SELECT id, name, score FROM users WHERE id = 99")
    print("missing", missing is None)
    changed: int = db_execute(db, "UPDATE users SET score = 2.0 WHERE name = 'ada'")
    print("changed", changed)
    rows2: list[User] = db_query(User, db, "SELECT name, id, score FROM users WHERE id = 1")
    print("reordered", rows2[0].id, rows2[0].name, rows2[0].score)
    db.close()


main()
"""


def _manifest():
    spec = importlib.util.spec_from_file_location("sqlite_fetch_vendor", ADAPTER / "fetch_vendor.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        module.fetch()
    except OSError as exc:
        pytest.skip(f"cannot fetch the pinned sqlite amalgamation: {exc}")
    return ADAPTER / "ffi.toml"


def _oracle_bin() -> str:
    pinned = sorted((Path.home() / ".local/share/uv/python").glob("cpython-3.14.*-*/bin/python3"))
    if pinned:
        return str(pinned[-1])
    return shutil.which("python3.14") or sys.executable


def test_db_veneer_byte_matches_cpython(tmp_path: Path) -> None:
    """The same source byte-compares: compiled against the adapter, interpreted
    by the pinned CPython — stdout, stderr and the exit code."""
    case = tmp_path / "dbtest.py"
    case.write_text(PROGRAM)
    binary = tmp_path / "dbtest.bin"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(case),
            "--ffi",
            str(_manifest()),
            "--emit",
            "bin",
            "-o",
            str(binary),
            "--skip-check",
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    compiled = subprocess.run([str(binary)], capture_output=True, text=True, check=False)
    oracle = subprocess.run(
        [_oracle_bin(), str(case)],
        capture_output=True,
        text=True,
        check=False,
        env=ENV,
    )
    assert (compiled.returncode, compiled.stdout, compiled.stderr) == (
        oracle.returncode,
        oracle.stdout,
        oracle.stderr,
    )
    assert "row 1 ada 1.5" in compiled.stdout
    assert "row 2 bo None" in compiled.stdout
    assert "reordered 1 ada 2.0" in compiled.stdout


def test_db_query_one_two_rows_fences_not_at_compile(tmp_path: Path) -> None:
    """The two-rows case is a runtime ValueError in both worlds, not a compile
    fence: the compile-time contract does not know the data."""
    case = tmp_path / "dbtwo.py"
    case.write_text(
        PROGRAM.replace(
            'db_query_one(User, db, "SELECT id, name, score FROM users WHERE id = 1")',
            'db_query_one(User, db, "SELECT id, name, score FROM users")',
        ).replace('    print("missing", missing is None)\n', "")
    )
    binary = tmp_path / "dbtwo.bin"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(case),
            "--ffi",
            str(_manifest()),
            "--emit",
            "bin",
            "-o",
            str(binary),
            "--skip-check",
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    compiled = subprocess.run([str(binary)], capture_output=True, text=True, check=False)
    assert compiled.returncode != 0
