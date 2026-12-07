# SPDX-License-Identifier: Apache-2.0
"""The regex fuel budget scales with the scan length (issue #1591).

The scan of a megabyte-scale text finishes the way CPython finishes
it, and the exponential-backtracking guard still fires on the small
nested-quantifier shape it exists for. The committed differential
probe `probes/differential/re_fuel_scan.py` is the byte-exact row.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case


@pytest.mark.linux_container
def test_long_scan_completes_and_pathological_still_guarded(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "fuel.py",
        "\n".join(
            [
                "import re",
                "",
                "def run() -> int:",
                "    text: str = 'x' * 1000000",
                "    hits: list[str] = re.findall(r'(?:abc|def|ghi)', text)",
                "    print(len(hits))",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_pathological_pattern_still_exhausts_fuel(tmp_path: Path) -> None:
    # The catastrophic-backtracking shape has no CPython oracle to diff
    # against: CPython itself backtracks exponentially. The assertion is
    # the guard itself: the run raises the fuel RuntimeError instead of
    # hanging, which is the documented divergence the budget exists for.
    path = write_case(
        tmp_path,
        "fuel_guard.py",
        "\n".join(
            [
                "import re",
                "",
                "def run() -> int:",
                "    try:",
                "        re.findall(r'(a+)+$', 'a' * 40 + 'b')",
                "        print('unguarded')",
                "    except RuntimeError:",
                "        print('guarded')",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "guarded\n0\n"
