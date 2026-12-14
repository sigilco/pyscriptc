# SPDX-License-Identifier: Apache-2.0
"""The dumps mirror of the typed-parse model (issue #1666): `json.dumps`
of a model instance serializes the struct straight off the compile-time
field table, no dynval tree and no intermediate dict. The spelling is
CPython's default `json.dumps` of the equivalent dict - ", " between
items, ": " after the key, ASCII-escaped strings - so the wire form is
the one every service already produces."""

from __future__ import annotations

from pathlib import Path

from tests.test_json_typed_model import compile_error
from tests.test_runtime_divergences import compile_and_run

FLAT = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass, field

@dataclass
class Pet:
    kind: str
    age: int

@dataclass
class User:
    pet: Pet
    name: str
    age: int
    score: float = 0.0
    active: bool = True
    tags: list[str] = field(default_factory=list)

%s
"""


def test_dump_flat_model(tmp_path: Path) -> None:
    source = (
        FLAT
        % """
u = User(pet=Pet(kind="cat", age=2), name="x", age=3, score=1.5, active=True, tags=["a", "b"])
print(typed_dumps(u))
u2 = User(pet=Pet(kind="dog", age=1), name="y", age=4)
print(typed_dumps(u2))
"""
    )
    stdout, stderr, rc = compile_and_run(tmp_path, "json_dump_flat", source)
    assert rc == 0, stderr
    assert stdout == (
        b'{"pet": {"kind": "cat", "age": 2}, "name": "x", "age": 3, "score": 1.5, "active": true, "tags": ["a", "b"]}\n'
        b'{"pet": {"kind": "dog", "age": 1}, "name": "y", "age": 4, "score": 0.0, "active": true, "tags": []}\n'
    )


def test_dump_optional_none_and_value(tmp_path: Path) -> None:
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Rec:
    nick: str | None = None
    age: int = 0

print(typed_dumps(Rec()))
print(typed_dumps(Rec(nick="x", age=2)))
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_dump_opt", source)
    assert rc == 0, stderr
    assert stdout == b'{"nick": null, "age": 0}\n{"nick": "x", "age": 2}\n'


def test_dump_unicode_escapes_ascii(tmp_path: Path) -> None:
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Rec:
    name: str

print(typed_dumps(Rec(name="héllo")))
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_dump_uni", source)
    assert rc == 0, stderr
    assert stdout == b'{"name": "h\\u00e9llo"}\n'


def test_dump_roundtrip(tmp_path: Path) -> None:
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass, field

@dataclass
class User:
    name: str
    age: int
    nick: str | None = None
    tags: list[str] = field(default_factory=list)

raw = '{"name": "x", "age": 3, "nick": null, "tags": ["a"]}'
u = typed_loads(User, raw)
out = typed_dumps(u)
print(out)
u2 = typed_loads(User, out)
print(u2.name, u2.age, u2.nick, len(u2.tags))
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_dump_rt", source)
    assert rc == 0, stderr
    assert stdout == b'{"name": "x", "age": 3, "nick": null, "tags": ["a"]}\nx 3 None 1\n'


def test_dump_options_on_model_fence(tmp_path: Path) -> None:
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Rec:
    age: int

print(typed_dumps(Rec(age=1), indent=2))
"""
    err = compile_error(tmp_path, "dumfence.py", source)
    assert "PS2003" in err


def test_dump_list_of_model(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Msg:
    role: str
    content: str

@dataclass
class ChatReq:
    model: str
    messages: list[Msg]

r = ChatReq(model="m", messages=[Msg(role="user", content="hi")])
print(typed_dumps(r))
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_dump_listmodel", source)
    assert rc == 0, stderr
    assert stdout == b'{"model": "m", "messages": [{"role": "user", "content": "hi"}]}\n'


def test_roundtrip_list_of_model(tmp_path):
    source = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass

@dataclass
class Msg:
    role: str
    content: str

@dataclass
class ChatReq:
    model: str
    messages: list[Msg]

r = ChatReq(model="m", messages=[Msg(role="user", content="hi")])
back = typed_loads(ChatReq, typed_dumps(r))
print(back.messages[0].content)
"""
    stdout, stderr, rc = compile_and_run(tmp_path, "json_rt_listmodel", source)
    assert rc == 0, stderr
    assert stdout == b"hi\n"
