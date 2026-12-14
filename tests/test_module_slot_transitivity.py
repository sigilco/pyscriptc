"""Slot dependency transitivity (#1866).

A slot-bound module call assign evaluates in the deferred pass, where the
entry's locals do not exist. Every module-level call assign its right-hand
side reads must take the slot path as well: without the propagation the
dependency never binds anywhere the deferred read can resolve, silently -
no fence at its own binding site - and the first visible fence is the
use-site symptom "X is not a local or parameter", several cascade steps
removed from the true root. Each acceptance case compares stdout, stderr
and the exit code against CPython byte for byte.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import run_cli, write_case

ENGINE = (
    "class Engine:\n"
    "    def __init__(self) -> None:\n"
    "        self.power: int = 3\n"
    "\n"
    "    def level(self) -> int:\n"
    "        return self.power\n"
)


def differential(tmp_path: Path, name: str, source: str) -> subprocess.CompletedProcess[str]:
    """Compile, run, and pin the three observable channels to CPython."""
    path = write_case(tmp_path, name, source)
    out = str(tmp_path / (name + ".bin"))
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "-o", out)
    expected = subprocess.run(
        [sys.executable, "-c", source],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (got.returncode, got.stdout, got.stderr) == (expected.returncode, expected.stdout, expected.stderr)
    return got


def test_constructor_dependency_binds_for_the_slot_read(tmp_path: Path) -> None:
    """`power = engine.level()` takes a slot for the body read; the scan
    propagates the requirement to `engine = Engine()`, which the deferred
    read of `power`'s value resolves."""
    differential(
        tmp_path,
        "transitive.py",
        (
            ENGINE
            + "\nengine = Engine()\n"
            + "power = engine.level()\n"
            + "\n"
            + "def report() -> int:\n"
            + "    return power\n"
            + "\n"
            + "print(report())\n"
        ),
    )


def test_entry_init_dependency_order(tmp_path: Path) -> None:
    """Both assigns follow the first script statement, so both slots carry
    the entry-init marker: the constructor writes at its textual position.
    Typing `power` reads `engine`, so the deferred pass must interleave
    the two binds in source order."""
    differential(
        tmp_path,
        "entryinit.py",
        (
            ENGINE
            + "\nprint(0)\n"
            + "engine = Engine()\n"
            + "power = engine.level()\n"
            + "\n"
            + "def report() -> int:\n"
            + "    return power\n"
            + "\n"
            + "print(report())\n"
        ),
    )


def test_chain_propagates_through_every_link(tmp_path: Path) -> None:
    """`boost` reads `power`, `power` reads `engine`: the fixed point marks
    all three."""
    differential(
        tmp_path,
        "chain.py",
        (
            ENGINE
            + "\n    def boosted(self, base: int) -> int:\n"
            + "        return base * 2\n"
            + "\n"
            + "engine = Engine()\n"
            + "power = engine.level()\n"
            + "boost = engine.boosted(power)\n"
            + "\n"
            + "def report() -> int:\n"
            + "    return boost\n"
            + "\n"
            + "print(report())\n"
        ),
    )


def test_entry_only_assign_without_slot_dependents_stays_in_the_entry(tmp_path: Path) -> None:
    """No body reads any of the names: every assign lowers inside the entry
    in source order exactly as before the propagation (E1 regression)."""
    differential(
        tmp_path,
        "entryonly.py",
        (
            ENGINE
            + "\nengine = Engine()\n"
            + "power = engine.level()\n"
            + "print(power)\n"
        ),
    )
