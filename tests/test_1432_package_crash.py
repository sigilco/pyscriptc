"""Issue #1432 regressions: compiling real package trees crashed the compiler.

Both crashes came from the top-100 corpus sweep (pyparsing and click):

- a bare `x: Callable[...]` annotation with no value built the zero of a
  func-typed local, and no const tag exists for `func`, so the IR round
  trip raised `KeyError: 'func'` (pyparsing/util.py).
- an attribute write (`o.inner.v = 2`) on a class whose own collection
  fenced looked the record up in `self.classes` and crashed on the
  missing key; the read path already fences (`E did not lower`), so the
  write path fences too (click/testing.py).

The third shape is the invalid IR `PS0001` the click tree then hit:
`Iterator[V]` over a TypeVar declared the synthetic cursor class with a
typevar field, which the IR validator refuses. The cursor is a template
like `T | None` (issue #412) and re-forms per instantiation.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import run_cli, write_case


def _fence(tmp_path: Path, name: str, source: str, text: str) -> None:
    path = write_case(tmp_path, name, source)
    got = run_cli(
        "compile",
        str(path),
        "--skip-check",
        "--emit",
        "llvm",
        "-o",
        str(tmp_path / f"{name}.ll"),
    )
    assert got.returncode == 3, f"expected a fence, got exit {got.returncode}:\n{got.stderr}"
    assert "Traceback" not in got.stderr, got.stderr
    assert text in got.stderr, got.stderr


def _compiles(tmp_path: Path, name: str, source: str) -> None:
    path = write_case(tmp_path, name, source)
    got = run_cli(
        "compile",
        str(path),
        "--skip-check",
        "--emit",
        "llvm",
        "-o",
        str(tmp_path / f"{name}.ll"),
    )
    assert got.returncode == 0, f"expected a clean compile, got exit {got.returncode}:\n{got.stderr}"
    assert "Traceback" not in got.stderr, got.stderr


def test_bare_callable_annotation_fences(tmp_path: Path) -> None:
    """The pyparsing shape (`pyparsing/util.py`): a bare `Callable` local
    has no zero value to initialize the slot with, so it fences instead of
    crashing the IR round trip."""
    _fence(
        tmp_path,
        "p1432_callable.py",
        "\n".join(
            [
                "from typing import Callable",
                "",
                "def f(flag: bool) -> int:",
                "    g: Callable[[int], int]",
                "    if flag:",
                "        g = lambda x: x + 1",
                "    else:",
                "        g = lambda x: x - 1",
                "    return g(1)",
                "",
            ]
        ),
        "a bare callable annotation has no initial value",
    )


def test_annotated_callable_local_still_lowers(tmp_path: Path) -> None:
    """The value-carrying spelling (`g: Callable[...] = f`) keeps lowering:
    only the bare annotation fences."""
    _compiles(
        tmp_path,
        "p1432_callable_ok.py",
        "\n".join(
            [
                "from typing import Callable",
                "",
                "def f(x: int) -> int:",
                "    return x + 1",
                "",
                "def probe() -> int:",
                "    g: Callable[[int], int] = f",
                "    return g(1)",
                "",
            ]
        ),
    )


def test_attr_write_on_fenced_class_fences(tmp_path: Path) -> None:
    """The click shape (`click/testing.py`): `EchoingStdin` declares a
    `t.Any`-returning `__getattr__`, the class's collection fences, and a
    later write (`stream._paused = True`) must fence like the read path
    does instead of crashing on the missing class record."""
    _fence(
        tmp_path,
        "p1432_fenced_class.py",
        "\n".join(
            [
                "import typing as t",
                "",
                "class E:",
                "    def m(self) -> t.Any:",
                "        return 1",
                "",
                "def f(e: E | None) -> None:",
                "    if e is None:",
                "        return",
                "    e.x = 1",
                "",
            ]
        ),
        "E did not lower",
    )


def test_attr_write_on_lowered_class_still_lowers(tmp_path: Path) -> None:
    """A class that lowered keeps its write path (a field write through an
    optional narrows to the payload, the same shape click spells)."""
    _compiles(
        tmp_path,
        "p1432_lowered_class.py",
        "\n".join(
            [
                "class E:",
                "    _paused: bool",
                "",
                "    def __init__(self) -> None:",
                "        self._paused = False",
                "",
                "def f(e: E | None) -> None:",
                "    if e is None:",
                "        return",
                "    e._paused = True",
                "",
            ]
        ),
    )


def test_iterator_typevar_compiles(tmp_path: Path) -> None:
    """The click shape (`click/core.py`, `_check_iter`): `Iterator[V]` over
    a TypeVar used to declare a cursor class with a typevar field and fail
    the IR validator with PS0001. It is a template and specializes per
    call site like `T | None` does."""
    _compiles(
        tmp_path,
        "p1432_iter_typevar.py",
        "\n".join(
            [
                "from typing import Iterator, TypeVar",
                "",
                "V = TypeVar('V')",
                "",
                "def count(xs: Iterator[V]) -> int:",
                "    n = 0",
                "    for x in xs:",
                "        n += 1",
                "    return n",
                "",
                "def probe() -> int:",
                "    return count(iter([1, 2, 3]))",
                "",
            ]
        ),
    )
