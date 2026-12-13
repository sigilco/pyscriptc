# SPDX-License-Identifier: Apache-2.0
"""Compile-time loops in class bodies (issue #1774).

A `for` over a constant iterable in a class body unrolls at compile time:
the scan splices one copy of the body per element with the loop variable
substituted by the iteration's constant, so every statement lowers through
the ordinary class-body machinery and the result matches the runtime class
namespace byte-exactly by construction. The mutation statements the
registration shape needs (`TABLE[k] = v`) lower as mutations through the
table's reference, interleaved with the assignments in source order.

The shapes the rewrite cannot prove keep the honest fence: a non-literal
iterable, break/continue, tuple targets, the loop else, and nested
definitions (which could shadow or capture the substituted name).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ROOT, compile_run, write_case

from pyscriptc.lower import lower_source

ZIG = shutil.which("zig") is not None

ENV = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}


def _oracle(source: str) -> str:
    proc = subprocess.run([sys.executable, "-c", source], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _run(tmp_path: Path, source: str) -> tuple[str, str, int]:
    path = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, path, "probe")
    return got.stdout, got.stderr, got.returncode


REGISTRATION = """
class C:
    TABLE: dict[str, int] = {}
    for k in ("a", "bb", "ccc"):
        TABLE[k] = len(k)

def probe() -> int:
    print(C.TABLE["a"], C.TABLE["bb"], C.TABLE["ccc"], len(C.TABLE))
    print(C.k)
    return 0
"""


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_the_registration_shape_matches_the_oracle(tmp_path: Path) -> None:
    """The compile-time loop builds the same table the runtime class body
    builds, and the loop variable leaks into the namespace with the final
    iteration's value, exactly like CPython."""
    out, err, rc = _run(tmp_path, REGISTRATION)
    assert rc == 0, err
    assert out == _oracle(REGISTRATION + "\nprobe()\n") + "0\n"
    assert "1 2 3 3" in out
    assert "ccc" in out


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_nested_loops_unroll_inside_out(tmp_path: Path) -> None:
    source = """
class C:
    PAIRS: dict[str, int] = {}
    for a in ("x", "y"):
        for b in ("1", "2"):
            PAIRS[a + b] = len(a + b)

def probe() -> int:
    print(len(C.PAIRS), C.PAIRS["x1"], C.PAIRS["y2"])
    return 0
"""
    out, err, rc = _run(tmp_path, source)
    assert rc == 0, err
    assert out == _oracle(source + "\nprobe()\n") + "0\n"
    assert "4 2 2" in out


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_constant_if_inside_the_loop_body(tmp_path: Path) -> None:
    source = """
class C:
    SEEN: dict[str, int] = {}
    for k in ("a", "bb", "ccc"):
        if k == "bb" or k == "ccc":
            SEEN[k] = len(k)

def probe() -> int:
    print(len(C.SEEN), sorted(C.SEEN.keys()))
    return 0
"""
    out, err, rc = _run(tmp_path, source)
    assert rc == 0, err
    assert out == _oracle(source + "\nprobe()\n") + "0\n"
    assert "2 ['bb', 'ccc']" in out


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_scalar_accumulation_across_iterations(tmp_path: Path) -> None:
    source = """
class C:
    total = 0
    for i in (1, 2, 3, 4):
        total = total + i

def probe() -> int:
    print(C.total)
    return 0
"""
    out, err, rc = _run(tmp_path, source)
    assert rc == 0, err
    assert out == _oracle(source + "\nprobe()\n") + "0\n"
    assert "10" in out


def test_break_keeps_the_honest_fence() -> None:
    fences = lower_source(
        'class C:\n    for k in ("a", "b"):\n        if len(k) > 0:\n            break\n',
        "case.py",
    )["fences"]
    assert any("For" in f["message"] or "class body" in f["message"] for f in fences), fences


def test_a_non_literal_iterable_keeps_the_fence() -> None:
    fences = lower_source(
        'import os\nclass C:\n    for k in os.listdir("."):\n        pass\n',
        "case.py",
    )["fences"]
    assert fences, "the runtime iterable must keep the fence"


def test_a_tuple_target_keeps_the_fence() -> None:
    fences = lower_source(
        "class C:\n    for a, b in ((1, 2),):\n        pass\n",
        "case.py",
    )["fences"]
    assert fences, "the tuple target must keep the fence"


def test_the_loop_else_keeps_the_fence() -> None:
    fences = lower_source(
        'class C:\n    for k in ("a",):\n        pass\n    else:\n        pass\n',
        "case.py",
    )["fences"]
    assert fences, "the loop else must keep the fence"


def test_a_nested_def_keeps_the_fence() -> None:
    fences = lower_source(
        'class C:\n    for k in ("a",):\n        def m(self) -> int:\n            return 1\n',
        "case.py",
    )["fences"]
    assert fences, "the nested definition must keep the fence"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_empty_iterable_leaves_no_loop_variable(tmp_path: Path) -> None:
    source = """
class C:
    TABLE: dict[str, int] = {}
    for k in ():
        TABLE[k] = 1

def probe() -> int:
    print(len(C.TABLE))
    return 0
"""
    out, err, rc = _run(tmp_path, source)
    assert rc == 0, err
    assert out == _oracle(source + "\nprobe()\n") + "0\n"
    assert "0\n" in out


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_mutation_interleaves_with_assignments_in_source_order(tmp_path: Path) -> None:
    source = """
class C:
    TABLE: dict[str, int] = {}
    TABLE["first"] = 1
    for k in ("a", "b"):
        TABLE[k] = len(k)
    TABLE["last"] = 9

def probe() -> int:
    print(sorted(C.TABLE.keys()), C.TABLE["first"] + C.TABLE["last"])
    return 0
"""
    out, err, rc = _run(tmp_path, source)
    assert rc == 0, err
    assert out == _oracle(source + "\nprobe()\n") + "0\n"
    assert "['a', 'b', 'first', 'last'] 10" in out
