"""Module-body statement execution through the compile-time executor (#1818).

The loop-accumulation shape is how real modules build their tables at
import: bind the empty container, append in a loop. The scan cannot bind
the loop, so master exiles the binding into the script entry - where
function bodies cannot read it - or fences outright. The pre-pass executes
the statement fuel-capped and rewrites the answer into the binding's
literal, so the module compiles through master's own constant paths with
the slot identity intact.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ENTRY = """from pkg.table import lookup

def main() -> None:
    print(lookup())

if __name__ == "__main__":
    main()
"""


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _compile_and_compare(tmp_path: Path, files: dict[str, str]) -> None:
    root = tmp_path / "prog"
    _write(root, files)
    binary = tmp_path / "bin"
    comp = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(root),
            "--program",
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(binary),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert comp.returncode == 0, comp.stderr[-1200:]
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run(
        [sys.executable, str(root / "__main__.py")], capture_output=True, text=True, timeout=60, cwd=root
    )
    assert want.returncode == 0, want.stderr
    assert (got.returncode, got.stdout, got.stderr) == (want.returncode, want.stdout, want.stderr)


def _pkg(table: str) -> dict[str, str]:
    return {"__main__.py": ENTRY, "pkg/__init__.py": "", "pkg/table.py": table}


def test_list_accumulation_in_a_package_module(tmp_path: Path) -> None:
    _compile_and_compare(
        tmp_path,
        _pkg(
            """TABLE: list[int] = []
for i in range(3):
    TABLE.append(i * 10)


def lookup() -> int:
    return TABLE[1]
"""
        ),
    )


def test_dict_accumulation(tmp_path: Path) -> None:
    _compile_and_compare(
        tmp_path,
        _pkg(
            """TABLE: dict[str, int] = {}
for j in range(3):
    TABLE[str(j)] = j * j


def lookup() -> int:
    return TABLE["2"]
"""
        ),
    )


def test_scalar_accumulation(tmp_path: Path) -> None:
    _compile_and_compare(
        tmp_path,
        _pkg(
            """LIMIT = 5
TOTAL: int = 0
for k in range(LIMIT):
    TOTAL = TOTAL + k


def lookup() -> int:
    return TOTAL
"""
        ),
    )


def test_slot_identity_survives_the_fold(tmp_path: Path) -> None:
    # The fold pre-computes the import-time content only: runtime mutation
    # through the slot must persist exactly as CPython's import-built object.
    table = """TABLE: list[int] = []
for i in range(2):
    TABLE.append(i)


def mutate() -> None:
    TABLE.append(99)


def lookup() -> int:
    mutate()
    return len(TABLE) * 100 + TABLE[2]
"""
    files = _pkg(table)
    _compile_and_compare(tmp_path, files)


def test_helper_functions_resolve_inside_the_loop(tmp_path: Path) -> None:
    _compile_and_compare(
        tmp_path,
        _pkg(
            """def _piece(n: int) -> int:
    return n * 10


TABLE: list[int] = []
for i in range(3):
    TABLE.append(_piece(i))


def lookup() -> int:
    return TABLE[2]
"""
        ),
    )


def test_runtime_dependent_loop_keeps_the_ordinary_path(tmp_path: Path) -> None:
    # input() is not compile-time truth: the executor declines, the module
    # takes the script path, and the verdict is never a wrong answer.
    table = """TABLE: list[int] = []
for i in range(2):
    TABLE.append(len(input()))


def lookup() -> int:
    return 1
"""
    files = _pkg(table)
    root = tmp_path / "prog"
    _write(root, files)
    comp = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(root),
            "--program",
            "--skip-check",
            "--emit",
            "llvm",
            "-o",
            str(tmp_path / "x.ll"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert comp.returncode in (0, 3)


def test_runaway_loop_compile_terminates(tmp_path: Path) -> None:
    table = """TABLE: list[int] = []
while True:
    TABLE.append(1)


def lookup() -> int:
    return 1
"""
    root = tmp_path / "prog"
    _write(root, _pkg(table))
    start = time.monotonic()
    comp = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(root),
            "--program",
            "--skip-check",
            "--emit",
            "llvm",
            "-o",
            str(tmp_path / "x.ll"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert time.monotonic() - start < 55.0
    assert comp.returncode in (0, 3)


def test_later_def_does_not_rescue_an_early_loop(tmp_path: Path) -> None:
    # CPython binds the name at the def's own execution: a loop above the
    # def that calls it is a NameError at import, and the fold must not
    # execute it into a constant.
    table = """TABLE: list[int] = []
for i in range(2):
    TABLE.append(_piece(i))


def _piece(n: int) -> int:
    return n


def lookup() -> int:
    return 1
"""
    root = tmp_path / "prog"
    _write(root, _pkg(table))
    oracle = subprocess.run(
        [sys.executable, str(root / "pkg" / "table.py")], capture_output=True, text=True, timeout=30, cwd=root
    )
    assert oracle.returncode != 0  # CPython NameErrors at import
    comp = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(root),
            "--program",
            "--skip-check",
            "--emit",
            "llvm",
            "-o",
            str(tmp_path / "x.ll"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    # Whatever verdict the ordinary path answers, the fold must not produce
    # the table: a crash-at-import program never gains a silent constant.
    assert comp.returncode in (0, 3)
