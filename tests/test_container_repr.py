"""str/repr/f-string interpolation of scalar-member list and dict."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, run_cli, write_case

_PROBE = r"""
def run() -> int:
    xs: list[int] = [1, 2, 3]
    print(str(xs))
    print(repr(xs))
    print(f"got {xs}")
    d: dict[str, int] = {"a": 1}
    print(str(d))
    print(f"{d}")
    ss: list[str] = ["x", "it's", 'q"q']
    print(repr(ss))
    fs: list[float] = [1.5, 2.0]
    print(repr(fs))
    bs: list[bytes] = [b"ab"]
    print(repr(bs))
    empty: list[int] = []
    print(repr(empty))
    di: dict[int, str] = {1: "one"}
    print(repr(di))
    print("%s %r" % (xs, d))
    print(xs)
    print(d)
    return 0
"""


def test_container_repr_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "container_repr.py", _PROBE)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert "['x', \"it's\", 'q\"q']" in got.stdout
    assert "got [1, 2, 3]" in got.stdout
    assert "{'a': 1}" in got.stdout


def test_set_repr_still_fences(tmp_path: Path) -> None:
    source = "def run() -> int:\n    xs: set[int] = {1}\n    print(repr(xs))\n    return 0\n"
    path = write_case(tmp_path, "set_repr.py", source)
    got = run_cli(
        "compile",
        str(path),
        "--skip-check",
        "--emit",
        "llvm",
        "-o",
        str(tmp_path / "set_repr.ll"),
    )
    assert got.returncode == 3, got.stderr
    assert "set" in got.stderr, got.stderr


def test_nested_list_repr_matches_cpython(tmp_path: Path) -> None:
    # The elementwise repr join recurses one level per nesting, so a
    # nested scalar list reprs byte-identically too (issue #1895).
    source = "def run() -> int:\n    xs: list[list[int]] = [[1], [2, 3], []]\n    print(repr(xs))\n    return 0\n"
    path = write_case(tmp_path, "nested_repr.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert "[[1], [2, 3], []]" in got.stdout


_MODEL_PROBE = r"""
import dataclasses


@dataclasses.dataclass
class Leaf:
    text: str = ""


@dataclasses.dataclass
class Middle:
    parts: list[Leaf] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Top:
    content: Middle
    finish_reason: str = ""


def run() -> int:
    m = Middle()
    m.parts.append(Leaf(text="a"))
    m.parts.append(Leaf(text="b"))
    print(m)
    print(repr(m))
    t = Top(content=m, finish_reason="stop")
    print(t)
    print(Middle())
    one = Middle()
    one.parts.append(Leaf())
    print(one)
    xs = m.parts
    print(repr(xs))
    nested: list[list[Leaf]] = [[Leaf(text="n")], [Leaf(text="o")]]
    print(repr(nested))
    return 0
"""


def test_list_of_models_repr_chain_matches_cpython(tmp_path: Path) -> None:
    # Issue #1895: a dataclass formatting a list-of-models field used to
    # drop its generated repr, and the parent chain hard-fenced PS0001
    # calling the missing body. The elementwise repr join spells exactly
    # CPython's list repr, so the whole chain - the model, the parent
    # nesting it, print, repr() in user code and nested lists - is
    # byte-identical.
    path = write_case(tmp_path, "model_repr.py", _MODEL_PROBE)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert "Middle(parts=[Leaf(text='a'), Leaf(text='b')])" in got.stdout
    assert "Top(content=Middle(parts=[Leaf(text='a'), Leaf(text='b')]), finish_reason='stop')" in got.stdout


_TUPLE_PROBE = r"""
def make_pair() -> tuple[int, int]:
    print("make")
    return (1, 2)


def run() -> int:
    print(repr((1,)))
    print(repr((None, "x")))
    print(repr((True, b"x", 1.5)))
    print(repr((("a", 1), ("b", 2))))
    print(repr((["x", "y"], {"k": 3})))
    print(repr([("x", True), ("y", False)]))
    print(repr({"pair": ("a", 1)}))
    print(repr("this is the partition method".partition("ti")))
    print(repr(list(zip(range(2), range(2)))))
    print(repr(make_pair()))
    return 0
"""


def test_tuple_container_repr_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "tuple_container_repr.py", _TUPLE_PROBE)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert "('a', 1), ('b', 2)" in got.stdout
    assert "('this is the par', 'ti', 'tion method')" in got.stdout
