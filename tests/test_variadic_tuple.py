"""Variadic tuple types (issue #2007): `tuple[X, ...]` in practice.

The annotation carries the list representation, so a tuple literal in
the variadic context lowers as the list display - both `()` and
`(1, 2)`. Dataclass field defaults replay per construction (the list is
mutable; sharing one object across instances would leak one instance's
append into every other). Every operation valid on a CPython tuple -
iteration, indexing, len, membership - is byte-identical both worlds.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, run_cli, write_case

_DATACLASS = """from dataclasses import dataclass


@dataclass(frozen=True)
class Snap:
    windows: tuple[int, ...] = ()
"""


def test_the_dataclass_shape_byte_identical(tmp_path: Path) -> None:
    source = (
        _DATACLASS
        + """

def probe() -> int:
    a: Snap = Snap()
    print(len(a.windows))
    c: Snap = Snap(windows=(1, 2))
    total: int = 0
    for w in c.windows:
        total = total + w
    print(total, len(c.windows), c.windows[0], 1 in c.windows, 5 in c.windows)
    return 0
"""
    )
    path = write_case(tmp_path, "dshape.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_annotated_assignment_empty_and_populated(tmp_path: Path) -> None:
    source = """

def probe() -> int:
    xs: tuple[str, ...] = ("a", "b")
    ys: tuple[int, ...] = ()
    print(len(xs), xs[1], len(ys))
    return 0
"""
    path = write_case(tmp_path, "assign.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_the_default_replays_per_construction(tmp_path: Path) -> None:
    """Two omitted-construction instances never share their container."""
    source = (
        _DATACLASS
        + """

def probe() -> int:
    a: Snap = Snap()
    b: Snap = Snap()
    print(a.windows is b.windows)
    return 0
"""
    )
    path = write_case(tmp_path, "replay.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    # CPython answers True (one shared immutable tuple); the lowered
    # program answers False because the container is mutable and sharing
    # would leak mutations - the documented divergence. The replay is
    # what this test pins: the compile must not share, and must not fence.
    assert got.stdout == "False\n0\n"


def test_a_non_constant_default_element_fences(tmp_path: Path) -> None:
    source = """from dataclasses import dataclass


def make() -> int:
    return 3


@dataclass(frozen=True)
class Snap:
    sizes: tuple[int, ...] = (make(),)


def probe() -> int:
    return len(Snap().sizes)
"""
    path = write_case(tmp_path, "nonconst.py", source)
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "out.ll"))
    assert got.returncode != 0, got.stderr
    assert "PS2002" in got.stderr, got.stderr


def test_class_elements_and_nested_tuples_byte_identical(tmp_path: Path) -> None:
    """The hermes shape: variadic tuples of class instances and of fixed
    tuples, empty defaults, populated construction."""
    source = """from dataclasses import dataclass


@dataclass(frozen=True)
class Window:
    label: str
    seconds: int


@dataclass(frozen=True)
class Snapshot:
    windows: tuple[Window, ...] = ()
    details: tuple[str, ...] = ()
    model_shares: tuple[tuple[str, float], ...] = ()


def probe() -> int:
    s: Snapshot = Snapshot()
    print(len(s.windows), len(s.details), len(s.model_shares))
    w: Window = Window(label="5h", seconds=18000)
    s2: Snapshot = Snapshot(windows=(w,), details=("a", "b"), model_shares=(("m", 0.5),))
    total: int = 0
    for x in s2.windows:
        total = total + x.seconds
    print(total, s2.details[1], s2.model_shares[0][0])
    return 0
"""
    path = write_case(tmp_path, "hermes_shape.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_concatenation_and_compare_in_bare_positions(tmp_path: Path) -> None:
    """Issue #2014: tuple literals in non-annotated positions concatenate
    and compare against variadic tuples."""
    source = """

def probe() -> int:
    xs: tuple[int, ...] = (1, 2)
    ys: tuple[int, ...] = xs + (3,)
    print(len(ys), ys[2])
    zs: tuple[int, ...] = (0,) + xs
    print(len(zs), zs[0])
    print(xs == (1, 2), xs == (1, 3), xs != (9,))
    print((1, 2) == xs, (5,) == xs)
    return 0
"""
    path = write_case(tmp_path, "coerce.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_module_scope_annotated_assignment_byte_identical(tmp_path: Path) -> None:
    # `X: tuple[T, ...] = (literal)` at module scope: the fold would freeze
    # the literal as the fixed-width record its elements happen to make,
    # so the expression lowering - the one the annotation coerces - takes
    # it instead. The constant reads back as the homogeneous sequence
    # everywhere CPython's tuple does.
    source = """\
EFFORTS: tuple[str, ...] = ("none", "low", "medium", "high")
PAIRS: tuple[tuple[str, int], ...] = (("a", 1), ("b", 2))


def probe() -> int:
    print(len(EFFORTS), len(PAIRS))
    print(EFFORTS[0], EFFORTS[3])
    print(PAIRS[1][0], PAIRS[1][1])
    print("low" in EFFORTS, "x" in EFFORTS)
    for e in EFFORTS:
        print(e)
    return 0
"""
    path = write_case(tmp_path, "modvar.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
