# SPDX-License-Identifier: Apache-2.0
"""str.isalpha, isalnum and isspace answer from the Unicode tables (issue #1591).

The predicates answer over the whole code-point range the way CPython
does: every L category is a letter, every N a number, and the
whitespace property is the separator categories plus U+0085. The
differential probe `probes/differential/str_unicode_predicates.py`
pins the Latin-1 boundary byte-exact; these tests replay the shapes
the deslop.py port hit (divergence D3, now identical).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case


@pytest.mark.linux_container
def test_predicates_answer_over_the_full_range(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "predicates.py",
        "\n".join(
            [
                "def run() -> int:",
                "    tests: list[str] = ['é', '²', '—', ' ', '', 'µ', 'ª', '०']",
                "    for ch in tests:",
                "        print(ch.isalpha(), ch.isalnum(), ch.isspace())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_latin1_boundary_matches(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "boundary.py",
        "\n".join(
            [
                "def run() -> int:",
                "    cp: int = 0x80",
                "    rows: int = 0",
                "    while cp < 0x100:",
                "        ch: str = chr(cp)",
                "        if ch.isalpha() or ch.isalnum() or ch.isspace():",
                "            rows = rows + 1",
                "        cp = cp + 1",
                "    print(rows)",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_digit_predicates_answer_from_the_tables(tmp_path: Path) -> None:
    """isdigit, isdecimal and isnumeric are the table memberships (issue #1591)."""
    path = write_case(
        tmp_path,
        "digits.py",
        "\n".join(
            [
                "def run() -> int:",
                "    tests: list[str] = ['²', '½', '5', '५', '𝟟', 'a']",
                "    for ch in tests:",
                "        print(ch.isdigit(), ch.isdecimal(), ch.isnumeric())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_bytes_isdigit_stays_ascii(tmp_path: Path) -> None:
    """bytes.isdigit answers the ASCII test even for the Latin-1 superscripts (#1424)."""
    path = write_case(
        tmp_path,
        "bytesdig.py",
        "\n".join(
            [
                "def run() -> int:",
                "    b: bytes = b'123'",
                "    print(b.isdigit())",
                "    c: bytes = b'\\xb2'",
                "    print(c.isdigit())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_isprintable_answers_from_the_categories(tmp_path: Path) -> None:
    """isprintable is the complement of the C and Z categories, with
    U+0020 the one printable separator and the empty string printable."""
    path = write_case(
        tmp_path,
        "isprintable.py",
        "\n".join(
            [
                "def run() -> int:",
                "    cases: list[str] = ['', 'abc', 'a b', 'a\\x00b', '\\x7f', '\\u00a0']",
                "    for s in cases:",
                "        print(s.isprintable())",
                "    print('\\U0001f600'.isprintable())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_case_predicates_answer_from_the_tables(tmp_path: Path) -> None:
    """isupper, islower and istitle answer over the whole range: the Lu
    and Ll categories plus the Other_Uppercase and Other_Lowercase
    properties, with the Lt digraphs a violation of both scans and the
    word-start form of istitle."""
    path = write_case(
        tmp_path,
        "casepred.py",
        "\n".join(
            [
                "def run() -> int:",
                "    cases: list[str] = [",
                "        'ABC', 'abc', 'Abc', 'ABc', '\\u02b0', 'A\\u02b0',",
                "        '\\u01c5', '\\u01c5x', 'A\\u01c5', '\\u2160', 'x\\u2160',",
                "    ]",
                "    for s in cases:",
                "        print(s.isupper(), s.islower(), s.istitle())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_latin1_codec_round_trips_and_raises(tmp_path: Path) -> None:
    """latin-1 encode is one byte per code point with the strict raise
    above U+00FF in CPython's words; decode lifts every byte back."""
    path = write_case(
        tmp_path,
        "latin1.py",
        "\n".join(
            [
                "def run() -> int:",
                "    s: str = 'h\\u00e9llo'",
                "    b: bytes = s.encode('latin-1')",
                "    print(len(b), b.decode('latin-1'))",
                "    t: str = 'abc\\u0161def'",
                "    try:",
                "        t.encode('latin-1')",
                "    except UnicodeEncodeError as e:",
                "        print(e)",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_ascii_codec_round_trips_and_raises(tmp_path: Path) -> None:
    """ascii encode copies clean input and raises the ordinal-not-in-range
    message above U+007F; decode raises on a high byte, both in CPython's
    words."""
    path = write_case(
        tmp_path,
        "asciicdc.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print('abc'.encode('ascii').decode('ascii'))",
                "    try:",
                "        'h\\u00e9llo'.encode('ascii')",
                "    except UnicodeEncodeError as e:",
                "        print(e)",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
