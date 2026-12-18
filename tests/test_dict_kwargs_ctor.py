# SPDX-License-Identifier: Apache-2.0
"""dict(k=v, ...): the keyword constructor lowers as exactly the dict
display {"k": v} - string keys in written order, one entry per keyword,
the dynval boxing and the expect-driven value type included."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run, oracle_run

ZIG = shutil.which("zig") is not None

PROBES = {
    "heterogeneous_dynval_payload": (
        """
import json

def main() -> None:
    payload: dict[str, object] = dict(provider="nous", retries=3, active=True, note=None)
    print(json.dumps(payload, sort_keys=True))

main()
"""
    ),
    "homogeneous_ordered_nested": (
        """
def main() -> None:
    hom: dict[str, int] = dict(a=1, b=2)
    print(hom)
    ordered: dict[str, object] = dict(z=1, a=2, m=3)
    print(list(ordered))
    nested: dict[str, object] = dict(outer=dict(inner=1), tag="x")
    print(nested)
    x = dict(a=1, b=2)
    print(x)

main()
"""
    ),
}


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
@pytest.mark.parametrize("name", sorted(PROBES))
def test_dict_kwargs_ctor(tmp_path: Path, name: str) -> None:
    stdout, stderr, code = compile_and_run(tmp_path, name + ".py", PROBES[name])
    want_out, want_err, want_code = oracle_run(tmp_path, name + ".py", PROBES[name])
    assert (stdout, stderr, code) == (want_out, want_err, want_code)
