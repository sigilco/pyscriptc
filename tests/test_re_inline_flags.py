"""Inline regex flags (?i) (?m) (?s) and the re.Match/re.Pattern erasure."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case

_PROBE = r"""
import re


def show(pat: str, text: str) -> None:
    m: re.Match[str] | None = re.search(pat, text)
    if m is None:
        print(pat, "NONE")
    else:
        print(pat, m.group(0), m.start())


def run() -> int:
    show(r"(?m)^b", "a\nb")
    show(r"(?i)ABC", "xxabc")
    show(r"(?s)a.b", "a\nb")
    show(r"(?im)^abc$", "xx\nABC\nyy")
    print(re.findall(r"(?m)^\w+", "one\ntwo"))
    print(re.search(r"(?m)^b", "ab") is None)
    print(re.search(r"[(?m)]", "(") is not None)
    print(re.search(r"\(\?m\)", "(?m)") is not None)
    try:
        re.search(r"x(?i)y", "xY")
        print("mid NOERROR")
    except Exception:
        print("mid caught")
    return 0
"""


def test_inline_flags_match_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "re_inline_flags.py", _PROBE)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert "mid caught" in got.stdout


def test_match_str_annotation_erases(tmp_path: Path) -> None:
    source = (
        "import re\n\n"
        "def run() -> int:\n"
        "    m: re.Match[str] | None = re.search(r'a+', 'caaab')\n"
        "    print('hit' if m is not None else 'none')\n"
        "    return 0\n"
    )
    path = write_case(tmp_path, "re_match_erase.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
