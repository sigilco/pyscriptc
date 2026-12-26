# SPDX-License-Identifier: Apache-2.0
"""The regex engine reads str as code points, not UTF-8 bytes.

The committed differential probe is `probes/differential/re_codepoints.py`; the
tests here replay the smallest shapes that used to split a UTF-8 sequence.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case


def _matches_cpython(tmp_path: Path, name: str, body: list[str]) -> None:
    lines = ["import re", "", "def run() -> int:", *[f"    {row}" for row in body], "    return 0", ""]
    path = write_case(tmp_path, name, "\n".join(lines))
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_classes_and_folding_count_code_points(tmp_path: Path) -> None:
    _matches_cpython(
        tmp_path,
        "classes.py",
        [
            "print(re.findall(r'[^\\W\\d_]+', 'instalación 25 ñandú'))",
            "print(re.findall(r'.', 'é😀'))",
            "print(re.findall(r'[à-ü]+', 'aéñb'))",
            "print(re.findall(r'ñ', 'Ññ', flags=re.IGNORECASE))",
            "print(re.findall(r'\\w+', 'año', flags=re.ASCII))",
            "print(re.escape('¿qué?'))",
        ],
    )


@pytest.mark.linux_container
def test_match_offsets_count_code_points(tmp_path: Path) -> None:
    _matches_cpython(
        tmp_path,
        "offsets.py",
        [
            "s: str = 'ñu añ'",
            "for m in re.finditer(r'a(ñ)', s):",
            "    print(m.start(), m.end(), m.span(), s[m.start() : m.end()], m.group(1))",
        ],
    )
