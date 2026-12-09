# SPDX-License-Identifier: Apache-2.0
"""Arithmetic dunder dispatch: `a + b` on a user class resolves to the
class's `__add__` statically, byte-matching the oracle."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from tests.test_runtime_divergences import compile_and_run

HEADER = """
class Vec:
    def __init__(self, x: int, y: int) -> None:
        self.x = x
        self.y = y
    def __add__(self, other: "Vec") -> "Vec":
        return Vec(self.x + other.x, self.y + other.y)
    def __sub__(self, other: "Vec") -> "Vec":
        return Vec(self.x - other.x, self.y - other.y)
    def __mul__(self, other: "Vec") -> "Vec":
        return Vec(self.x * other.x, self.y * other.y)

"""


def test_add_dispatches(tmp_path):
    src = HEADER + "a: Vec = Vec(4, 6)\nb: Vec = Vec(2, 3)\nc: Vec = a + b\nprint(c.x, c.y)\n"
    out, _, rc = compile_and_run(tmp_path, "dunder_add", src)
    assert rc == 0 and out == b"6 9\n"


def test_sub_and_mul_dispatch(tmp_path):
    src = (
        HEADER
        + "a: Vec = Vec(4, 6)\nb: Vec = Vec(2, 3)\nd: Vec = a - b\nprint(d.x, d.y)\ne: Vec = a * b\nprint(e.x, e.y)\n"
    )
    out, _, rc = compile_and_run(tmp_path, "dunder_submul", src)
    assert rc == 0 and out == b"2 3\n8 18\n"


def test_dunder_through_function_call(tmp_path):
    src = (
        HEADER
        + """
def combine(a: Vec, b: Vec) -> Vec:
    return a + b

print(combine(Vec(1, 1), Vec(2, 2)).x)
"""
    )
    out, _, rc = compile_and_run(tmp_path, "dunder_call", src)
    assert rc == 0 and out == b"3\n"


def test_stdlib_class_arithmetic_untouched(tmp_path):
    src = (
        "from datetime import timedelta\na: timedelta = timedelta(days=1)\nb: timedelta = timedelta(days=2)\n"
        "c: timedelta = a + b\nprint(c.days)\n"
    )
    out, _, rc = compile_and_run(tmp_path, "dunder_stdlib", src)
    assert rc == 0 and out == b"3\n"


def test_scalar_arithmetic_untouched(tmp_path):
    src = "a: int = 3\nb: int = 4\nprint(a + b, a * b, a - b)\n"
    out, _, rc = compile_and_run(tmp_path, "dunder_scalar", src)
    assert rc == 0 and out == b"7 12 -1\n"


def test_missing_dunder_still_fences():
    src = """
class Plain:
    def __init__(self, x: int) -> None:
        self.x = x
    def value(self) -> int:
        return self.x

a: Plain = Plain(1)
b: Plain = Plain(2)
print(a.value())
c: Plain = a + b
"""
    with tempfile.TemporaryDirectory() as td:
        srcf = Path(td) / "fence.py"
        srcf.write_text(src)
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pyscriptc",
                "compile",
                str(srcf),
                "--emit",
                "bin",
                "--skip-check",
                "-o",
                str(Path(td) / "out.bin"),
            ],
            capture_output=True,
        )
        assert proc.returncode != 0
        assert b"PS2004" in proc.stderr
