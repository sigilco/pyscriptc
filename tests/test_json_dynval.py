# SPDX-License-Identifier: Apache-2.0
"""The JSON codec over the tagged dynamic value (issue #1267).

`json.loads` under a `dict[str, object]`, `list[object]` or bare `object`
annotation builds the tagged cells instead of checking a shape,
`json.dumps` walks them back with the typed writer's flag word, and
`print` reads the arms the way CPython's `str()` does. Each probe
compiles with the worktree's own `pyscriptc`, runs the native binary,
and byte-compares stdout, stderr and the exit code against the pinned
CPython 3.14 interpreter running the same source. The committed
differential probe `probes/differential/json_dynval_roundtrip.py` is the
AGENTS.md differential-probe row for the lowering, and
`json_dynval_owned_narrowing.py` pins the repeated owned-read boundary; the
tests here are the pinned-oracle replay of the same surface.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ROOT, write_case
from tests.test_runtime_divergences import compile_and_run, oracle_run

ZIG = shutil.which("zig") is not None


def fence(tmp_path: Path, name: str, source: str) -> bytes:
    """Compile `source`, return the compiler's stderr (a fence is a nonzero exit)."""
    path = write_case(tmp_path, name + ".py", source)
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "-o", str(tmp_path / name)],
        cwd=ROOT,
        capture_output=True,
        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")},
    )
    assert proc.returncode != 0
    return proc.stderr


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
@pytest.mark.parametrize(
    "name, source",
    sorted(
        {
            # The issue's scenario: a JSON-RPC-shaped payload into
            # dict[str, object], printed.
            "loads_dict_object": (
                """
import json

def main() -> None:
    msg: dict[str, object] = json.loads('{"id":1,"method":"x","params":{"a":1}}')
    print(msg)

main()
"""
            ),
            # Every arm of the sum through loads, dumps and print.
            "loads_all_arms": (
                """
import json

d: dict[str, object] = json.loads(
    '{"a": 1, "b": "two", "c": 2.5, "d": true, "e": null, "f": [1, "x", null], "g": {"h": 3}}'
)
print(d)
print(json.dumps(d))
print(json.dumps(d, sort_keys=True))
print(json.dumps(d, indent=2))

s: object = json.loads('"strval"')
print(s)
n: object = json.loads("null")
print(n)
print(json.dumps(n))
f: object = json.loads("2.25")
print(f)
print(json.dumps(f))
t: object = json.loads("true")
print(t)
lst: object = json.loads('[1, "a", null, true]')
print(lst)
print(json.dumps(lst))
"""
            ),
            # A display annotated dict[str, object] rides the same dump and
            # print rows as the parsed map.
            "display_dump": (
                """
import json

built: dict[str, object] = {"x": 1, "y": "two", "z": None}
print(built)
print(json.dumps(built))

xs: list[object] = [1, "a", None, True]
print(xs)
print(json.dumps(xs))
"""
            ),
            # Iteration over a dynamic list yields the arms (issue #1660).
            "for_over_dyn_list": (
                """
import json

rows = json.loads('[{"a": 1}, {"a": 2}]')
if isinstance(rows, list):
    for row in rows:
        print(row)

xs = json.loads('[1, "a", null]')
if isinstance(xs, list):
    for x in xs:
        print(x)
"""
            ),
            # len() of a dynamic value dispatches on the arm (issue #1661).
            "len_of_dynval": (
                """
import json

obj = json.loads('{"a": 1, "b": 2}')
print(len(obj))
lst = json.loads('[1, 2, 3]')
print(len(lst))
s = json.loads('"héllo"')
print(len(s))
"""
            ),
            # The runtime tag test narrows the arm after the parse.
            "loads_narrow": (
                """
import json

flat: dict[str, object] = json.loads('{"k": 7}')
v = flat.get("k")
if isinstance(v, int):
    print("int", v)

s: object = json.loads('"strval"')
if isinstance(s, str):
    print("str arm")

def walk(msg: dict[str, object]) -> int:
    total = 0
    for k in msg:
        item = msg.get(k)
        if isinstance(item, int):
            total = total + 1
        if isinstance(item, str):
            total = total + 10
        if isinstance(item, dict):
            total = total + 100
    return total

print(walk(json.loads('{"a": 1, "b": "two", "c": {"d": 4}}')))
"""
            ),
            # A narrowed string member is an owned read: repeated uses must
            # not consume the dynamic cell's own backing reference.
            "loads_narrowed_str_twice": (
                """
import json

def validate(value: object) -> int:
    if not isinstance(value, dict):
        return 0
    country = value.get("country")
    if not isinstance(country, str):
        return 0
    first = len(country)
    second = len(country)
    if first != second:
        return 0
    return 1

print(validate(json.loads('{"country":"es"}')))
"""
            ),
            # The error rows: a malformed document and trailing text raise
            # the same ValueError the typed loads path raises.
            "loads_errors": (
                """
import json

try:
    bad: dict[str, object] = json.loads('{"a": }')
    print("no error", bad)
except ValueError:
    print("caught malformed")

try:
    trail: object = json.loads("{} {}")
    print("no error", trail)
except ValueError:
    print("caught trailing")

try:
    nested: object = json.loads('{"a": [1, {"b": ]}]}')
    print("no error", nested)
except ValueError:
    print("caught nested")
"""
            ),
            # CPython's parse rule: an integral literal is the int arm, a
            # real literal (fraction or exponent) the float arm. A
            # too-wide integer stays the int arm in CPython (its json
            # grows a big int) and is the divergence the design note
            # records; this replay covers the in-range shapes and the
            # i64-boundary values on both sides.
            "loads_number_arms": (
                """
import json

a: object = json.loads("42")
print(a)
b: object = json.loads("42.0")
print(b)
c: object = json.loads("1e3")
print(c)
d: object = json.loads("-7")
print(d)
e: object = json.loads("-2.5e-3")
print(e)
print(json.dumps(a), json.dumps(b), json.dumps(c), json.dumps(d), json.dumps(e))
big: object = json.loads("9223372036854775807")
print(big)
small: object = json.loads("-9223372036854775808")
print(small)
"""
            ),
            # Dynamic equality: scalar arms compare across bool/int/float
            # the way CPython's numeric equality does, containers recurse,
            # and a literal on either side boxes under the comparison.
            "dyn_equality": (
                """
import json

P: dict[str, object] = json.loads('{"a":{"b":[1,2]},"skills":["./"],"n":1,"f":1.5,"ok":true,"s":"x","empty":[]}')
print(P.get('s') == 'x')
print(P.get('s') != 'y')
print(P.get('n') == 1)
print(P.get('n') == 1.0)
print(P.get('ok') == 1)
print(P.get('ok') == True)
print(P.get('f') == 1.5)
print(P.get('skills') == ['./'])
print(P.get('a') == {'b': [1, 2]})
print(P.get('a') == {'b': [1, 3]})
print(P.get('empty') == [])
print(P.get('missing') == None)
print('x' == P.get('s'))
print(1 == P.get('n'))
print([] == P.get('empty'))
u = json.loads('[null, 2, "z"]')
if isinstance(u, list):
    print(u[0] == None)
    print(u[1] == 2.0)
    print(u[2] == 'z')
"""
            ),
            # An unannotated loads result is the dynamic sum itself: the
            # local infers the tagged value, print reads the arms, and
            # isinstance narrows at the use site. Nested Any inside a
            # container annotation is the same sum, because JSON cannot
            # produce a value outside it.
            "loads_unannotated_and_any": (
                """
import json
from typing import Any

a = json.loads('{"x":[1,"s",null,true]}')
print(a)
if isinstance(a, dict):
    print(a.get('x'))
c: dict[str, Any] = json.loads('{"x":[1,"s",null,true]}')
print(c)
print(json.dumps(c))
xs: list[Any] = json.loads('[1,"s",null,false]')
print(xs)
"""
            ),
        }.items(),
    ),
)
def test_matches_cpython(tmp_path: Path, name: str, source: str) -> None:
    got = compile_and_run(tmp_path, name + ".py", source)
    want = oracle_run(tmp_path, name + ".py", source)
    assert got == want


FENCES = {
    # bytes has no arm in the sum and no JSON literal; the display fence
    # keeps holding (issue #1226's sum excludes it).
    "list_bool_value": "import json\nxs: list[bool] = json.loads('[true]')\nprint(xs)\n",
    "int_key_dict": "import json\nd: dict[int, object] = json.loads('{\"a\": 1}')\nprint(d)\n",
}


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
@pytest.mark.parametrize("name", sorted(FENCES))
def test_fences_hold(tmp_path: Path, name: str) -> None:
    """The shapes the sum does not carry keep their fences."""
    err = fence(tmp_path, name, FENCES[name])
    assert b"PS" in err
