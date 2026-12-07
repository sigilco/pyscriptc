"""Positive and negative lookaround in the byte regex engine."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case

_PROBE = r"""
import re


def show(pat: str, text: str) -> None:
    m: re.Match | None = re.search(pat, text)
    if m is None:
        print(pat, "NONE")
    else:
        print(pat, m.group(0), m.start())


def run() -> int:
    show(r"foo(?=bar)", "xxfoobarzz")
    show(r"foo(?=bar)", "xxfoobaz")
    show(r"foo(?!bar)", "xxfoobazzz")
    show(r"foo(?!bar)", "xxfoobar")
    show(r"(?<=foo)bar", "xxfoobarzz")
    show(r"(?<!foo)bar", "xxfoobar")
    show(r"(?<!foo)bar", "xxzzbar")
    show(r"(?<!\w)word", "xword word")
    show(r"(?<=ab|cd)x", "zzcdx")
    show(r"(?<=a{2})x", "zaax")
    show(r"(?<=a{2,2})x", "zaax")
    show(r"\b(?!\d)\w+", "123 abc")

    ahead: re.Match | None = re.search(r"(?=(foo))foo", "xxfoo")
    print("capahead", "NONE" if ahead is None else ahead.group(1))
    behind: re.Match | None = re.search(r"(?<=(foo))bar", "xxfoobar")
    print("capbehind", "NONE" if behind is None else behind.group(1))
    print(re.split(r"(?<=[.!?])\s+", "One. Two!Three? Four"))

    word = "devote"
    dyn = rf"(?<!\w){re.escape(word)}(?!\w)"
    show(dyn, "devoted devote")
    return 0
"""


def test_lookaround_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "re_lookaround.py", _PROBE)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert "capahead foo" in got.stdout
    assert "capbehind foo" in got.stdout
    assert "['One.', 'Two!Three?', 'Four']" in got.stdout


def test_variable_width_lookbehind_raises_value_error(tmp_path: Path) -> None:
    source = (
        "import re\n\n"
        "def run() -> int:\n"
        "    m: re.Match | None = re.search(r'(?<=a?)x', 'ax')\n"
        "    print(m is not None)\n"
        "    return 0\n"
    )
    path = write_case(tmp_path, "re_bad_lookbehind.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 1
    assert "ValueError: look-behind requires fixed-width pattern" in got.stderr
