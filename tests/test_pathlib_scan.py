"""Path.rglob, Path.relative_to, Path.is_symlink and dict key iteration."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case

_PROBE = r"""
import os
from pathlib import Path


def run() -> int:
    base = Path("/tmp/plib_test_scan")
    if base.exists():
        os.system("rm -rf /tmp/plib_test_scan")
    base.mkdir()
    sub = base.joinpath("x/y")
    sub.mkdir(parents=True)
    f = base.joinpath("x/y/f.txt")
    f.write_text("hi")
    g = base.joinpath("top.txt")
    g.write_text("yo")
    print("rel", f.relative_to(base).as_posix())
    print("islink", f.is_symlink())
    hits: list[str] = []
    for p in base.rglob("*.txt"):
        hits.append(p.relative_to(base).as_posix())
    print("rglob", sorted(hits))
    try:
        f.relative_to(Path("/tmp/other"))
        print("no error")
    except ValueError as e:
        print("caught", e)
    d: dict[str, int] = {"b": 2, "a": 1}
    ks: list[str] = list(d)
    print("listd", ks)
    print("sortedd", sorted(d))
    return 0
"""


def test_pathlib_scan_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "pathlib_scan.py", _PROBE)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert "rel x/y/f.txt" in got.stdout
    assert "rglob ['top.txt', 'x/y/f.txt']" in got.stdout
    assert "listd ['b', 'a']" in got.stdout
    assert "sortedd ['a', 'b']" in got.stdout
