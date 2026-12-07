# SPDX-License-Identifier: Apache-2.0
"""re.finditer materialized as the match list (issue #1591).

`re.finditer` and `Pattern.finditer` scan with the shared engine the
way findall does and collect every hit into a list of the synthetic
Match cells, so `for m in re.finditer(...)` reads positions, groups
and spans the way CPython's lazy iterator yields them. The committed
differential probe `probes/differential/re_finditer.py` is the
AGENTS.md row; the tests here replay the positions, the zero-width
advancement and the optional-group rows against the pinned oracle.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case


@pytest.mark.linux_container
def test_finditer_positions_and_groups(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "finditer.py",
        "\n".join(
            [
                "import re",
                "",
                "def run() -> int:",
                "    for m in re.finditer(r'\\d+', 'a1b22c333'):",
                "        print(m.start(), m.end(), m.group())",
                "    pat = re.compile(r'(\\w)(\\d)')",
                "    for hit in pat.finditer('x1y22z333'):",
                "        print(hit.group(1), hit.group(2), hit.span())",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_finditer_zero_width_and_optional_groups(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "finditer_zero.py",
        "\n".join(
            [
                "import re",
                "",
                "def run() -> int:",
                "    count: int = 0",
                "    for zero in re.finditer(r'x*', 'ab'):",
                "        count = count + 1",
                "    print(count)",
                "    for m in re.finditer(r'(\\d+)?x', '1x x 2x'):",
                "        print(m.group(), m.start(), m.group(1))",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
