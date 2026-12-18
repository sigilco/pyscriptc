"""The pure-Python half of the compile-native model layer.

One `pyscriptc` package ships both sides of the superset spellings: under
CPython these implementations run as ordinary Python — validation is real,
not a no-op — and the compiler recognizes the identical calls and lowers
them natively. The same file, the same semantics, both worlds.

The spellings:

- `parse(Model, text)` parses a JSON document into the dataclass
  shape: unknown wire keys are skipped at any depth, a missing required
  field raises ValueError, defaults fill when the key is absent, explicit
  null parses into an optional as None, and validators weave after the
  parse — the typed-parse contract the compiled side pins byte-for-byte.
- `Field(alias=...)` inside `Annotated` metadata renames the wire key
  both directions; the parse is alias-only, pydantic's default.
- `AfterValidator(fn)` inside `Annotated` metadata runs `fn` on the
  parsed value; the return replaces it, a raise propagates.
"""

from __future__ import annotations

import dataclasses
import json
import typing
from dataclasses import MISSING
from typing import Any

from pyscriptc.tacc import tset


class Field:
    """Wire-shape metadata for a model field, spelled inside Annotated.

    A pure marker under CPython — the dataclass never sees it — and the
    metadata `parse` reads for the wire key rename. The constraint slice — ge/gt/le/lt, min_length/max_length,
    pattern — validates under both worlds: the compiled parse raises the
    same ValueError the hydrate below raises interpreted.
    """

    def __init__(
        self,
        alias: str | None = None,
        ge: Any = None,
        gt: Any = None,
        le: Any = None,
        lt: Any = None,
        min_length: int | None = None,
        max_length: int | None = None,
        pattern: str | None = None,
        **kwargs: Any,
    ) -> None:
        if kwargs:
            unknown = next(iter(kwargs))
            raise TypeError(f"Field() got an unsupported keyword argument {unknown!r}")
        self.alias = alias
        self.ge = ge
        self.gt = gt
        self.le = le
        self.lt = lt
        self.min_length = min_length
        self.max_length = max_length
        self.pattern = pattern


class AfterValidator:
    """A validator spelled inside Annotated metadata: run after the parse.

    Wraps the bare function; the metadata carries the instance, and both
    the pure-Python hydrate and the compiled parse weave the call.
    """

    def __init__(self, fn: Any) -> None:
        self.fn = fn


def _wire_meta(hint: Any) -> tuple[Any, str | None, list[Any]]:
    """Split an Annotated hint into (bare type, alias, validators)."""
    alias = None
    validators: list[Any] = []
    fields: list[Field] = []
    bare = hint
    if typing.get_origin(hint) is not None and hasattr(hint, "__metadata__"):
        # Annotated[...] — the origin of an Annotated form is the bare type,
        # and __metadata__ carries the extras in spelling order.
        bare = hint.__origin__
        for entry in hint.__metadata__:
            if isinstance(entry, Field):
                if entry.alias is not None:
                    alias = entry.alias
                fields.append(entry)
            elif isinstance(entry, AfterValidator):
                validators.append(entry.fn)
    return bare, alias, validators, fields


def _is_optional(bare: Any) -> tuple[bool, Any]:
    """(True, inner) when the type is `X | None` with exactly one other arm."""
    if typing.get_origin(bare) is typing.Union or (
        hasattr(typing, "UnionType") and isinstance(bare, getattr(typing, "UnionType", type(None)))
    ):
        arms = [arm for arm in typing.get_args(bare)]
        nones = [arm for arm in arms if arm is type(None)]
        rest = [arm for arm in arms if arm is not type(None)]
        if nones and len(rest) == 1:
            return True, rest[0]
    return False, bare


def _hydrate_value(value: Any, bare: Any, what: str) -> Any:
    """Parse one wire value into the annotated type, the typed-parse rules."""
    optional, inner = _is_optional(bare)
    if value is None:
        if optional:
            return None
        raise ValueError(f"{what}: null does not parse into a required field")
    if optional:
        bare = inner

    origin = typing.get_origin(bare)
    if bare is bool:
        if type(value) is not bool:
            raise ValueError(f"{what}: expected true or false")
        return value
    if bare is int:
        # bool is an int subclass in CPython; the wire type is exact.
        if type(value) is not int:
            raise ValueError(f"{what}: expected an integer")
        return value
    if bare is float:
        if type(value) not in (int, float) or type(value) is bool:
            raise ValueError(f"{what}: expected a number")
        return float(value)
    if bare is str:
        if type(value) is not str:
            raise ValueError(f"{what}: expected a string")
        return value
    if origin is list:
        if type(value) is not list:
            raise ValueError(f"{what}: expected a list")
        (elem_type,) = typing.get_args(bare) or (Any,)
        return [_hydrate_value(item, elem_type, what) for item in value]
    if dataclasses.is_dataclass(bare) and isinstance(bare, type):
        if type(value) is not dict:
            raise ValueError(f"{what}: expected an object")
        return _hydrate_model(bare, value)
    if origin is typing.Union:
        # The union arms try in spelling order; the first arm the document
        # parses into answers. Discriminated tagging is the compiled side's
        # fast path over the same outcome.
        for arm in typing.get_args(bare):
            if arm is type(None):
                continue
            try:
                return _hydrate_value(value, arm, what)
            except ValueError:
                continue
        raise ValueError(f"{what}: the document parses into no union arm")
    # An unannotated or Any field passes the wire value through untouched.
    return value


def _check_constraints(value: Any, fields: list[Field], what: str) -> None:
    """The Field constraint slice, enforced identically in both worlds.

    The compiled parse raises `JSON field '<name>' violates the <constraint>
    constraint` and the hydrate answers the same text; gt/lt are strict,
    the length bounds measure strings (the compiled slice constrains str
    only), and pattern is a re.search — pydantic's own semantics.
    """
    import re

    for f in fields:
        if f.ge is not None and not value >= f.ge:
            raise ValueError(f"JSON field '{what}' violates the ge constraint")
        if f.gt is not None and not value > f.gt:
            raise ValueError(f"JSON field '{what}' violates the gt constraint")
        if f.le is not None and not value <= f.le:
            raise ValueError(f"JSON field '{what}' violates the le constraint")
        if f.lt is not None and not value < f.lt:
            raise ValueError(f"JSON field '{what}' violates the lt constraint")
        if f.min_length is not None and isinstance(value, str) and len(value) < f.min_length:
            raise ValueError(f"JSON field '{what}' violates the min_length constraint")
        if f.max_length is not None and isinstance(value, str) and len(value) > f.max_length:
            raise ValueError(f"JSON field '{what}' violates the max_length constraint")
        if f.pattern is not None and isinstance(value, str) and re.search(f.pattern, value) is None:
            raise ValueError(f"JSON field '{what}' violates the pattern constraint")


def _hydrate_model(model: type, document: dict[str, Any]) -> Any:
    hints = typing.get_type_hints(model, include_extras=True)
    kwargs: dict[str, Any] = {}
    for f in dataclasses.fields(model):
        hint = hints.get(f.name, Any)
        bare, alias, validators, cfields = _wire_meta(hint)
        key = alias if alias is not None else f.name
        if key not in document:
            if f.default is not MISSING:
                kwargs[f.name] = f.default
                continue
            if f.default_factory is not MISSING:  # type: ignore[comparison-overlap]
                kwargs[f.name] = f.default_factory()  # type: ignore[misc]
                continue
            # An absent optional fills as None — the explicit-null shape
            # and the absent key answer the same value.
            optional, _ = _is_optional(bare)
            if optional:
                kwargs[f.name] = None
                continue
            raise ValueError(f"{model.__name__}.{f.name}: required field missing from the document")
        what = f"{model.__name__}.{f.name}"
        value = _hydrate_value(document[key], bare, what)
        # Constraints raise inside the parse compiled, so they precede the
        # validator weave here as well.
        _check_constraints(value, cfields, f.name)
        for fn in validators:
            value = fn(value)
        kwargs[f.name] = value
    return model(**kwargs)


def _wire_value(value: Any) -> Any:
    """The wire shape of one model value: nested models and lists recurse."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _wire_model(value)
    if type(value) is list:
        return [_wire_value(item) for item in value]
    return value


def _wire_model(
    instance: Any,
    exclude: frozenset[str] | None = None,
    include: frozenset[str] | None = None,
    exclude_none: bool = False,
) -> dict[str, Any]:
    """The wire document of a model instance: field order, aliases applied.

    The filter keywords mirror the compiled writer exactly: `exclude` and
    `include` name python-side fields and apply at the root model only
    (the compiled table is the filter, and nested models recurse through
    their own tables); `exclude_none` drops null optional fields at every
    depth, since the flag threads the recursive writers.
    """
    hints = typing.get_type_hints(type(instance), include_extras=True)
    out: dict[str, Any] = {}
    for f in dataclasses.fields(instance):
        if exclude is not None and f.name in exclude:
            continue
        if include is not None and f.name not in include:
            continue
        hint = hints.get(f.name, Any)
        _bare, alias, _validators, _cfields = _wire_meta(hint)
        key = alias if alias is not None else f.name
        value = getattr(instance, f.name)
        if exclude_none and value is None:
            continue
        tset(out, key, _wire_value_filtered(value, exclude_none))
    return out


def _wire_value_filtered(value: Any, exclude_none: bool) -> Any:
    """The recursive exclude_none weave: nested models and lists of models
    drop their own null fields, matching the compiled writer's threaded
    flag. Everything else answers the ordinary wire value."""
    if not exclude_none:
        return _wire_value(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _wire_model(value, exclude_none=True)
    if isinstance(value, list):
        return [_wire_value_filtered(item, exclude_none) for item in value]
    return _wire_value(value)


def dump(
    instance: Any,
    exclude: frozenset[str] | set[str] | None = None,
    include: frozenset[str] | set[str] | None = None,
    exclude_none: bool = False,
    **kwargs: Any,
) -> str:
    """Serialize the model instance to its wire document.

    The same table both directions: aliases rename the keys, nested models
    and lists of models recurse, and the text is CPython's json.dumps of
    the document — separators and all — so the compiled writer and the
    pure-Python one answer byte-identical text. `exclude`/`include` are
    flat python-side field-name sets applied at the root model;
    `exclude_none` drops null optional fields recursively.
    """
    if exclude is not None or include is not None or exclude_none:
        if dataclasses.is_dataclass(instance) and not isinstance(instance, type):
            document = _wire_model(
                instance,
                frozenset(exclude) if exclude is not None else None,
                frozenset(include) if include is not None else None,
                exclude_none,
            )
        elif isinstance(instance, list):
            document = [
                _wire_model(
                    item,
                    frozenset(exclude) if exclude is not None else None,
                    frozenset(include) if include is not None else None,
                    exclude_none,
                )
                if dataclasses.is_dataclass(item) and not isinstance(item, type)
                else _wire_value(item)
                for item in instance
            ]
        else:
            document = _wire_value(instance)
        return json.dumps(document, **kwargs)
    return json.dumps(_wire_value(instance), **kwargs)


def parse(model: type, text: str | bytes) -> Any:
    """Parse a JSON document into the dataclass shape, the typed-parse rules.

    Unknown wire keys are skipped at any depth; a missing required field,
    a mistyped value, a non-object document and malformed JSON all raise
    ValueError, the json error family. Validators spelled in Annotated
    metadata run after their field parses.
    """
    import typing

    document = json.loads(text)
    if typing.get_origin(model) is list:
        (elem,) = typing.get_args(model)
        if type(document) is not list:
            raise ValueError(f"list[{getattr(elem, '__name__', str(elem))}]: the document is not an array")
        if dataclasses.is_dataclass(elem) and isinstance(elem, type):
            return [_hydrate_model(elem, item) for item in document]
        # Scalar list roots hydrate elementwise through the same rules the
        # fields use, the compiled codec's own shape.
        return [_hydrate_value(item, elem, "list element") for item in document]
    if dataclasses.is_dataclass(model) and isinstance(model, type):
        if type(document) is not dict:
            raise ValueError(f"{model.__name__}: the document is not an object")
        return _hydrate_model(model, document)
    # Scalar roots: the document is the value itself.
    return _hydrate_value(document, model, getattr(model, "__name__", str(model)))
