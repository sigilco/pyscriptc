# SPDX-License-Identifier: Apache-2.0
"""Annotated module scalars under a `global` declaration bind the mutation
slot: `count: int = 0` emits the ps_global_set initializer instead of the
constant replay that would inline the value at every read."""

from __future__ import annotations

from tests.test_runtime_divergences import compile_and_run


def test_annotated_int_global(tmp_path):
    src = "count: int = 0\ndef bump() -> None:\n    global count\n    count = count + 1\nbump()\nbump()\nprint(count)\n"
    out, _, rc = compile_and_run(tmp_path, "glob_ann_int", src)
    assert rc == 0 and out == b"2\n"


def test_annotated_str_global(tmp_path):
    src = 'name: str = "start"\ndef rename() -> None:\n    global name\n    name = "mutated"\nrename()\nprint(name)\n'
    out, _, rc = compile_and_run(tmp_path, "glob_ann_str", src)
    assert rc == 0 and out == b"mutated\n"


def test_annotated_float_global(tmp_path):
    src = "ratio: float = 1.5\ndef scale() -> None:\n    global ratio\n    ratio = ratio * 2.0\nscale()\nprint(ratio)\n"
    out, _, rc = compile_and_run(tmp_path, "glob_ann_float", src)
    assert rc == 0 and out == b"3.0\n"


def test_mutation_visible_across_functions(tmp_path):
    src = (
        "count: int = 0\n"
        "def bump() -> None:\n"
        "    global count\n"
        "    count = count + 1\n"
        "def read_it() -> int:\n"
        "    return count\n"
        "bump()\n"
        "print(read_it())\n"
    )
    out, _, rc = compile_and_run(tmp_path, "glob_cross", src)
    assert rc == 0 and out == b"1\n"
