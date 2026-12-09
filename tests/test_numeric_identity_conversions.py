# SPDX-License-Identifier: Apache-2.0
"""Identity numeric conversions: int() of int/bool and float() of float/bool
compile where they used to fence PS2003, byte-matching the oracle."""

from __future__ import annotations

from tests.test_runtime_divergences import compile_and_run


def test_int_of_int(tmp_path):
    out, _, rc = compile_and_run(tmp_path, "conv_int_int", "x: int = 3\nprint(int(x))\n")
    assert rc == 0 and out == b"3\n"


def test_int_of_bool(tmp_path):
    out, _, rc = compile_and_run(tmp_path, "conv_int_bool", "b: bool = True\nprint(int(b), int(not b))\n")
    assert rc == 0 and out == b"1 0\n"


def test_float_of_float(tmp_path):
    out, _, rc = compile_and_run(tmp_path, "conv_float_float", "f: float = 2.5\nprint(float(f))\n")
    assert rc == 0 and out == b"2.5\n"


def test_float_of_bool(tmp_path):
    out, _, rc = compile_and_run(tmp_path, "conv_float_bool", "t: bool = True\nprint(float(t))\n")
    assert rc == 0 and out == b"1.0\n"


def test_cross_type_rows_untouched(tmp_path):
    out, _, rc = compile_and_run(tmp_path, "conv_cross", 'print(int(3.7), int("42"), float(3), float("0.5"))\n')
    assert rc == 0 and out == b"3 42 3.0 0.5\n"
