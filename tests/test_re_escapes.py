"""Hex, octal, and absolute-anchor escapes in the byte regex engine."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

_PROBE = r"""
import re

def run() -> int:
    m: re.Match | None = re.search(r"foo\x41bar", "xxfooAbarzz")
    if m is not None:
        print(m.group(0))
    o: re.Match | None = re.search(r"foo\101bar", "xxfooAbarzz")
    if o is not None:
        print(o.group(0))
    c: re.Match | None = re.search(r"[\x41-C]+", "zzABCzz")
    if c is not None:
        print(c.group(0))
    a: re.Match | None = re.search(r"\Afoo", "foo")
    if a is not None:
        print("absstart")
    z: re.Match | None = re.search(r"foo\Z", "foo")
    if z is not None:
        print("absend")
    zn: re.Match | None = re.search(r"foo\Z", "foo\n")
    if zn is None:
        print("no-newline-end")
    zz: re.Match | None = re.search(r"foo\z", "foo")
    if zz is not None:
        print("zend")
    return 0
"""


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_hex_octal_and_absolute_anchor_escapes_match_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "re_escapes.py", _PROBE)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert got.stdout == "fooAbar\nfooAbar\nABC\nabsstart\nabsend\nno-newline-end\nzend\n0\n"
