"""The island component: untyped python running inside wasm32-wasi CPython,
exposed over the pyscriptc:island WIT interface. Mirrors ps_island.c's
vocabulary: scalars/str/bytes/lists by value, everything else as a
pyobject resource, exceptions crossing as typed error-info."""
from wit.exports.pyscriptc.island_v0_1 import types as wit_types
from wit.exports.pyscriptc.island_v0_1 import ops as wit_ops
from componentize_py_types import Ok, Err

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
        return value.value
    if isinstance(value, wit_types.Value_Ints):
        return list(value.value)
    if isinstance(value, wit_types.Value_Flts):
        return list(value.value)
    if isinstance(value, wit_types.Value_Texts):
        return list(value.value)
    if isinstance(value, wit_types.Value_Obj):
        return value.value.obj
    raise TypeError("unknown value arm: %r" % type(value))


def from_python(obj):
    if isinstance(obj, bool):
        return wit_types.Value_Truth(obj)
    if isinstance(obj, int):
        return wit_types.Value_Int(obj)
    if isinstance(obj, float):
        return wit_types.Value_Flt(obj)
    if isinstance(obj, str):
        return wit_types.Value_Text(obj)
    if isinstance(obj, bytes):
        return wit_types.Value_Bytes(obj)
    if isinstance(obj, list):
        if all(isinstance(x, bool) for x in obj) and obj:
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
    """The resource implementation: owns one python object inside the island."""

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
            raise error_of(exc)

    def call(self, module, name, args, kwargs):
        try:
            ns = MODULES.get(module)
            if ns is None:
                raise KeyError("module not exec'd: %s" % module)
            fn = ns.get(name)
            if fn is None:
                raise AttributeError("no such name in %s: %s" % (module, name))
            py_args = [to_python(a) for a in args]
            py_kwargs = {k: to_python(v) for (k, v) in kwargs}
            result = fn(*py_args, **py_kwargs)
            return from_python(result)
        except Exception as exc:
            raise error_of(exc)

    def getattr(self, obj, name):
        try:
            return from_python(getattr(obj.obj, name))
        except Exception as exc:
            raise error_of(exc)

    def getitem(self, obj, key):
        try:
            return from_python(obj.obj[to_python(key)])
        except Exception as exc:
            raise error_of(exc)

    def repr_str(self, obj):
        try:
            return str(obj.obj)
        except Exception as exc:
            raise error_of(exc)

    def ping(self, x):
        return x + 1

    def probe_list(self, xs):
        return sum(xs)

    def probe_tuple(self, t):
        return t[1] + len(t[0])

    def probe_variant(self, v):
        if isinstance(v, wit_types.Value_Int):
            return 100 + v.value
        return -1

    def probe_varlist(self, vs):
        total = 0
        for v in vs:
            if isinstance(v, wit_types.Value_Int):
                total += v.value
        return total

    def probe_retvar(self, x):
        return wit_types.Value_Int(x * 2)

    def probe_resvar(self, x):
        return wit_types.Value_Int(x * 3)

    def probe_resint(self, x):
        return x + 7
