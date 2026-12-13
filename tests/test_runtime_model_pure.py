"""The pure-Python half of the compile-native model layer.

`pyscriptc.typed_loads` under CPython is a real validator: these tests run
the pure-Python implementation directly (no compile), pinning the same
contract the compiled typed-parse pins byte-for-byte — the same file must
behave the same in both worlds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Optional

import pytest

from pyscriptc._runtime_model import AfterValidator, Field, typed_loads


def positive(v: int) -> int:
    if v <= 0:
        raise ValueError("must be positive")
    return v


@dataclass
class Nested:
    tag: str = "x"
    count: int = 0


@dataclass
class User:
    name: Annotated[str, AfterValidator(lambda s: s.upper())]
    age: Annotated[int, Field(alias="userAge"), AfterValidator(positive)]
    nick: Optional[str] = None
    nested: Nested = field(default_factory=Nested)


def test_flat_parse_with_validators_and_alias() -> None:
    u = typed_loads(User, '{"name": "quim", "userAge": 3}')
    assert u.name == "QUIM"
    assert u.age == 3


def test_extra_keys_skipped_at_any_depth() -> None:
    u = typed_loads(User, '{"name": "q", "userAge": 3, "extra": 1, "nested": {"deep": [1, 2]}}')
    assert u.nested.tag == "x"


def test_missing_required_raises() -> None:
    with pytest.raises(ValueError):
        typed_loads(User, '{"userAge": 3}')


def test_alias_is_the_only_wire_key() -> None:
    # pydantic's default: the document keyed by the field name does not parse.
    with pytest.raises(ValueError):
        typed_loads(User, '{"name": "q", "age": 3}')


def test_mistyped_value_raises() -> None:
    with pytest.raises(ValueError):
        typed_loads(User, '{"name": "q", "userAge": "three"}')


def test_bool_is_not_an_int() -> None:
    with pytest.raises(ValueError):
        typed_loads(User, '{"name": "q", "userAge": true}')


def test_validator_raise_propagates() -> None:
    with pytest.raises(ValueError):
        typed_loads(User, '{"name": "q", "userAge": -1}')


def test_non_object_raises() -> None:
    with pytest.raises(ValueError):
        typed_loads(User, "[1, 2]")


def test_malformed_json_raises() -> None:
    with pytest.raises(ValueError):
        typed_loads(User, "{not json")


def test_explicit_null_fills_optional() -> None:
    u = typed_loads(User, '{"name": "q", "userAge": 3, "nick": null}')
    assert u.nick is None


def test_nested_defaults_apply_inside_the_child() -> None:
    u = typed_loads(User, '{"name": "q", "userAge": 3, "nested": {"count": 5}}')
    assert u.nested.tag == "x"
    assert u.nested.count == 5


def test_list_of_models() -> None:
    @dataclass
    class Batch:
        items: list[Nested]

    b = typed_loads(Batch, '{"items": [{"tag": "a"}, {}]}')
    assert b.items[0].tag == "a"
    assert b.items[1].tag == "x"  # the default fills inside the element


@dataclass
class ArmA:
    kind: str


@dataclass
class ArmB:
    kind: int


@dataclass
class Holder:
    payload: ArmA | ArmB


def test_union_tries_arms_in_order() -> None:
    # Module-level shapes: get_type_hints resolves the annotations in the
    # module namespace, which is where real models live.
    h = typed_loads(Holder, '{"payload": {"kind": 4}}')
    assert isinstance(h.payload, ArmB)
    assert h.payload.kind == 4
