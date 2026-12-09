# SPDX-License-Identifier: Apache-2.0
"""`a + b` with no matching forward dunder dispatches to `b.__radd__(a)`."""

from __future__ import annotations

from tests.test_runtime_divergences import compile_and_run


def test_scalar_left_reflected(tmp_path):
    src = (
        "class Vec:\n"
        "    def __init__(self, x: int) -> None:\n"
        "        self.x = x\n"
        "    def __radd__(self, other: int) -> \"Vec\":\n"
        "        return Vec(self.x + other)\n"
        "    def value(self) -> int:\n"
        "        return self.x\n"
        "n: int = 10\n"
        "v: Vec = Vec(3)\n"
        "print((n + v).value())\n"
    )
    out, _, rc = compile_and_run(tmp_path, "refl_scalar", src)
    assert rc == 0 and out == b"13\n"


def test_literal_left_reflected(tmp_path):
    src = (
        "class Vec:\n"
        "    def __init__(self, x: int) -> None:\n"
        "        self.x = x\n"
        "    def __rmul__(self, other: int) -> \"Vec\":\n"
        "        return Vec(self.x * other)\n"
        "    def value(self) -> int:\n"
        "        return self.x\n"
        "v: Vec = Vec(4)\n"
        "print((3 * v).value())\n"
    )
    out, _, rc = compile_and_run(tmp_path, "refl_literal", src)
    assert rc == 0 and out == b"12\n"


def test_forward_wins_over_reflected(tmp_path):
    src = (
        "class Both:\n"
        "    def __init__(self, x: int) -> None:\n"
        "        self.x = x\n"
        "    def __add__(self, other: int) -> \"Both\":\n"
        "        return Both(self.x + other + 100)\n"
        "    def __radd__(self, other: int) -> \"Both\":\n"
        "        return Both(self.x + other)\n"
        "    def value(self) -> int:\n"
        "        return self.x\n"
        "b: Both = Both(5)\n"
        "print((1 + b).value(), (b + 1).value())\n"
    )
    out, _, rc = compile_and_run(tmp_path, "refl_forward", src)
    assert rc == 0 and out == b"6 106\n"


def test_reflected_operands_not_swapped(tmp_path):
    # __rsub__ is operand-order-sensitive: n - v means other - self.x
    src = (
        "class Vec:\n"
        "    def __init__(self, x: int) -> None:\n"
        "        self.x = x\n"
        "    def __rsub__(self, other: int) -> \"Vec\":\n"
        "        return Vec(other - self.x)\n"
        "    def value(self) -> int:\n"
        "        return self.x\n"
        "n: int = 10\n"
        "v: Vec = Vec(3)\n"
        "print((n - v).value())\n"
    )
    out, _, rc = compile_and_run(tmp_path, "refl_order", src)
    assert rc == 0 and out == b"7\n"
