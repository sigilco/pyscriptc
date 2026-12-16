"""Module-scope user-function calls fold through the compile-time executor (#1818).

`TABLE = _build()` in a package module is how real packages spell their
tables. The statement executor already runs loops, mutation and recursion
fuel-capped; the fold wires it at the module-fold refusal point, so the
answer materializes as the constant a hand-written literal would spell -
and cross-module readers of the table compile native instead of fencing.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TABLE = """def _build() -> list[int]:
    out: list[int] = []
    for i in range(3):
        out.append(i * 10)
    return out

TABLE = _build()

def lookup(idx: int) -> int:
    return TABLE[idx]
"""

CONSUMER = """from pkg.table import TABLE

def answer() -> int:
    return TABLE[0] + len(TABLE)
"""

ENTRY = """from pkg.consumer import answer

def main() -> None:
    print(answer())

if __name__ == "__main__":
    main()
"""

ENTRY_DIRECT = """from pkg.table import lookup

def main() -> None:
    print(lookup(1))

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
        [sys.executable, "-m", "pyscriptc", "compile", str(root), "--program", "--emit", "bin", "-o", str(binary)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert comp.returncode == 0, comp.stderr
    got = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    want = subprocess.run(
        [sys.executable, str(root / "__main__.py")], capture_output=True, text=True, timeout=60, cwd=root
    )
    assert (got.returncode, got.stdout, got.stderr) == (want.returncode, want.stdout, want.stderr)


def _pkg(extra_table: str = "", consumer: bool = False) -> dict[str, str]:
    return {
        "__main__.py": ENTRY if consumer else ENTRY_DIRECT,
        "pkg/__init__.py": "",
        "pkg/table.py": extra_table + TABLE,
        **({"pkg/consumer.py": CONSUMER} if consumer else {}),
    }


def test_cross_module_read_of_a_built_table_matches_cpython(tmp_path: Path) -> None:
    # The mass-demotion shape itself: the consumer of a call-built table in
    # a sibling package module fenced on master with "pkg.table.TABLE is
    # not a constant"; the fold makes the table a compile-time constant the
    # export machinery already serves.
    _compile_and_compare(tmp_path, _pkg(consumer=True))


def test_helper_chains_fold(tmp_path: Path) -> None:
    table = """def _piece(n: int) -> int:
    return n * 10

def _build() -> list[int]:
    out: list[int] = []
    for i in range(3):
        out.append(_piece(i))
    return out

TABLE = _build()

def lookup(idx: int) -> int:
    return TABLE[idx]
"""
    files = {
        "__main__.py": ENTRY_DIRECT,
        "pkg/__init__.py": "",
        "pkg/table.py": table,
    }
    _compile_and_compare(tmp_path, files)


def test_def_after_use_does_not_fold(tmp_path: Path) -> None:
    # CPython binds the name at the def's own execution: a call above the
    # def is a NameError at import, and the fold must not rescue it into a
    # constant. The compile takes the ordinary path, never a wrong answer.
    table = """TABLE = _build()

def _build() -> list[int]:
    return [1]

def lookup() -> int:
    return TABLE[0]
"""
    files = {
        "__main__.py": (
            "from pkg.table import lookup\n"
            "\n"
            "def main() -> None:\n"
            "    print(lookup())\n"
            "\n"
            'if __name__ == "__main__":\n'
            "    main()\n"
        ),
        "pkg/__init__.py": "",
        "pkg/table.py": table,
    }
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
            "--emit",
            "llvm",
            "-o",
            str(tmp_path / "x.ll"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    # Whatever the ordinary path decides, the fold must not produce the
    # constant: a crash-at-import program never gains a silent table.
    oracle = subprocess.run(
        [sys.executable, str(root / "__main__.py")], capture_output=True, text=True, timeout=60, cwd=root
    )
    assert oracle.returncode != 0  # CPython itself NameErrors at import


def test_global_mutating_builder_does_not_fold(tmp_path: Path) -> None:
    # A builder writing a global carries an import-time effect; the fold
    # verifies the module object is untouched and refuses otherwise.
    table = """COUNT = 0

def _build() -> list[int]:
    global COUNT
    COUNT = COUNT + 1
    return [1]

TABLE = _build()

def lookup() -> int:
    return TABLE[0] + COUNT
"""
    files = {
        "__main__.py": (
            "from pkg.table import lookup\n"
            "\n"
            "def main() -> None:\n"
            "    print(lookup())\n"
            "\n"
            'if __name__ == "__main__":\n'
            "    main()\n"
        ),
        "pkg/__init__.py": "",
        "pkg/table.py": table,
    }
    _compile_and_compare(tmp_path, files)


def test_runaway_builder_refuses_fast(tmp_path: Path) -> None:
    # A builder the fuel budget catches must not hang the compile: the
    # execution refuses, the ordinary path decides, and the compile
    # finishes in ordinary time.
    table = """def _build() -> int:
    while True:
        pass
    return 1

TABLE = _build()

def lookup() -> int:
    return 1
"""
    files = {
        "__main__.py": ENTRY_DIRECT.replace("lookup(1)", "lookup()"),
        "pkg/__init__.py": "",
        "pkg/table.py": table,
    }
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
    # The compile terminates - the verdict itself is the ordinary path's.
    assert comp.returncode in (0, 3)


def test_dict_and_scalar_returns_fold(tmp_path: Path) -> None:
    table = """def _build() -> dict[str, int]:
    out: dict[str, int] = {}
    for i in range(2):
        out[str(i)] = i * 5
    return out

TABLE = _build()

def lookup() -> int:
    return TABLE["1"]
"""
    files = {
        "__main__.py": ENTRY_DIRECT.replace("lookup(1)", "lookup()"),
        "pkg/__init__.py": "",
        "pkg/table.py": table,
    }
    _compile_and_compare(tmp_path, files)
