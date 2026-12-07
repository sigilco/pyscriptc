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


def test_nested_list_repr_still_fences(tmp_path: Path) -> None:
    source = "def run() -> int:\n    xs: list[list[int]] = [[1]]\n    print(repr(xs))\n    return 0\n"
    path = write_case(tmp_path, "nested_repr.py", source)
    got = run_cli(
        "compile",
        str(path),
        "--skip-check",
        "--emit",
        "llvm",
        "-o",
        str(tmp_path / "nested_repr.ll"),
    )
    assert got.returncode == 3, got.stderr
    assert "scalar list elements" in got.stderr, got.stderr
