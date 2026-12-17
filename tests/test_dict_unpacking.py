# SPDX-License-Identifier: Apache-2.0
"""Dict unpacking in displays: `{**d, "k": v}` accumulates left to right
into a fresh dict, later entries overriding earlier ones."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from tests.test_runtime_divergences import compile_and_run


def test_basic_unpacking(tmp_path):
    src = 'd: dict[str, int] = {"a": 1}\ne: dict[str, int] = {**d, "b": 2}\nprint(e["a"], e["b"], len(e))\n'
    out, _, rc = compile_and_run(tmp_path, "dup_basic", src)
    assert rc == 0 and out == b"1 2 2\n"


def test_override_order(tmp_path):
    src = (
        'd: dict[str, int] = {"a": 1}\n'
        'f: dict[str, int] = {**d, "a": 9}\n'
        'print(f["a"])\n'
        'g: dict[str, int] = {"a": 5, **d}\n'
        'print(g["a"])\n'
    )
    out, _, rc = compile_and_run(tmp_path, "dup_order", src)
    assert rc == 0 and out == b"9\n1\n"


def test_expression_position(tmp_path):
    src = 'd: dict[str, int] = {"a": 1}\nprint({**d, "x": 5}["x"])\n'
    out, _, rc = compile_and_run(tmp_path, "dup_expr", src)
    assert rc == 0 and out == b"5\n"


def test_multiple_sources(tmp_path):
    src = (
        'a: dict[str, int] = {"x": 1}\n'
        'b: dict[str, int] = {"y": 2}\n'
        "c: dict[str, int] = {**a, **b}\n"
        'print(c["x"], c["y"], len(c))\n'
    )
    out, _, rc = compile_and_run(tmp_path, "dup_multi", src)
    assert rc == 0 and out == b"1 2 2\n"


def test_source_dict_unmutated(tmp_path):
    src = 'd: dict[str, int] = {"a": 1}\ne: dict[str, int] = {**d, "b": 2}\nprint(len(d))\n'
    out, _, rc = compile_and_run(tmp_path, "dup_nomutate", src)
    assert rc == 0 and out == b"1\n"


def test_non_dict_source_fences():
    src = "xs: list[int] = [1]\nd: dict[str, int] = {**xs}\nprint(len(d))\n"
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
        assert b"dict unpacking takes a dict" in proc.stderr


def test_dict_union_operator(tmp_path):
    # `a | b` is the fresh-dict union the splat display spells: the right
    # overrides, the originals stay, the key order is left-then-right-only.
    src = (
        'x: dict[str, int] = {"a": 1, "shared": 10}\n'
        'y: dict[str, int] = {"b": 2, "shared": 99}\n'
        "z: dict[str, int] = x | y\n"
        'print(z["a"], z["b"], z["shared"], len(z))\n'
        'print(len(x), len(y), x["shared"])\n'
        "for k in z:\n"
        "    print(k)\n"
    )
    out, _, rc = compile_and_run(tmp_path, "dunion", src)
    assert rc == 0 and out == b"1 2 99 3\n2 2 10\na\nshared\nb\n"


def test_dict_copy_method(tmp_path):
    # dict.copy() is the one-source splat: the copy is a fresh dict, the
    # original does not see the copy's writes.
    src = (
        'd: dict[str, int] = {"a": 1}\n'
        "e: dict[str, int] = d.copy()\n"
        'e["b"] = 2\n'
        'print(d["a"], len(d), len(e), e["b"])\n'
    )
    out, _, rc = compile_and_run(tmp_path, "dcopy", src)
    assert rc == 0 and out == b"1 1 2 2\n"
