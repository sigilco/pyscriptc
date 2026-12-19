"""A module set of str or int constants is the set list already stored.

Length and membership match CPython. Iteration order does not: the list keeps
insertion order, so the probe does not print the set. Duplicates keep the first.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, run_cli, write_case

_PROBE = """
ARCHS = {"x86_64", "aarch64", "x86_64", "ppc64"}
NUMS = {2, 5, 2, 9}

def probe() -> int:
    present: int = 0
    if "aarch64" in ARCHS:
        present = 1
    absent: int = 0
    if "riscv64" in ARCHS:
        absent = 1
    n_present: int = 0
    if 5 in NUMS:
        n_present = 1
    n_absent: int = 0
    if 7 in NUMS:
        n_absent = 1
    return len(ARCHS) * 100000 + present * 10000 + absent * 1000 + len(NUMS) * 100 + n_present * 10 + n_absent
"""


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_module_set_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "module_set.py", _PROBE)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    assert got.stdout.strip() == "310310"


def test_module_set_expression_elements_compile_byte_identical(tmp_path: Path) -> None:
    # Before #2318 this shape fenced: the elements are not literal
    # constants, so the frozen set-list inline path never applied and the
    # generic constant fence answered. Through the identity slot it
    # compiles exactly the way a function-scope display does - one object,
    # every operation byte-identical. (The float-element spelling sits in
    # the subset's pre-existing annotation corner, unchanged here.)
    cases = [
        (
            "added.py",
            "ARCHS = {1 + 2, 4}\nARCHS.add(7)\nprint(len(ARCHS), 3 in ARCHS)\n",
            "3 True\n",
        ),
    ]
    for name, source, text in cases:
        path = write_case(tmp_path, name, source)
        got = run_cli(
            "compile", str(path), "--skip-check", "--emit", "bin", "-o", str(tmp_path / f"{name}.bin"), "--run"
        )
        assert got.returncode == 0, f"{name}\n{got.stderr}"
        assert got.stdout == text


def test_module_set_comprehension_compiles_byte_identical(tmp_path: Path) -> None:
    # The set comprehension at module scope is a container construction
    # like the dict and list spellings: one identity in the slot, every
    # CPython-valid operation byte-identical.
    source = """\
ARCHS = {item for item in ["a", "b"]}
NUMS = {n * 2 for n in (1, 2, 3) if n > 1}


def probe() -> int:
    print(sorted(ARCHS), sorted(NUMS))
    print("a" in ARCHS, 4 in NUMS, 2 in NUMS)
    return 0
"""
    path = write_case(tmp_path, "modsetcomp.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
