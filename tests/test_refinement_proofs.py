# SPDX-License-Identifier: Apache-2.0
"""Compiler-internal phantom nonzero refinements for integer division."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_n3_small_gaps import run_cli, write_case


def _llvm(tmp_path: Path, name: str, source: str) -> str:
    path = write_case(tmp_path, name, source)
    out = tmp_path / f"{name}.ll"
    got = run_cli("compile", str(path), "--skip-check", "--strict", "--emit", "llvm", "-o", str(out))
    assert got.returncode == 0, got.stderr
    return out.read_text(encoding="utf-8")


def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "nonzero_refinement.py"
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


def test_zero_exit_refines_the_surviving_denominator(tmp_path: Path) -> None:
    llvm = _llvm(
        tmp_path,
        "refined.py",
        "def checked(a: int, b: int) -> int:\n"
        "    if b == 0:\n"
        "        return -1\n"
        "    return a // b + a % b\n"
        "print(checked(7, 3))\n",
    )
    assert "call i64 @ps.floordivnz(" in llvm
    assert "call i64 @ps.imodnz(" in llvm
    assert "call i64 @ps.floordiv(" not in llvm
    assert "call i64 @ps.imod(" not in llvm


def test_truthy_assert_and_and_chain_proofs(tmp_path: Path) -> None:
    llvm = _llvm(
        tmp_path,
        "proofs.py",
        "def truthy(a: int, b: int) -> int:\n"
        "    if b:\n"
        "        return a // b\n"
        "    return -1\n"
        "def asserted(a: int, b: int) -> int:\n"
        "    assert b != 0\n"
        "    return a % b\n"
        "def chained(a: int, b: int, c: int) -> int:\n"
        "    if b and c != 0:\n"
        "        return a // b + a % c\n"
        "    return -1\n"
        "print(truthy(7, 3), asserted(7, 3), chained(7, 3, 5))\n",
    )
    assert llvm.count("call i64 @ps.floordivnz(") == 2
    assert llvm.count("call i64 @ps.imodnz(") == 2
    assert "call i64 @ps.floordiv(" not in llvm
    assert "call i64 @ps.imod(" not in llvm


def test_rebinding_invalidates_the_phantom_proof(tmp_path: Path) -> None:
    llvm = _llvm(
        tmp_path,
        "rebound.py",
        "def rebound(a: int, b: int) -> int:\n"
        "    if b != 0:\n"
        "        b = 0\n"
        "        return a // b\n"
        "    return -1\n"
        "print(rebound(7, 3))\n",
    )
    assert "call i64 @ps.floordivnz(" not in llvm
    assert "call i64 @ps.floordiv(" in llvm


def test_a_walrus_in_the_test_invalidates_the_proof(tmp_path: Path) -> None:
    llvm = _llvm(
        tmp_path,
        "walrus.py",
        "def walrus(a: int, b: int) -> int:\n"
        "    if b != 0 and (b := 0) == 0:\n"
        "        return a // b\n"
        "    return -1\n"
        "print(walrus(7, 3))\n",
    )
    assert "call i64 @ps.floordivnz(" not in llvm
    assert "call i64 @ps.floordiv(" in llvm


def test_closure_cells_keep_the_checked_division(tmp_path: Path) -> None:
    llvm = _llvm(
        tmp_path,
        "closure.py",
        "def outer(a: int, b: int) -> int:\n"
        "    def writer() -> None:\n"
        "        nonlocal b\n"
        "        b = 0\n"
        "    if b == 0:\n"
        "        return -1\n"
        "    writer()\n"
        "    return a // b\n"
        "print(outer(7, 3))\n",
    )
    assert "call i64 @ps.floordivnz(" not in llvm
    assert "call i64 @ps.floordiv(" in llvm


def test_a_while_condition_proves_the_body_entry(tmp_path: Path) -> None:
    llvm = _llvm(
        tmp_path,
        "whilenz.py",
        "def countdown(a: int, b: int) -> int:\n"
        "    total = 0\n"
        "    while b != 0:\n"
        "        total += a // b\n"
        "        b = b - 1\n"
        "    return total\n"
        "print(countdown(10, 3))\n",
    )
    assert "call i64 @ps.floordivnz(" in llvm
    assert "call i64 @ps.floordiv(" not in llvm


def test_a_use_after_the_rebinding_keeps_the_runtime_zero_test(tmp_path: Path) -> None:
    llvm = _llvm(
        tmp_path,
        "nzrebind.py",
        "def wrong(a: int, b: int) -> int:\n"
        "    while b != 0:\n"
        "        b = b - b\n"
        "        return a // b\n"
        "    return 0\n"
        "print(wrong(10, 3))\n",
    )
    assert "call i64 @ps.floordivnz(" not in llvm


def test_the_while_proof_byte_matches_cpython(tmp_path: Path) -> None:
    source = (
        "def countdown(a: int, b: int) -> int:\n"
        "    total = 0\n"
        "    while b != 0:\n"
        "        total += a // b\n"
        "        b = b - 1\n"
        "    return total\n"
        "print(countdown(10, 3))\n"
    )
    path = write_case(tmp_path, "countdown.py", source)
    out = str(tmp_path / "countdown.bin")
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", out)
    assert (got.returncode, got.stdout.strip()) == (0, "18")
