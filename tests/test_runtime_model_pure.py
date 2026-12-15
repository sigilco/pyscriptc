"""The pure-Python half of the compile-native model layer.

`pyscriptc.typed_loads` under CPython is a real validator: these tests run
the pure-Python implementation directly (no compile), pinning the same
contract the compiled typed-parse pins byte-for-byte — the same file must
behave the same in both worlds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated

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
    nick: str | None = None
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

def test_field_numeric_constraints_validate_interpreted() -> None:
    import dataclasses
    from typing import Annotated

    from pyscriptc import Field, typed_loads

    @dataclasses.dataclass
    class Cfg:
        port: Annotated[int, Field(ge=1, le=65535)]
        ratio: Annotated[float, Field(gt=0.0, lt=1.0)]

    good = typed_loads(Cfg, '{"port": 80, "ratio": 0.5}')
    assert good.port == 80
    for text, constraint in [
        ('{"port": 0, "ratio": 0.5}', "ge"),
        ('{"port": 65536, "ratio": 0.5}', "le"),
        ('{"port": 80, "ratio": 0.0}', "gt"),
        ('{"port": 80, "ratio": 1.0}', "lt"),
    ]:
        with pytest.raises(ValueError, match=f"violates the {constraint} constraint"):
            typed_loads(Cfg, text)


def test_field_string_constraints_validate_interpreted() -> None:
    import dataclasses
    from typing import Annotated

    from pyscriptc import Field, typed_loads

    @dataclasses.dataclass
    class Cfg:
        name: Annotated[str, Field(min_length=2, max_length=4, pattern="^a+$")]

    assert typed_loads(Cfg, '{"name": "aaa"}').name == "aaa"
    for text, constraint in [
        ('{"name": "a"}', "min_length"),
        ('{"name": "aaaaa"}', "max_length"),
        ('{"name": "ab"}', "pattern"),
    ]:
        with pytest.raises(ValueError, match=f"violates the {constraint} constraint"):
            typed_loads(Cfg, text)


def test_field_pattern_is_search_semantics() -> None:
    import dataclasses
    from typing import Annotated

    from pyscriptc import Field, typed_loads

    @dataclasses.dataclass
    class Cfg:
        name: Annotated[str, Field(pattern="a+")]

    # re.search semantics, matching the compiled side and pydantic.
    assert typed_loads(Cfg, '{"name": "xax"}').name == "xax"


def test_field_constraints_reject_unknown_kwargs_still() -> None:
    from pyscriptc import Field

    with pytest.raises(TypeError, match="unsupported keyword"):
        Field(multiple_of=3)
