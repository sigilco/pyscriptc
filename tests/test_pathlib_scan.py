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


def test_write_text_encoding_keyword_and_character_count(tmp_path: Path) -> None:
    # `write_text(text, encoding="utf-8")` - the keyword is the no-op the
    # subset's only encoding makes it, accepted in both utf spellings.
    # The return is CPython's character count, not the utf-8 byte count:
    # a multibyte string answers its len() exactly.
    source = """\
from pathlib import Path


def probe() -> int:
    p = Path("/tmp/wtenc-probe-out.txt")
    n: int = p.write_text("hello\\n", encoding="utf-8")
    print(n)
    n2: int = p.write_text("unicode-ñ", encoding="utf8")
    print(n2, len(p.read_text(encoding="utf-8")))
    n3: int = p.write_text("plain")
    print(n3)
    return 0
"""
    path = write_case(tmp_path, "wtenc.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_unlink_missing_ok_and_the_exception_class(tmp_path: Path) -> None:
    # `unlink(missing_ok=True)` suppresses exactly the missing file; the
    # bare and False spellings raise the errno-mapped FileNotFoundError -
    # the class CPython raises - not the generic runtime error.
    source = """\
from pathlib import Path


def probe() -> int:
    p = Path("/tmp/unlink-probe.txt")
    p.write_text("x")
    p.unlink(missing_ok=True)
    print(p.exists())
    p.unlink(missing_ok=True)
    print("suppressed")
    try:
        p.unlink(missing_ok=False)
        print("no raise")
    except FileNotFoundError:
        print("raised-fnf")
    try:
        p.unlink()
        print("no raise 2")
    except FileNotFoundError:
        print("raised-bare")
    return 0
"""
    path = write_case(tmp_path, "ulink.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    assert "raised-fnf" in got.stdout and "raised-bare" in got.stdout
