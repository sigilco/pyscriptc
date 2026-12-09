# SPDX-License-Identifier: Apache-2.0
"""Literal constructor assignments register fields: `self.x = 0` takes the
literal's own type instead of fencing PS2001."""

from __future__ import annotations

from tests.test_runtime_divergences import compile_and_run


def test_int_literal_field(tmp_path):
    src = (
        "class Counter:\n"
        "    def __init__(self) -> None:\n"
        "        self.i = 0\n"
        "    def bump(self) -> int:\n"
        "        self.i = self.i + 1\n"
        "        return self.i\n"
        "c: Counter = Counter()\n"
        "print(c.bump(), c.bump())\n"
    )
    out, _, rc = compile_and_run(tmp_path, "litfield_int", src)
    assert rc == 0 and out == b"1 2\n"


def test_scalar_literal_fields(tmp_path):
    src = (
        "class Cfg:\n"
        "    def __init__(self) -> None:\n"
        '        self.name = "cfg"\n'
        "        self.rate = 1.5\n"
        "        self.on = True\n"
        "c: Cfg = Cfg()\n"
        "print(c.name, c.rate, c.on)\n"
    )
    out, _, rc = compile_and_run(tmp_path, "litfield_scalars", src)
    assert rc == 0 and out == b"cfg 1.5 True\n"


def test_negated_literal_field(tmp_path):
    src = (
        "class Vec:\n"
        "    def __init__(self) -> None:\n"
        "        self.x = -1\n"
        "        self.y = -2.5\n"
        "v: Vec = Vec()\n"
        "print(v.x, v.y)\n"
    )
    out, _, rc = compile_and_run(tmp_path, "litfield_neg", src)
    assert rc == 0 and out == b"-1 -2.5\n"


def test_param_and_literal_mix(tmp_path):
    src = (
        "class Mixed:\n"
        "    def __init__(self, seed: int) -> None:\n"
        "        self.from_param = seed\n"
        "        self.from_literal = 10\n"
        "m: Mixed = Mixed(7)\n"
        "print(m.from_param, m.from_literal)\n"
    )
    out, _, rc = compile_and_run(tmp_path, "litfield_mix", src)
    assert rc == 0 and out == b"7 10\n"
