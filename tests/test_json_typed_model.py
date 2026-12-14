# SPDX-License-Identifier: Apache-2.0
"""The typed-parse model path (issue #1666): `json.loads` under a class
annotation parses the object directly into the class struct.

The walk builds no dynval tree and no intermediate map: keys dispatch
against the compile-time field table and values parse type-directed into
the struct slots. These tests pin the behavior contract: defaults applied
for absent numeric fields, extra keys skipped at any depth, missing
required fields and mistyped values raising the json ValueError family,
and the compile-time fences for the shapes outside the flat-scalar slice.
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

ENV = None

MODEL = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class User:
    name: str
    age: int
    score: float = 0.0
    active: bool = True

%s
"""


def run_case(tmp_path: Path, name: str, body: str) -> tuple[bytes, bytes, int]:
    return compile_and_run(tmp_path, name, MODEL % body)


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_flat_model_parse(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "flat.py",
        'u = typed_loads(User, \'{"name": "ada", "age": 36, "score": 9.5, "active": false}\')\n'
        "print(u.name, u.age, u.score, u.active)\n",
    )
    assert got[0] == b"ada 36 9.5 False\n"
    assert got[2] == 0


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_defaults_apply_for_absent_fields(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "defaults.py",
        'u = typed_loads(User, \'{"name": "bob", "age": 1}\')\nprint(u.name, u.age, u.score, u.active)\n',
    )
    assert got[0] == b"bob 1 0.0 True\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_keys_may_arrive_in_any_order(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "order.py",
        'u = typed_loads(User, \'{"active": false, "score": 1.5, "age": 2, "name": "zo"}\')\n'
        "print(u.name, u.age, u.score, u.active)\n",
    )
    assert got[0] == b"zo 2 1.5 False\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_extra_keys_are_skipped_at_any_depth(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "extra.py",
        'u = typed_loads(User, \'{"name": "ada", "age": 36, "x": [1, {"y": "q\\\\"q"}], "d": {"a": {"b": []}}}\')\n'
        "print(u.name, u.age)\n",
    )
    assert got[0] == b"ada 36\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_missing_required_field_raises(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "missing.py",
        "try:\n"
        '    u = typed_loads(User, \'{"name": "ada"}\')\n'
        '    print("no raise", u.age)\n'
        "except ValueError:\n"
        '    print("missing raises")\n',
    )
    assert got[0] == b"missing raises\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_wrong_value_type_raises(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "wrongtype.py",
        "try:\n"
        '    u = typed_loads(User, \'{"name": "ada", "age": "old"}\')\n'
        '    print("no raise")\n'
        "except ValueError:\n"
        '    print("mistyped raises")\n',
    )
    assert got[0] == b"mistyped raises\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_non_object_raises(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "nonobj.py",
        "try:\n"
        '    u = typed_loads(User, "[1, 2]")\n'
        '    print("no raise")\n'
        "except ValueError:\n"
        '    print("non-object raises")\n',
    )
    assert got[0] == b"non-object raises\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_malformed_json_raises(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "malformed.py",
        "try:\n"
        '    u = typed_loads(User, \'{"name": "ada",\')\n'
        '    print("no raise")\n'
        "except ValueError:\n"
        '    print("malformed raises")\n',
    )
    assert got[0] == b"malformed raises\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_empty_object_with_all_defaults(tmp_path: Path) -> None:
    body = (
        "import json\n"
        "from pyscriptc import typed_loads, typed_dumps\n"
        "from dataclasses import dataclass\n\n"
        "@dataclass\n"
        "class Opts:\n"
        "    level: int = 3\n"
        "    ratio: float = 1.5\n"
        "    on: bool = True\n\n"
        'o = typed_loads(Opts, "{}")\n'
        "print(o.level, o.ratio, o.on)\n"
    )
    got = compile_and_run(tmp_path, "empty.py", body)
    assert got[0] == b"3 1.5 True\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_whitespace_forms_parse(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "ws.py",
        'u = typed_loads(User, \'{  "name" :\\n\\t"ada" ,  "age" : 36 }\')\nprint(u.name, u.age)\n',
    )
    assert got[0] == b"ada 36\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_unicode_string_values_parse(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "uni.py",
        'u = typed_loads(User, \'{"name": "ad\\\\u00e0\\\\u4e16", "age": 1}\')\nprint(u.name, u.age)\n',
    )
    assert got[0] == "\u0061d\u00e0\u4e16 1\n".encode()


OPTMODEL = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Optional

@dataclass
class Cfg:
    name: str
    nick: Optional[str] = None
    level: Optional[int] = None
    ratio: Optional[float] = None
    on: Optional[bool] = None

%s
"""


def run_opt(tmp_path: Path, name: str, body: str) -> tuple[bytes, bytes, int]:
    return compile_and_run(tmp_path, name, OPTMODEL % body)


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_optional_scalars_parse_values(tmp_path: Path) -> None:
    got = run_opt(
        tmp_path,
        "optvals.py",
        'a = typed_loads(Cfg, \'{"name": "ada", "nick": "countess", "level": 3, "ratio": 1.5, "on": true}\')\n'
        "if a.nick is not None and a.level is not None and a.ratio is not None and a.on is not None:\n"
        "    print(a.nick, a.level, a.ratio, a.on)\n",
    )
    assert got[0] == b"countess 3 1.5 True\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_optional_null_is_none(tmp_path: Path) -> None:
    got = run_opt(
        tmp_path,
        "optnull.py",
        'b = typed_loads(Cfg, \'{"name": "bob", "nick": null, "level": null}\')\n'
        "print(b.nick is None, b.level is None, b.ratio is None, b.on is None)\n",
    )
    assert got[0] == b"True True True True\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_optional_absent_applies_the_none_default(tmp_path: Path) -> None:
    got = run_opt(
        tmp_path,
        "optabsent.py",
        'c = typed_loads(Cfg, \'{"name": "cy"}\')\nprint(c.nick is None, c.level is None)\n',
    )
    assert got[0] == b"True True\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_optional_zero_value_is_not_none(tmp_path: Path) -> None:
    got = run_opt(
        tmp_path,
        "optzero.py",
        'd = typed_loads(Cfg, \'{"name": "di", "level": 0, "ratio": 0.0, "on": false}\')\n'
        "print(d.level is None, d.ratio is None, d.on is None)\n",
    )
    assert got[0] == b"False False False\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_optional_required_without_default_still_raises(tmp_path: Path) -> None:
    body = (
        "import json\n"
        "from pyscriptc import typed_loads, typed_dumps\n"
        "from dataclasses import dataclass\n"
        "from typing import Optional\n\n"
        "@dataclass\n"
        "class Req:\n"
        "    name: str\n"
        "    nick: Optional[str]\n\n"
        "try:\n"
        '    r = typed_loads(Req, \'{"name": "ada"}\')\n'
        '    print("no raise")\n'
        "except ValueError:\n"
        '    print("missing optional-required raises")\n'
    )
    got = compile_and_run(tmp_path, "optreq.py", body)
    assert got[0] == b"missing optional-required raises\n"


def compile_error(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    import os

    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--emit", "bin", "-o", str(tmp_path / "x.bin")],
        cwd=ROOT,
        env=env,
        capture_output=True,
    )
    return proc.stderr.decode("utf-8", "replace")


def test_bool_list_field_is_fenced(tmp_path: Path) -> None:
    body = (
        "import json\n"
        "from pyscriptc import typed_loads, typed_dumps\n"
        "from dataclasses import dataclass\n\n"
        "@dataclass\n"
        "class Bag:\n"
        "    name: str\n"
        "    flags: list[bool]\n\n"
        'b = typed_loads(Bag, \'{"name": "a", "flags": []}\')\n'
        "print(b.name)\n"
    )
    err = compile_error(tmp_path, "boollistfield.py", body)
    assert "PS2002" in err and "list[bool]" in err


LISTMODEL = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass, field

@dataclass
class Bag:
    name: str
    tags: list[str]
    ids: list[int] = field(default_factory=list)
    scores: list[float] = field(default_factory=list)

%s
"""

NESTEDMODEL = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Address:
    street: str
    city: str
    zipcode: str

@dataclass
class User:
    name: str
    age: int
    address: Address

%s
"""


def test_list_fields_parse_into_seqs(tmp_path):
    body = (
        'b = typed_loads(Bag, \'{\\"name\\": \\"a\\", \\"tags\\": [\\"x\\", \\"y\\"], '
        '\\"ids\\": [1, 2], \\"scores\\": [1.5]}\')\n'
        "print(b.tags, b.ids, b.scores)\n"
    )
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_list", LISTMODEL % body)
    assert rc == 0, stderr
    assert stdout == b"['x', 'y'] [1, 2] [1.5]\n"


def test_list_field_factory_default(tmp_path):
    body = 'b = typed_loads(Bag, \'{\\"name\\": \\"a\\", \\"tags\\": []}\')\nprint(b.ids, b.scores)\n'
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_listdef", LISTMODEL % body)
    assert rc == 0, stderr
    assert stdout == b"[] []\n"


def test_required_list_field_missing_raises(tmp_path):
    body = (
        "try:\n"
        '    b = typed_loads(Bag, \'{\\"name\\": \\"a\\"}\')\n'
        "    print('no raise')\n"
        "except ValueError:\n"
        "    print('missing raises')\n"
    )
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_listmiss", LISTMODEL % body)
    assert rc == 0, stderr
    assert stdout == b"missing raises\n"


def test_list_element_type_mismatch_raises(tmp_path):
    body = (
        "try:\n"
        '    b = typed_loads(Bag, \'{\\"name\\": \\"a\\", \\"tags\\": [1]}\')\n'
        "    print('no raise')\n"
        "except ValueError:\n"
        "    print('mistyped element raises')\n"
    )
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_listbad", LISTMODEL % body)
    assert rc == 0, stderr
    assert stdout == b"mistyped element raises\n"


def test_nested_model_parses_recursively(tmp_path):
    body = (
        'u = typed_loads(User, \'{\\"name\\": \\"ada\\", \\"age\\": 36, '
        '\\"address\\": {\\"street\\": \\"1 Main\\", \\"city\\": \\"London\\", \\"zipcode\\": \\"123\\"}}\')\n'
        "print(u.name, u.address.street, u.address.city)\n"
    )
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_nested", NESTEDMODEL % body)
    assert rc == 0, stderr
    assert stdout == b"ada 1 Main London\n"


def test_nested_model_missing_field_raises(tmp_path):
    body = (
        "try:\n"
        '    u = typed_loads(User, \'{\\"name\\": \\"a\\", \\"age\\": 1, '
        '\\"address\\": {\\"street\\": \\"x\\", \\"city\\": \\"y\\"}}\')\n'
        "    print('no raise')\n"
        "except ValueError:\n"
        "    print('missing nested raises')\n"
    )
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_nestedmiss", NESTEDMODEL % body)
    assert rc == 0, stderr
    assert stdout == b"missing nested raises\n"


def test_nested_model_skips_extra_keys_at_depth(tmp_path):
    body = (
        'u = typed_loads(User, \'{\\"name\\": \\"ada\\", \\"age\\": 36, \\"address\\": '
        '{\\"street\\": \\"s\\", \\"city\\": \\"c\\", \\"zipcode\\": \\"z\\", '
        '\\"junk\\": [1, {\\"deep\\": true}]}}\')\n'
        "print(u.address.zipcode)\n"
    )
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_nestedextra", NESTEDMODEL % body)
    assert rc == 0, stderr
    assert stdout == b"z\n"


def test_constraint_ge_raises_on_violation(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(ge: int = 0, le: int = 0, min_length: int = 0) -> int:
    return 0

@dataclass
class User:
    age: Annotated[int, Field(ge=0, le=150)]
    name: str

u = typed_loads(User, '{"age": 36, "name": "a"}')
print(u.age)
try:
    bad = typed_loads(User, '{"age": -1, "name": "a"}')
    print("no raise")
except ValueError:
    print("ge raises")
try:
    bad2 = typed_loads(User, '{"age": 200, "name": "a"}')
    print("no raise2")
except ValueError:
    print("le raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_cge", source)
    assert rc == 0, stderr
    assert stdout == b"36\nge raises\nle raises\n"


def test_constraint_min_length_on_str(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(min_length: int = 0) -> int:
    return 0

@dataclass
class Rec:
    name: Annotated[str, Field(min_length=1)]

r = typed_loads(Rec, '{"name": "x"}')
print(r.name)
try:
    bad = typed_loads(Rec, '{"name": ""}')
    print("no raise")
except ValueError:
    print("minlen raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_cminlen", source)
    assert rc == 0, stderr
    assert stdout == b"x\nminlen raises\n"


def test_constraint_float_bounds(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(ge: float = 0.0, lt: float = 0.0) -> int:
    return 0

@dataclass
class M:
    score: Annotated[float, Field(ge=0.0, lt=10.0)]

m = typed_loads(M, '{"score": 9.5}')
print(m.score)
try:
    bad = typed_loads(M, '{"score": 10.0}')
    print("no raise")
except ValueError:
    print("lt raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_cfloat", source)
    assert rc == 0, stderr
    assert stdout == b"9.5\nlt raises\n"


def test_constraint_on_nested_model_field(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(ge: int = 0) -> int:
    return 0

@dataclass
class Inner:
    x: Annotated[int, Field(ge=1)]

@dataclass
class Outer:
    inner: Inner

o = typed_loads(Outer, '{"inner": {"x": 5}}')
print(o.inner.x)
try:
    bad = typed_loads(Outer, '{"inner": {"x": 0}}')
    print("no raise")
except ValueError:
    print("nested constraint raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_cnested", source)
    assert rc == 0, stderr
    assert stdout == b"5\nnested constraint raises\n"


def test_constraint_optional_field_checks_only_present(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated, Optional

def Field(ge: int = 0) -> int:
    return 0

@dataclass
class Rec:
    name: str
    level: Annotated[Optional[int], Field(ge=1)] = None

a = typed_loads(Rec, '{"name": "x"}')
print(a.level is None)
b = typed_loads(Rec, '{"name": "x", "level": 3}')
print(b.level)
try:
    bad = typed_loads(Rec, '{"name": "x", "level": 0}')
    print("no raise")
except ValueError:
    print("opt constraint raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_copt", source)
    assert rc == 0, stderr
    assert stdout == b"True\n3\nopt constraint raises\n"


def test_unknown_field_constraint_fences(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(multiple_of: int = 0) -> int:
    return 0

@dataclass
class Rec:
    name: Annotated[str, Field(multiple_of=2)]

r = typed_loads(Rec, '{"name": "abc"}')
print(r.name)
"""
    err = compile_error(tmp_path, "cfence.py", source)
    assert "PS2002" in err and "multiple_of" in err


def test_literal_field_membership(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Literal

@dataclass
class Rec:
    role: Literal["admin", "user"]
    name: str

r = typed_loads(Rec, '{"role": "admin", "name": "x"}')
print(r.role)
r2 = typed_loads(Rec, '{"role": "user", "name": "y"}')
print(r2.role)
try:
    bad = typed_loads(Rec, '{"role": "superadmin", "name": "z"}')
    print("no raise")
except ValueError:
    print("literal raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_literal", source)
    assert rc == 0, stderr
    assert stdout == b"admin\nuser\nliteral raises\n"


def test_literal_int_field(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Literal

@dataclass
class Rec:
    level: Literal[1, 2, 3]
    name: str

r = typed_loads(Rec, '{"level": 2, "name": "x"}')
print(r.level)
try:
    bad = typed_loads(Rec, '{"level": 9, "name": "x"}')
    print("no raise")
except ValueError:
    print("int literal raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_litint", source)
    assert rc == 0, stderr
    assert stdout == b"2\nint literal raises\n"


def test_literal_in_annotated_composition(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated, Literal

def Field(min_length: int = 0) -> int:
    return 0

@dataclass
class Rec:
    role: Annotated[Literal["a", "b"], Field(min_length=1)]

r = typed_loads(Rec, '{"role": "a"}')
print(r.role)
try:
    bad = typed_loads(Rec, '{"role": "c"}')
    print("no raise")
except ValueError:
    print("annotated literal raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_litanno", source)
    assert rc == 0, stderr
    assert stdout == b"a\nannotated literal raises\n"


def test_constraint_pattern_hit_and_miss(tmp_path):
    source = r"""
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(pattern: str = "") -> int:
    return 0

@dataclass
class User:
    email: Annotated[str, Field(pattern=r"^[\w.]+@[\w.]+$")]

u = typed_loads(User, '{"email": "a@b.com"}')
print(u.email)
try:
    bad = typed_loads(User, '{"email": "not-an-email"}')
    print("no raise")
except ValueError:
    print("pattern raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_cpat", source)
    assert rc == 0, stderr
    assert stdout == b"a@b.com\npattern raises\n"


def test_constraint_pattern_search_semantics(tmp_path):
    # pydantic's pattern is a search, not a fullmatch: an unanchored
    # pattern hits anywhere in the value.
    source = r"""
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(pattern: str = "") -> int:
    return 0

@dataclass
class Rec:
    code: Annotated[str, Field(pattern=r"[0-9]+")]

r = typed_loads(Rec, '{"code": "ab12cd"}')
print(r.code)
try:
    bad = typed_loads(Rec, '{"code": "abcd"}')
    print("no raise")
except ValueError:
    print("pattern raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_csearch", source)
    assert rc == 0, stderr
    assert stdout == b"ab12cd\npattern raises\n"


def test_constraint_pattern_on_optional_field(tmp_path):
    source = r"""
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(pattern: str = "") -> int:
    return 0

@dataclass
class Rec:
    tag: Annotated[str | None, Field(pattern=r"^[a-z]+$")] = None

r = typed_loads(Rec, '{"tag": "abc"}')
print(r.tag)
absent = typed_loads(Rec, '{}')
print(absent.tag)
try:
    bad = typed_loads(Rec, '{"tag": "ABC"}')
    print("no raise")
except ValueError:
    print("pattern raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_cpatopt", source)
    assert rc == 0, stderr
    assert stdout == b"abc\nNone\npattern raises\n"


def test_str_default_applies_when_absent(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class User:
    role: str = "user"
    age: int = 0

u = typed_loads(User, '{"age": 3}')
print(u.role, u.age)
u2 = typed_loads(User, '{"role": "admin", "age": 5}')
print(u2.role, u2.age)
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_strdef", source)
    assert rc == 0, stderr
    assert stdout == b"user 3\nadmin 5\n"


def test_optional_nested_model(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Pet:
    kind: str
    age: int

@dataclass
class User:
    name: str
    pet: Pet | None = None

u = typed_loads(User, '{"name": "x", "pet": {"kind": "cat", "age": 2}}')
if u.pet is not None:
    print(u.pet.kind, u.pet.age)
u2 = typed_loads(User, '{"name": "y"}')
print(u2.pet)
u3 = typed_loads(User, '{"name": "z", "pet": null}')
print(u3.pet)
print(typed_dumps(u))
print(typed_dumps(u2))
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_optnest", source)
    assert rc == 0, stderr
    assert stdout == (
        b'cat 2\nNone\nNone\n{"name": "x", "pet": {"kind": "cat", "age": 2}}\n{"name": "y", "pet": null}\n'
    )


def test_optional_nested_constraints_fire(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(ge: int = 0) -> int:
    return 0

@dataclass
class Pet:
    age: Annotated[int, Field(ge=0)]

@dataclass
class User:
    name: str
    pet: Pet | None = None

u = typed_loads(User, '{"name": "x", "pet": {"age": 2}}')
print("ok")
u2 = typed_loads(User, '{"name": "y"}')
print("absent ok")
try:
    bad = typed_loads(User, '{"name": "z", "pet": {"age": -1}}')
    print("no raise")
except ValueError:
    print("nested constraint raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_optnestc", source)
    assert rc == 0, stderr
    assert stdout == b"ok\nabsent ok\nnested constraint raises\n"


def test_optional_nested_nonnone_default_fences(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Pet:
    age: int

@dataclass
class User:
    pet: Pet | None = Pet(age=1)

u = typed_loads(User, "{}")
print(u.pet)
"""
    err = compile_error(tmp_path, "optnestdef.py", source)
    assert "PS2002" in err


def test_list_of_model_roundtrip(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Item:
    name: str
    qty: int

@dataclass
class Order:
    id: str
    items: list[Item]

o = typed_loads(Order, '{"id": "A1", "items": [{"name": "x", "qty": 2}, {"name": "y", "qty": 3}]}')
print(o.items[0].name)
print(o.items[1].qty)
print(len(o.items))
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_listmodel", source)
    assert rc == 0, stderr
    assert stdout == b"x\n3\n2\n"


def test_list_of_model_empty(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Item:
    name: str

@dataclass
class Order:
    items: list[Item]

o = typed_loads(Order, '{"items": []}')
print(len(o.items))
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_listempty", source)
    assert rc == 0, stderr
    assert stdout == b"0\n"


def test_list_of_model_type_error_raises(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Item:
    qty: int

@dataclass
class Order:
    items: list[Item]

try:
    o = typed_loads(Order, '{"items": [{"qty": "no"}]}')
    print("no raise")
except ValueError:
    print("raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_model_listbad", source)
    assert rc == 0, stderr
    assert stdout == b"raises\n"


def test_list_of_optional_model_fences(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Item:
    name: str

@dataclass
class Order:
    items: list[Item | None]

o = typed_loads(Order, '{"items": []}')
"""
    err = compile_error(tmp_path, "json_model_listoptfence", source)
    assert "PS" in err


def test_root_list_of_models_parses_elementwise(tmp_path):
    """The root `list[Model]` parse: every array element is its own
    document object — fresh struct, defaults applied — and the answer is
    the list of models the annotation spells (the FastAPI
    `response_model=list[X]` shape)."""
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class User:
    name: str
    age: int
    score: float = 0.0

users = typed_loads(list[User], '[{"name": "a", "age": 1}, {"name": "b", "age": 2, "score": 4.5}]')
for u in users:
    print(u.name, u.age, u.score)
empty = typed_loads(list[User], '[]')
print(len(empty))
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_rootlist", source)
    assert rc == 0, stderr
    assert stdout == b"a 1 0.0\nb 2 4.5\n0\n"


def test_root_list_of_models_round_trips_through_dumps(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class User:
    name: str
    age: int

users = typed_loads(list[User], '[{"name": "a", "age": 1}]')
print(typed_dumps(users))
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_rootlist_dump", source)
    assert rc == 0, stderr
    assert stdout == b'[{"name": "a", "age": 1}]\n'


def test_root_list_element_constraints_apply(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Annotated

def Field(**kwargs: object) -> object:
    return kwargs

@dataclass
class User:
    name: str
    age: Annotated[int, Field(ge=0, le=150)]

try:
    users = typed_loads(list[User], '[{"name": "a", "age": 1}, {"name": "b", "age": 200}]')
    print("no raise")
except ValueError as e:
    print("raises", e)
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_rootlist_constr", source)
    assert rc == 0, stderr
    assert stdout == b"raises JSON field 'age' violates the le constraint\n"


def test_root_list_missing_required_field_raises(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class User:
    name: str
    age: int

try:
    users = typed_loads(list[User], '[{"name": "a", "age": 1}, {"age": 2}]')
    print("no raise")
except ValueError:
    print("raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_rootlist_missing", source)
    assert rc == 0, stderr
    assert stdout == b"raises\n"


def test_root_list_non_array_input_raises(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class User:
    name: str

try:
    users = typed_loads(list[User], '{"name": "a"}')
    print("no raise")
except ValueError:
    print("raises")
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_rootlist_notarray", source)
    assert rc == 0, stderr
    assert stdout == b"raises\n"


def test_root_list_bytes_input_parses(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class User:
    name: str

users = typed_loads(list[User], b'[{"name": "a"}]')
print(users[0].name)
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_rootlist_bytes", source)
    assert rc == 0, stderr
    assert stdout == b"a\n"


def test_unread_module_binding_fences_the_constant_verdict_not_the_scan_order(tmp_path):
    # Issue #1670: a typed-parse binding that is the module's only
    # non-definition text cannot lower (assignments alone do not make a
    # script), but the fence must be the honest constant verdict — before the
    # fix the scan fired the typed-parse gate against the not-yet-collected
    # class table and lied that the class is not lowered.
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Rec:
    name: str

r = typed_loads(Rec, '{"name": "abc"}')
"""
    err = compile_error(tmp_path, "unread.py", source)
    assert "PS2002" in err and "must be a constant" in err
    assert "does not lower" not in err


def test_unread_module_root_list_binding_fences_the_same(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Rec:
    name: str

r = typed_loads(list[Rec], '[{"name": "abc"}]')
"""
    err = compile_error(tmp_path, "unreadlist.py", source)
    assert "PS2002" in err and "must be a constant" in err
    assert "does not lower" not in err


def test_module_binding_with_script_text_still_parses(tmp_path):
    # The positive control for the scan-order fix: with any real script
    # statement the module is a script, the binding relowers inside the entry
    # against the collected class table, and the parse runs at module init.
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Rec:
    name: str

r = typed_loads(Rec, '{"name": "abc"}')
print("alive")
"""
    out, err, rc = compile_and_run(tmp_path, "scripted.py", source)
    assert rc == 0
    assert out == b"alive\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_model_list_field_factory_default_fills_when_absent(tmp_path: Path) -> None:
    """A list-of-model field with default_factory=list fills the empty list
    when the key is absent - the branch ordering in the field-table builder
    silently dropped the factory row for model lists (the field stayed
    required and the parse raised on valid input)."""
    got = run_case(
        tmp_path,
        "listmodel_factory_default",
        """
from dataclasses import field

@dataclass
class Item:
    id: int

@dataclass
class Box:
    name: str
    items: list[Item] = field(default_factory=list)

def main() -> int:
    a = typed_loads(Box, '{"name": "x"}')
    print(len(a.items))
    b = typed_loads(Box, '{"name": "y", "items": [{"id": 3}]}')
    print(len(b.items), b.items[0].id)
    return 0
""",
    )
    assert got[0] == b"0\n1 3\n0\n", got


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_nested_model_field_defaults_apply_inside_the_child(tmp_path: Path) -> None:
    """Field defaults fill inside nested child objects, not only at the
    root: the child parse sites zeroed the struct and walked it without
    applying the defaults table, so an absent defaulted field inside a
    nested model stayed zeroed - a null seq pointer for a list, which a
    later len() dereferenced."""
    got = run_case(
        tmp_path,
        "nested_defaults",
        """
from dataclasses import field

@dataclass
class Inner:
    role: str
    tags: list[str] = field(default_factory=list)
    score: int = 7

@dataclass
class Outer:
    index: int
    message: Inner

def main() -> int:
    a = typed_loads(Outer, '{"index": 0, "message": {"role": "x"}}')
    print(len(a.message.tags), a.message.score)
    return 0
""",
    )
    assert got[0] == b"0 7\n0\n", got


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_list_of_model_elements_apply_their_defaults(tmp_path: Path) -> None:
    """The element structs of a model-list field fill defaults too - the
    third child parse site with the same gap."""
    got = run_case(
        tmp_path,
        "list_element_defaults",
        """
from dataclasses import field

@dataclass
class Item:
    id: int
    note: str = "none"

@dataclass
class Box:
    items: list[Item] = field(default_factory=list)

def main() -> int:
    a = typed_loads(Box, '{"items": [{"id": 1}, {"id": 2, "note": "hi"}]}')
    print(a.items[0].note, a.items[1].note)
    return 0
""",
    )
    assert got[0] == b"none hi\n0\n", got


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_union_arm_fields_apply_their_defaults(tmp_path: Path) -> None:
    """The discriminated-union arm parse is the fourth child site: arm
    structs fill defaults before the walk."""
    got = run_case(
        tmp_path,
        "union_arm_defaults",
        """
from typing import Literal

@dataclass
class Cat:
    kind: Literal["cat"]
    lives: int = 9

@dataclass
class Dog:
    kind: Literal["dog"]
    good: bool = True

@dataclass
class Owner:
    pet: Cat | Dog

def main() -> int:
    a = typed_loads(Owner, '{"pet": {"kind": "cat"}}')
    pet = a.pet
    if isinstance(pet, Cat):
        print(pet.lives)
    b = typed_loads(Owner, '{"pet": {"kind": "dog"}}')
    pet2 = b.pet
    if isinstance(pet2, Dog):
        print(pet2.good)
    return 0
""",
    )
    assert got[0] == b"9\nTrue\n0\n", got


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_str_field_with_default_populates_from_the_wire(tmp_path: Path) -> None:
    # The regression pin: the str-default branch rebound the field-name
    # bytes variable, so the field-table entry carried the default's
    # length instead of the key's and the runtime's memcmp dispatch never
    # matched — a defaulted str field silently never populated. The
    # single-field probes only passed when the lengths coincided.
    got = run_case(
        tmp_path,
        "strdef.py",
        "import json\n"
        "from pyscriptc import typed_loads, typed_dumps\n"
        "from dataclasses import dataclass\n"
        "from typing import Optional\n"
        "\n"
        "@dataclass\n"
        "class Envelope:\n"
        '    method: str = ""\n'
        "    id: Optional[int] = None\n"
        "\n"
        'env = typed_loads(Envelope, \'{"method": "add", "id": 1}\')\n'
        "print(env.method, env.id)\n",
    )
    assert got[0] == b"add 1\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_str_field_with_default_fills_when_absent(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "strdefabsent.py",
        "import json\n"
        "from pyscriptc import typed_loads, typed_dumps\n"
        "from dataclasses import dataclass\n"
        "from typing import Optional\n"
        "\n"
        "@dataclass\n"
        "class Envelope:\n"
        '    method: str = ""\n'
        "    id: Optional[int] = None\n"
        "\n"
        "env = typed_loads(Envelope, '{\"id\": 2}')\n"
        'print(env.method == "", env.id)\n',
    )
    assert got[0] == b"True 2\n"


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_nonempty_str_default_populates_and_fills(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "strdefnonempty.py",
        "import json\n"
        "from pyscriptc import typed_loads, typed_dumps\n"
        "from dataclasses import dataclass\n"
        "\n"
        "@dataclass\n"
        "class Cfg:\n"
        '    mode: str = "auto"\n'
        "    level: int = 0\n"
        "\n"
        'a = typed_loads(Cfg, \'{"mode": "manual", "level": 3}\')\n'
        "b = typed_loads(Cfg, '{\"level\": 1}')\n"
        "print(a.mode, a.level)\n"
        "print(b.mode, b.level)\n",
    )
    assert got[0] == b"manual 3\nauto 1\n"
