# SPDX-License-Identifier: Apache-2.0
"""CPython-shaped json error messages (issue #1620).

The decoder reports its syntax failures in CPython 3.14's vocabulary
(`Expecting value`, `Expecting property name enclosed in double quotes`,
the trailing-comma rows added in recent CPython) with the line, column
and absolute position counted in code points. The probes below run the
failure matrix through both the native binary and the pinned oracle and
byte-compare; the committed differential probe
`probes/differential/json_error_messages.py` is the AGENTS.md row.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run, oracle_run

ZIG = shutil.which("zig") is not None

MATRIX = """
import json

cases: list[str] = [
    "{x}", "{", "", "{]", '{"a"}', '{"a":}', '{"a":1,}', "[1,]", "[1", '{"a":1',
    '{"a":1}x', '"abc', '"a\\\\qb"', '[1e]', '[+1]', '[01]', 'tru', '[truex]',
    '{"a" 1}', 'na', '[1 2]', '"\\\\u12"', '[.5]', '[-]', '{"a":1,  }', '{,}', '[,]',
    '  ', '{"a":1 ,}', '[1 ,]', '[1,2,]', '"ab\\x01c"', 'NaN', 'Infinity', '-Infinity',
    '[NaN]', '[1e+]', '{"a":1,,}', '"é\\\\q"', 'é{', '[é]', '{"é" 1}', ' \\n\\n x',
    '\\t{]', '{"a":1}é', '{"a":1,', '{"a"', '{"a":', '[1.', '"ab\\\\', '"a\\\\u12',
    '{"a":1 ', '[1 ', '-', '{"a', '[', 'x', '{"a": tru}', '[tru]', '[1.5e3]',
    '{"b": [1, {"c": null}], "d": 2.5}', '0', '-12', '1e10', '0.5', '"\\\\ud800\\\\udc00"',
]
for text in cases:
    try:
        result: object = json.loads(text)
        print(json.dumps(result))
    except json.JSONDecodeError as e:
        print("err", e)
    except ValueError as e:
        print("value-err", e)
"""


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_error_messages_match_cpython(tmp_path: Path) -> None:
    got = compile_and_run(tmp_path, "json_error_matrix.py", MATRIX)
    want = oracle_run(tmp_path, "json_error_matrix.py", MATRIX)
    assert got == want
