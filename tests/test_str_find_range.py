# SPDX-License-Identifier: Apache-2.0
"""The search family lowers the [start [, end]] slice bounds.

find, rfind, index, rindex and count take the slice bounds for str and
bytes: both wrap and clamp like a subscript, the match must lie entirely
inside the window, and count of the empty needle answers the window
length plus one. The differential probe probes/differential/str_find_range.py
pins the scans byte-exact, including unicode haystacks, negative bounds
and the raising siblings' messages.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_find_family_with_slice_bounds(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "ranges.py",
        """
def main() -> int:
    print("abcabc".find("bc", 0, 2), "abcabc".find("bc", 0, 3))
    print("abcabc".find("", 0, 2), "abcabc".find("", 5, 2))
    print("héllo".count("l", 2, 4), "aaa".count("", 0, 2))
    print("abcabc".rfind("b", 0, 4), "abcabc".index("c", 2, 5))
    print(b"abcabc".find(b"bc", 0, 2), b"abab".rindex(b"a", 0, 3))
    try:
        "abc".index("x", 0, 2)
    except ValueError as e:
        print("str:", e)
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


@needs_zig
def test_adaptive_find_stays_linear(tmp_path: Path) -> None:
    """Issue #2341: the repetitive-adversary shape CPython's own adaptive
    scan exists for. The scan is KMP now, so the probe terminates in
    milliseconds where the naive memcmp loop never answered; the answers
    are byte-exact regardless of the algorithm."""
    path = write_case(
        tmp_path,
        "adaptive.py",
        """
def main() -> int:
    n = 50000
    a = "a" * n
    b = "b" * n
    haystack = a + a + b + a + a
    needle = a + b + b + a
    print(repr(haystack.find(needle)))
    print(repr((haystack + needle).find(needle)))
    print(repr(haystack.count(needle)))
    print(repr(haystack.count(a + b)))
    print(repr((haystack + needle).find(needle, n)))
    print(repr(haystack.rfind(needle)))
    print(repr((needle + haystack).rfind(needle)))
    hb = haystack.encode()
    nb = needle.encode()
    print(repr(hb.find(nb)), repr(hb.rfind(nb)), repr(hb.count(nb)))
    print(repr((nb + hb).rfind(nb)))
    print(len(haystack.split(needle)), len(haystack.rsplit(needle)))
    print(len(haystack.replace(needle, "x")))
    print(repr(haystack.partition(needle)[0][:0]))
    dense = ",".join(["ab"] * 20000)
    print(len(dense.split(",")), len(dense.rsplit(",", 100)))
    print(len(dense.replace(",", ";", 5000)))
    # rsplit scans non-overlapping from the RIGHT: a different match set
    # than split on overlapping needles ("aaa" splits at 0 forward, at 1
    # backward). The positions pass must collect overlaps and filter
    # right-greedily, or these answers diverge.
    print(repr("aaa".rsplit("aa")), repr("aaa".split("aa")))
    print(repr("aaaa".rsplit("aa")), repr("abbb".rsplit("bb")))
    print(repr("abbb".split("bb")), repr("aaabaaa".rsplit("aa", 1)))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


@needs_zig
def test_find_family_accepts_none_bounds(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "none_bounds.py",
        """
def main() -> int:
    text: str = "hello hello"
    data: bytes = b"hello hello"
    print(text.find("l", None), text.find("l", -2, None), text.find("h", None, 5))
    print(text.rfind("l", None), text.index("h", None, None), text.count("l", None, -2))
    print(data.find(b"l", None), data.rfind(b"l", -2, None), data.count(b"l", None, -2))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
