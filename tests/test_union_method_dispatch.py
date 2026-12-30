# SPDX-License-Identifier: Apache-2.0
"""Closed-dispatch protocol slice: common instance methods over class unions."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import run_cli, write_case


def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "union_method_dispatch.py"
    out = str(tmp_path / "union_method_dispatch.bin")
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


def test_union_method_dispatch_uses_the_arm_override(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "inherited.py",
        "class Animal:\n"
        "    def sound(self) -> str:\n"
        "        return 'animal'\n"
        "class Cat(Animal):\n"
        "    pass\n"
        "class Dog(Animal):\n"
        "    def sound(self) -> str:\n"
        "        return 'dog'\n"
        "def render(x: Cat | Dog) -> str:\n"
        "    return x.sound()\n"
        "print(render(Cat()))\n"
        "print(render(Dog()))\n",
    )
    got = run_cli(
        "compile",
        str(path),
        "--skip-check",
        "--run",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "inherited.bin"),
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == "animal\ndog\n"


def test_union_method_missing_on_one_arm_fences(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "missing.py",
        "class Cat:\n"
        "    def sound(self) -> str:\n"
        "        return 'cat'\n"
        "class Dog:\n"
        "    pass\n"
        "def render(x: Cat | Dog) -> str:\n"
        "    return x.sound()\n"
        "print(render(Cat()))\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "missing.ll"))
    assert got.returncode == 3
    assert "union method sound needs the same instance method on every arm" in got.stderr


def test_union_method_signature_drift_fences(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "drift.py",
        "class Cat:\n"
        "    def sound(self, x: int) -> str:\n"
        "        return 'cat'\n"
        "class Dog:\n"
        "    def sound(self, x: str) -> str:\n"
        "        return 'dog'\n"
        "def render(x: Cat | Dog) -> str:\n"
        "    return x.sound(1)\n"
        "print(render(Cat()))\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "drift.ll"))
    assert got.returncode == 3
    assert "union method sound needs one signature across every arm" in got.stderr
