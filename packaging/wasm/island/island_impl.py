"""The island component: untyped python running inside wasm32-wasi CPython,
exposed over the pyscriptc:island WIT interface. Production form of the
probes/island-component-poc proof - the probe surface dropped, the crossing
vocabulary unchanged. Mirrors ps_island.c: scalars/str/bytes/flat scalar
lists by value, everything else as a pyobject resource, exceptions crossing
as typed error-info.

Scope (the spike walls, issue #2068): pure-python dependencies only - the
wasm32-wasi build carries no threads and no dynamic native extensions, so
deps with C parts or threading are out of scope by construction.
"""

from componentize_py_types import Err
from wit.exports.pyscriptc.island_v0_1 import ops as wit_ops
from wit.exports.pyscriptc.island_v0_1 import types as wit_types

MODULES = {}


def to_python(value):
    if isinstance(value, wit_types.Value_Int):
        return value.value
    if isinstance(value, wit_types.Value_Flt):
        return value.value
    if isinstance(value, wit_types.Value_Text):
        return value.value
    if isinstance(value, wit_types.Value_Truth):
        return value.value
    if isinstance(value, wit_types.Value_Bytes):
        return bytes(value.value)
    if isinstance(value, wit_types.Value_Ints):
        return list(value.value)
    if isinstance(value, wit_types.Value_Flts):
        return list(value.value)
    if isinstance(value, wit_types.Value_Texts):
        return list(value.value)
    if isinstance(value, wit_types.Value_Obj):
        return value.value.obj
    raise TypeError(f"unknown value arm: {type(value)!r}")


def from_python(obj):
    # bool before int: python bools are ints, and the truth arm is the
    # narrower crossing.
    if isinstance(obj, bool):
        return wit_types.Value_Truth(obj)
    if isinstance(obj, int):
        return wit_types.Value_Int(obj)
    if isinstance(obj, float):
        return wit_types.Value_Flt(obj)
    if isinstance(obj, str):
        return wit_types.Value_Text(obj)
    if isinstance(obj, bytes):
        return wit_types.Value_Bytes(list(obj))
    if isinstance(obj, list):
        if obj and all(isinstance(x, bool) for x in obj):
            return wit_types.Value_Obj(Pyobject(obj))
        if all(isinstance(x, int) for x in obj):
            return wit_types.Value_Ints(list(obj))
        if all(isinstance(x, float) for x in obj):
            return wit_types.Value_Flts(list(obj))
        if all(isinstance(x, str) for x in obj):
            return wit_types.Value_Texts(list(obj))
        return wit_types.Value_Obj(Pyobject(obj))
    return wit_types.Value_Obj(Pyobject(obj))


def error_of(exc):
    return Err(wit_types.ErrorInfo(type(exc).__name__, str(exc)))


class Pyobject:
    """The resource implementation: owns one python object inside the island.
    The drop the component model runs when the caller side ends ownership is
    the free - the reference simply leaves the table."""

    def __init__(self, obj):
        self.obj = obj


@wit_types.guest
class Types:
    pyobject = Pyobject


@wit_ops.guest
class Ops:
    def exec_module(self, name, source):
        try:
            ns = {"__name__": name}
            exec(compile(source, name, "exec"), ns)
            MODULES[name] = ns
            return None
        except Exception as exc:
            raise error_of(exc) from exc

    def call(self, module, name, args, kwargs):
        try:
            ns = MODULES.get(module)
            if ns is None:
                raise KeyError(f"module not exec'd: {module}")
            fn = ns.get(name)
            if fn is None:
                raise AttributeError(f"no such name in {module}: {name}")
            py_args = [to_python(a) for a in args]
            py_kwargs = {k: to_python(v) for (k, v) in kwargs}
            result = fn(*py_args, **py_kwargs)
            return from_python(result)
        except Exception as exc:
            raise error_of(exc) from exc

    def getattr(self, obj, name):
        try:
            return from_python(getattr(obj.obj, name))
        except Exception as exc:
            raise error_of(exc) from exc

    def getitem(self, obj, key):
        try:
            return from_python(obj.obj[to_python(key)])
        except Exception as exc:
            raise error_of(exc) from exc

    def repr_str(self, obj):
        try:
            return str(obj.obj)
        except Exception as exc:
            raise error_of(exc) from exc
