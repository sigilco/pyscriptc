"""Comprehensions at module scope bind one container identity.

A dict/list/set comprehension in a definition-only module cannot construct
at module scope - the desugared loop's temps have no home there - so the
construction relocates into the synthetic initializer exactly like the
nested-tuple displays (#2021's pattern). The slot keeps one pointer for
the process: a mutation inside a function is visible at every later read,
the construction order is the module's textual order, and every operation
the in-function comprehension supports reads back byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def test_dict_comprehension_at_module_scope_byte_identical(tmp_path: Path) -> None:
    source = """\
WIRE = {"a": "x", "b": "y"}
REVERSE = {wire: name for name, wire in WIRE.items()}


def mutate() -> None:
    REVERSE["z"] = "c"


def probe() -> int:
    print(REVERSE["x"], REVERSE["y"])
    mutate()
    print(REVERSE.get("z", "missing"), len(REVERSE))
    return 0
"""
    path = write_case(tmp_path, "modcomp.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_list_set_and_annotated_comprehensions(tmp_path: Path) -> None:
    source = """\
SQUARES = {n: n * n for n in (1, 2, 3)}
LISTC = [c.upper() for c in "abc"]
SETC = {len(w) for w in ("aa", "b", "ccc")}
EVENS: list[int] = [n for n in (1, 2, 3, 4) if n % 2 == 0]


def probe() -> int:
    print(sorted(SQUARES.keys()), SQUARES[2])
    print(LISTC, sorted(SETC))
    print(EVENS)
    return 0
"""
    path = write_case(tmp_path, "modcomps.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
