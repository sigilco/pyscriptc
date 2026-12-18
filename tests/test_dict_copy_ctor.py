# SPDX-License-Identifier: Apache-2.0
"""dict(d): the shallow copy constructor over statically typed dicts.
Keys and values are shared exactly the way copy.copy memcpy's them, so
a mutation through a shared mutable value is visible in both and a
write to the copy's own keys is not."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run, oracle_run

ZIG = shutil.which("zig") is not None

PROBES = {
    "copy_independence_and_sharing": (
        """
def main() -> None:
    base: dict[str, int] = {"a": 1, "b": 2}
    copied = dict(base)
    copied["c"] = 3
    print(base)
    print(copied)
    nested: dict[str, list[int]] = {"x": [1, 2]}
    shallow = dict(nested)
    shallow["x"].append(3)
    print(nested)
    print(shallow)
    ints: dict[int, str] = {1: "one", 2: "two"}
    icopy = dict(ints)
    icopy[3] = "three"
    print(ints)
    print(icopy)
    empty: dict[str, int] = {}
    ecopy = dict(empty)
    print(ecopy)
    print(len(ecopy))

main()
"""
    ),
}


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
@pytest.mark.parametrize("name", sorted(PROBES))
def test_dict_copy_ctor(tmp_path: Path, name: str) -> None:
    stdout, stderr, code = compile_and_run(tmp_path, name + ".py", PROBES[name])
    want_out, want_err, want_code = oracle_run(tmp_path, name + ".py", PROBES[name])
    assert (stdout, stderr, code) == (want_out, want_err, want_code)
