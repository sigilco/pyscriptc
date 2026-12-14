# SPDX-License-Identifier: Apache-2.0
"""`AfterValidator` custom validators weave after the typed parse (issue #1838).

A model field spelled `Annotated[int, AfterValidator(fn)]` runs the bare
module function over the parsed field value once the parse completes:
`u.field = fn(u.field)` in field order, so the validator transforms or
raises exactly like the language function it is. Slice 1 weaves the root
model only — a validator on a nested model fences honestly.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run

ZIG = shutil.which("zig") is not None

MODEL = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def positive(v: int) -> int:
    if v <= 0:
        raise ValueError("must be positive")
    return v

def shout(v: str) -> str:
    return v.upper()

@dataclass
class User:
    name: Annotated[str, AfterValidator(shout)]
    age: Annotated[int, AfterValidator(positive)]

%s
"""


def run_case(tmp_path: Path, name: str, body: str) -> tuple[bytes, bytes, int]:
    return compile_and_run(tmp_path, name, MODEL % body)


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_validator_transforms_the_field(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "transform.py",
        'u = typed_loads(User, \'{"name": "ada", "age": 36}\')\nprint(u.name, u.age)\n',
    )
    assert got[0] == b"ADA 36\n"
    assert got[2] == 0


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_validator_raise_propagates(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "raise.py",
        'u = typed_loads(User, \'{"name": "bob", "age": -3}\')\nprint("reached")\n',
    )
    assert b"must be positive" in got[1]
    assert b"reached" not in got[0]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_validator_caught_by_user_code(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "caught.py",
        "try:\n"
        '    u = typed_loads(User, \'{"name": "bob", "age": 0}\')\n'
        '    print("reached")\n'
        "except ValueError:\n"
        '    print("caught")\n',
    )
    assert got[0] == b"caught\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_plain_construction_does_not_validate(tmp_path: Path) -> None:
    """The validators are a typed-parse feature, matching the constraint
    slice: a plain dataclass construction does not run them."""
    got = run_case(
        tmp_path,
        "plain.py",
        'u = User(name="ada", age=-3)\nprint(u.name, u.age)\n',
    )
    assert got[0] == b"ada -3\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_field_order_is_the_weave_order(tmp_path: Path) -> None:
    """Validators run in field order: when both would raise, the first
    field's validator is the one that fires."""
    model = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def nope_str(v: str) -> str:
    raise ValueError("str-field-first")
    return v

def nope_int(v: int) -> int:
    raise ValueError("int-field-second")
    return v

@dataclass
class M:
    a: Annotated[str, AfterValidator(nope_str)]
    b: Annotated[int, AfterValidator(nope_int)]

%s
"""
    got = compile_and_run(
        tmp_path,
        "order.py",
        model % 'm = typed_loads(M, \'{"a": "x", "b": 1}\')\nprint("reached")\n',
    )
    assert b"str-field-first" in got[1]
    assert b"int-field-second" not in got[1]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_orjson_loads_weaves_the_same(tmp_path: Path) -> None:
    model = """
import orjson
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def shout(v: str) -> str:
    return v.upper()

@dataclass
class User:
    name: Annotated[str, AfterValidator(shout)]

%s
"""
    got = compile_and_run(
        tmp_path,
        "orjsoncase.py",
        model % 'u = typed_loads(User, b\'{"name": "ada"}\')\nprint(u.name)\n',
    )
    assert got[0] == b"ADA\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_nested_model_validator_fences(tmp_path: Path) -> None:
    model = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def positive(v: int) -> int:
    return v

@dataclass
class Inner:
    val: Annotated[int, AfterValidator(positive)]

@dataclass
class Outer:
    inner: Inner

%s
"""
    import os
    import subprocess
    import sys

    from tests.test_gates import ROOT

    path = tmp_path / "case.py"
    path.write_text(model % 'o = typed_loads(Outer, \'{"inner": {"val": 1}}\')\nprint(o.inner.val)\n', encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--emit", "bin", "-o", str(tmp_path / "case.bin")],
        cwd=ROOT,
        env=env,
        capture_output=True,
    )
    assert proc.returncode != 0
    assert b"nested model" in proc.stderr
