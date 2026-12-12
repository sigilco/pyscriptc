"""Implicit union aliases and the str-mixin enum spelling.

PEP 613's implicit form (`Pet = Union[Cat, Dog]`, `Pet = Cat | Dog`)
binds in the annotation namespace like the explicit `: TypeAlias`
spelling, the `Union[...]` typing spelling answers the same tagged sum
the `|` spelling answers, and `class Status(str, Enum)` is the
documented StrEnum mixin. The byte-exact probe is the lane's evidence;
the targeted tests pin the namespace split: value-shaped lookalikes
never bind as aliases.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_n3_small_gaps import run_cli, write_case


def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "union_aliases.py"
    out = str(tmp_path / "probe.bin")
    got = run_cli("compile", str(probe), "--skip-check", "--run", "--emit", "bin", "-o", out)
    expected = subprocess.run(
        [sys.executable, str(probe)],
        capture_output=True,
        text=True,
        encoding="latin-1",
        check=False,
    )
    assert (got.returncode, got.stdout, got.stderr) == (
        expected.returncode,
        expected.stdout,
        expected.stderr,
    )


def test_value_binop_never_aliases(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "vb.py",
        "a = 1\nb = 2\ny = a | b\n\ndef main() -> int:\n    print(y)\n    return 0\n\nprint(main())\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", str(tmp_path / "vb.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "3\n0\n"


def test_union_erasure_fallback_for_non_class_arms(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "er.py",
        "from typing import Union\n\n"
        "P = Union[int, str]\n\ndef main() -> int:\n    x: P = 5\n    print(x)\n    return 0\n\nprint(main())\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", str(tmp_path / "er.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "5\n0\n"


def test_str_mixin_members_answer_as_strs(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "sm.py",
        "from enum import Enum\n\n"
        "class Status(str, Enum):\n    OK = \"ok\"\n\n"
        "def main() -> int:\n    print(Status.OK.value.upper())\n    return 0\n\nprint(main())\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", str(tmp_path / "sm.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "OK\n0\n"


def test_bare_str_base_still_fences(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "bs.py",
        "class Weird(str):\n    pass\n\ndef main() -> int:\n    return 0\n\nprint(main())\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "bs.ll"))
    assert got.returncode == 3
    assert "not lowered" in got.stderr
