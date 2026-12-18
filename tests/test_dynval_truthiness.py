# SPDX-License-Identifier: Apache-2.0
"""Truthiness of the tagged dynamic value: `if v:`, `while v:`, unary
`not v` and same-type/mixed `and`/`or` joins over `json.loads` arms ride
the runtime's ps_dyn_truth dispatch. Each probe compiles with the
worktree's own pyscriptc and byte-compares stdout, stderr and the exit
code against the pinned CPython oracle running the same source."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run, oracle_run

ZIG = shutil.which("zig") is not None

PROBES = {
    # Conditions, unary not and same-type and/or over a json object.
    "cond_and_joins": (
        """
import json

def main() -> None:
    data: dict[str, object] = json.loads('{"a": 1, "b": [1, 2], "c": "", "d": null, "e": 0.5}')
    va: object = data["a"]
    vb: object = data["b"]
    vc: object = data["c"]
    vd: object = data["d"]
    ve: object = data["e"]
    if va:
        print("a truthy")
    else:
        print("a falsy")
    if vc:
        print("c truthy")
    else:
        print("c falsy")
    if not vd:
        print("d falsy")
    x = va or vb
    print(json.dumps(x))
    y = vc or vb
    print(json.dumps(y))
    z = vc and va
    print(json.dumps(z))
    w = va and ve
    print(json.dumps(w))
    n = 0
    while n < 2:
        if vb:
            n = n + 1
        else:
            n = n + 10
    print("done")

main()
"""
    ),
    # Every arm of the tagged union dispatches its own truthiness, and a
    # dynval joins a bool operand inside a condition.
    "arm_dispatch": (
        """
import json

def main() -> None:
    empty_list: object = json.loads("[]")
    full_list: object = json.loads("[0]")
    empty_dict: object = json.loads("{}")
    zero_float: object = json.loads("0.0")
    false_val: object = json.loads("false")
    empty_str: object = json.loads('""')
    if empty_list:
        print("empty-list truthy")
    else:
        print("empty-list falsy")
    if full_list:
        print("full-list truthy")
    else:
        print("full-list falsy")
    if empty_dict:
        print("empty-dict truthy")
    else:
        print("empty-dict falsy")
    if zero_float:
        print("zero-float truthy")
    else:
        print("zero-float falsy")
    if false_val:
        print("false truthy")
    else:
        print("false falsy")
    if not empty_str:
        print("empty-str falsy")
    multi = empty_list or empty_dict or full_list
    print(json.dumps(multi))
    chain = full_list and false_val and empty_str
    print(json.dumps(chain))
    if full_list and not empty_list:
        print("cond-chain")
    while zero_float:
        print("never")
    print("while-done")

main()
"""
    ),
}


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
@pytest.mark.parametrize("name", sorted(PROBES))
def test_dynval_truthiness(tmp_path: Path, name: str) -> None:
    stdout, stderr, code = compile_and_run(tmp_path, name + ".py", PROBES[name])
    want_out, want_err, want_code = oracle_run(tmp_path, name + ".py", PROBES[name])
    assert (stdout, stderr, code) == (want_out, want_err, want_code)
