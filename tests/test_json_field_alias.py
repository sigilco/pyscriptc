# SPDX-License-Identifier: Apache-2.0
"""`Field(alias=...)` renames the wire key both directions (issue #1838).

The parse table matches the alias and the model writer writes it, since both
walk the same table; the python-side attribute keeps the field name either
way. The parse is alias-only, pydantic's default: a document keyed by the
field name leaves the field absent.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ROOT
from tests.test_runtime_divergences import compile_and_run

ZIG = shutil.which("zig") is not None

MODEL = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

@dataclass
class User:
    name: str
    age: Annotated[int, Field(alias="userAge")]

%s
"""


def run_case(tmp_path: Path, name: str, body: str) -> tuple[bytes, bytes, int]:
    return compile_and_run(tmp_path, name, MODEL % body)


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_alias_key_parses_into_the_field(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "parse.py",
        'u = typed_loads(User, \'{"name": "ada", "userAge": 36}\')\nprint(u.name, u.age)\n',
    )
    assert got[0] == b"ada 36\n"
    assert got[2] == 0


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_dumps_writes_the_alias(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "dumps.py",
        'u = typed_loads(User, \'{"name": "ada", "userAge": 36}\')\nprint(typed_dumps(u))\n',
    )
    assert got[0] == b'{"name": "ada", "userAge": 36}\n'


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_field_name_key_leaves_the_field_absent(tmp_path: Path) -> None:
    """The parse is alias-only, pydantic's default: a document keyed `age`
    has no `userAge`, so the required field is absent."""
    got = run_case(
        tmp_path,
        "absent.py",
        "try:\n"
        '    u = typed_loads(User, \'{"name": "ada", "age": 36}\')\n'
        '    print("parsed")\n'
        "except ValueError:\n"
        '    print("rejected")\n',
    )
    assert got[0] == b"rejected\n"


def test_colliding_aliases_fence(tmp_path: Path) -> None:
    source = (
        "import json\n"
        "from pyscriptc import typed_loads, typed_dumps\n"
        "from pyscriptc import typed_loads, typed_dumps\n"
        "from dataclasses import dataclass\n"
        "from typing import Annotated\n"
        "@dataclass\n"
        "class User:\n"
        '    a: Annotated[int, Field(alias="x")]\n'
        '    b: Annotated[int, Field(alias="x")]\n'
        "u = typed_loads(User, '{\"x\": 1}')\n"
        "print(u.a)\n"
    )
    path = tmp_path / "case.py"
    path.write_text(source, encoding="utf-8")
    import os

    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--emit", "bin", "-o", str(tmp_path / "case.bin")],
        cwd=ROOT,
        env=env,
        capture_output=True,
    )
    assert proc.returncode != 0
    assert b"share the wire name 'x'" in proc.stderr


def test_alias_and_constraints_compose(tmp_path: Path) -> None:
    """`Field(alias=..., ge=...)` carries both: the parse matches the alias
    and the constraint still validates."""
    if not ZIG:
        pytest.skip("zig not on PATH")
    model = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

@dataclass
class User:
    name: str
    age: Annotated[int, Field(alias="userAge", ge=0)]

%s
"""
    got = compile_and_run(
        tmp_path,
        "compose.py",
        model % 'u = typed_loads(User, \'{"name": "ada", "userAge": 5}\')\nprint(u.age)\n',
    )
    assert got[0] == b"5\n"
    got2 = compile_and_run(
        tmp_path,
        "composebad.py",
        model % 'u = typed_loads(User, \'{"name": "ada", "userAge": -5}\')\nprint("reached")\n',
    )
    assert b"violates the ge constraint" in got2[1]
    assert b"reached" not in got2[0]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_nested_model_alias(tmp_path: Path) -> None:
    model = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

@dataclass
class Inner:
    val: Annotated[int, Field(alias="v")]

@dataclass
class Outer:
    inner: Inner
    tag: str

%s
"""
    got = compile_and_run(
        tmp_path,
        "nested.py",
        model % 'o = typed_loads(Outer, \'{"inner": {"v": 7}, "tag": "t"}\')\n'
        "print(o.inner.val, o.tag)\nprint(typed_dumps(o))\n",
    )
    assert got[0] == b'7 t\n{"inner": {"v": 7}, "tag": "t"}\n'


ALIAS_DEFAULT = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

@dataclass
class Cfg:
    mode: Annotated[str, Field(alias="runMode")] = "a-much-longer-default"
    count: int = 0

%s
"""


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_aliased_str_field_with_default_populates_from_the_wire(tmp_path: Path) -> None:
    """The wire-name length must survive the default branch rebinding the
    bytes variable at table emission — the key `runMode` and the default
    differ in length, so a table keyed on the default's length never
    matches and the field silently stays at its default."""
    got = compile_and_run(
        tmp_path,
        "aliased_default.py",
        ALIAS_DEFAULT
        % (
            'c = typed_loads(Cfg, \'{"runMode": "hi", "count": 3}\')\n'
            "print(c.mode, c.count)\n"
            "c2 = typed_loads(Cfg, '{\"count\": 1}')\n"
            "print(c2.mode, c2.count)\n"
        ),
    )
    assert got[0] == b"hi 3\na-much-longer-default 1\n"
    assert got[2] == 0
