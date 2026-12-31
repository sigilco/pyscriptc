"""Closed builtin and method tables.

A name is lowered only when it is listed here. `len` of `str` and `len` of a
list are different operations; both are listed. Anything else stays a fence.
"""

from __future__ import annotations

from typing import Any

from pyscriptc.tacc import tacc, tget

# The builtin exception hierarchy. Codes match ps_rt.c and the PS_* constants
# in ps_rt.h; a parent always has a smaller code than its children, so the
# parent chain is a walk towards zero. The root, BaseException, maps to the
# empty string. EnvironmentError and IOError are CPython aliases of OSError
# and share its code; WindowsError does not exist on this platform.
EXCEPTION_PARENTS: dict[str, str] = {
    "BaseException": "",
    "BaseExceptionGroup": "BaseException",
    "ExceptionGroup": "BaseExceptionGroup",
    "GeneratorExit": "BaseException",
    "KeyboardInterrupt": "BaseException",
    "SystemExit": "BaseException",
    "Exception": "BaseException",
    "ArithmeticError": "Exception",
    "FloatingPointError": "ArithmeticError",
    "OverflowError": "ArithmeticError",
    "ZeroDivisionError": "ArithmeticError",
    "AssertionError": "Exception",
    "AttributeError": "Exception",
    "BufferError": "Exception",
    "EOFError": "Exception",
    "ImportError": "Exception",
    "ModuleNotFoundError": "ImportError",
    "LookupError": "Exception",
    "IndexError": "LookupError",
    "KeyError": "LookupError",
    "MemoryError": "Exception",
    "NameError": "Exception",
    "UnboundLocalError": "NameError",
    "OSError": "Exception",
    "BlockingIOError": "OSError",
    "ChildProcessError": "OSError",
    "ConnectionError": "OSError",
    "BrokenPipeError": "ConnectionError",
    "ConnectionAbortedError": "ConnectionError",
    "ConnectionRefusedError": "ConnectionError",
    "ConnectionResetError": "ConnectionError",
    "FileExistsError": "OSError",
    "FileNotFoundError": "OSError",
    "InterruptedError": "OSError",
    "IsADirectoryError": "OSError",
    "NotADirectoryError": "OSError",
    "PermissionError": "OSError",
    "ProcessLookupError": "OSError",
    "TimeoutError": "OSError",
    "ReferenceError": "Exception",
    "RuntimeError": "Exception",
    "NotImplementedError": "RuntimeError",
    "RecursionError": "RuntimeError",
    "StopAsyncIteration": "Exception",
    "StopIteration": "Exception",
    "SyntaxError": "Exception",
    "IndentationError": "SyntaxError",
    "TabError": "IndentationError",
    "SystemError": "Exception",
    "TypeError": "Exception",
    "ValueError": "Exception",
    "UnicodeError": "ValueError",
    "UnicodeDecodeError": "UnicodeError",
    "UnicodeEncodeError": "UnicodeError",
    "UnicodeTranslateError": "UnicodeError",
    "Warning": "Exception",
    "BytesWarning": "Warning",
    "DeprecationWarning": "Warning",
    "EncodingWarning": "Warning",
    "FutureWarning": "Warning",
    "ImportWarning": "Warning",
    "PendingDeprecationWarning": "Warning",
    "ResourceWarning": "Warning",
    "RuntimeWarning": "Warning",
    "SyntaxWarning": "Warning",
    "UnicodeWarning": "Warning",
    "UserWarning": "Warning",
}

# Names that share another class's code.
EXCEPTION_ALIASES: dict[str, str] = {
    "EnvironmentError": "OSError",
    "IOError": "OSError",
}

# Code per builtin exception name, in hierarchy order.
EXCEPTIONS: dict[str, int] = {
    "BaseException": 1,
    "BaseExceptionGroup": 2,
    "ExceptionGroup": 3,
    "GeneratorExit": 4,
    "KeyboardInterrupt": 5,
    "SystemExit": 6,
    "Exception": 7,
    "ArithmeticError": 8,
    "FloatingPointError": 9,
    "OverflowError": 10,
    "ZeroDivisionError": 11,
    "AssertionError": 12,
    "AttributeError": 13,
    "BufferError": 14,
    "EOFError": 15,
    "ImportError": 16,
    "ModuleNotFoundError": 17,
    "LookupError": 18,
    "IndexError": 19,
    "KeyError": 20,
    "MemoryError": 21,
    "NameError": 22,
    "UnboundLocalError": 23,
    "OSError": 24,
    "BlockingIOError": 25,
    "ChildProcessError": 26,
    "ConnectionError": 27,
    "BrokenPipeError": 28,
    "ConnectionAbortedError": 29,
    "ConnectionRefusedError": 30,
    "ConnectionResetError": 31,
    "FileExistsError": 32,
    "FileNotFoundError": 33,
    "InterruptedError": 34,
    "IsADirectoryError": 35,
    "NotADirectoryError": 36,
    "PermissionError": 37,
    "ProcessLookupError": 38,
    "TimeoutError": 39,
    "ReferenceError": 40,
    "RuntimeError": 41,
    "NotImplementedError": 42,
    "RecursionError": 43,
    "StopAsyncIteration": 44,
    "StopIteration": 45,
    "SyntaxError": 46,
    "IndentationError": 47,
    "TabError": 48,
    "SystemError": 49,
    "TypeError": 50,
    "ValueError": 51,
    "UnicodeError": 52,
    "UnicodeDecodeError": 53,
    "UnicodeEncodeError": 54,
    "UnicodeTranslateError": 55,
    "Warning": 56,
    "BytesWarning": 57,
    "DeprecationWarning": 58,
    "EncodingWarning": 59,
    "FutureWarning": 60,
    "ImportWarning": 61,
    "PendingDeprecationWarning": 62,
    "ResourceWarning": 63,
    "RuntimeWarning": 64,
    "SyntaxWarning": 65,
    "UnicodeWarning": 66,
    "UserWarning": 67,
    "EnvironmentError": 24,
    "IOError": 24,
}

# User exception classes take codes from here up; matches PS_USER_BASE in
# ps_rt.h. The runtime registers each class at module init, so every code at
# or above it matches `except Exception` through the parent chain.
USER_EXC_BASE = 256

# Reserved for the coroutine exceptions (issue #162) and the queue
# exceptions (issue #172). Mirrors PS_RESERVED_BASE and friends in ps_rt.h:
# the top of the i32 code space, so USER_EXC_BASE and user class codes do not
# shift. Deliberately not in EXCEPTIONS: nothing lowers or raises them yet,
# and adding names there would change handler lowering.
RESERVED_EXC_BASE = 0x7FFFFFF0
RESERVED_EXCEPTIONS: dict[str, int] = {
    "GeneratorExit": 0x7FFFFFF0,
    "StopAsyncIteration": 0x7FFFFFF1,
    "CancelledError": 0x7FFFFFF2,
    "TimeoutError": 0x7FFFFFF3,
    "Empty": 0x7FFFFFF4,
    "Full": 0x7FFFFFF5,
    "ConcurrentCancelledError": 0x7FFFFFF6,
}

# params are type kinds. return is a type kind, or "self" for the receiver's type.
STR_METHODS: dict[str, dict[str, Any]] = {
    "strip": {"params": [], "return": "self"},
    "lstrip": {"params": [], "return": "self"},
    "rstrip": {"params": [], "return": "self"},
    "upper": {"params": [], "return": "self"},
    "lower": {"params": [], "return": "self"},
    "startswith": {"params": ["self"], "return": "bool"},
    "endswith": {"params": ["self"], "return": "bool"},
    "find": {"params": ["self"], "return": "int"},
    "replace": {"params": ["self", "self"], "return": "self"},
    "count": {"params": ["self"], "return": "int"},
    "index": {"params": ["self"], "return": "int"},
    "rfind": {"params": ["self"], "return": "int"},
    "rindex": {"params": ["self"], "return": "int"},
    "isdigit": {"params": [], "return": "bool"},
    "isdecimal": {"params": [], "return": "bool", "kinds": {"str"}},
    "isnumeric": {"params": [], "return": "bool", "kinds": {"str"}},
    "isprintable": {"params": [], "return": "bool", "kinds": {"str"}},
    "istitle": {"params": [], "return": "bool", "kinds": {"str"}},
    "isidentifier": {"params": [], "return": "bool", "kinds": {"str"}},
    "isalpha": {"params": [], "return": "bool"},
    "isalnum": {"params": [], "return": "bool"},
    "isspace": {"params": [], "return": "bool"},
    "isupper": {"params": [], "return": "bool"},
    "islower": {"params": [], "return": "bool"},
    "isascii": {"params": [], "return": "bool", "kinds": {"str"}},
    "title": {"params": [], "return": "self"},
    "capitalize": {"params": [], "return": "self"},
    # casefold is str-only in CPython; the "kinds" gate keeps bytes.casefold fenced.
    "casefold": {"params": [], "return": "self", "kinds": {"str"}},
    "swapcase": {"params": [], "return": "self"},
    "zfill": {"params": ["int"], "return": "self"},
    "removeprefix": {"params": ["self"], "return": "self"},
    "removesuffix": {"params": ["self"], "return": "self"},
    # `splitlines([keepends])`: the keepends argument is a bool, and the
    # default (no argument) is the keepends=False form. The runtime's
    # `ps_str_splitlines` takes the flag, so the argument rides the call.
    "splitlines": {"params": [], "return": "self_list", "optional_bool": True},
}

LEN_KINDS = {"str", "bytes", "list", "dict", "dynval", "bytearray"}


def _len_ok(typ: dict[str, Any]) -> bool:
    if tacc(typ, "kind") in LEN_KINDS:
        return True
    return tacc(typ, "kind") == "class" and tget(typ, "name") == "Deque"


def builtin_spec(name: str, arg_types: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the result type of a builtin call, or None when it is not lowered."""

    if name == "len" and len(arg_types) == 1 and _len_ok(arg_types[0]):
        return {"kind": "int"}
    if name == "int" and len(arg_types) == 1 and tacc(arg_types[0], "kind") in {"int", "bool", "float", "bytes", "str"}:
        return {"kind": "int"}
    if name == "float" and len(arg_types) == 1 and tacc(arg_types[0], "kind") in {"int", "bool", "float", "str"}:
        return {"kind": "float"}
    if (
        name == "str"
        and len(arg_types) == 1
        and tacc(arg_types[0], "kind")
        in {
            "str",
            "int",
            "float",
            "bool",
            "bytes",
            "none",
            "exc",
        }
    ):
        return {"kind": "str"}
    if (
        name == "str"
        and len(arg_types) == 1
        and tacc(arg_types[0], "kind") == "class"
        and tget(arg_types[0], "name") == "Path"
    ):
        return {"kind": "str"}
    if (
        name == "id"
        and len(arg_types) == 1
        and tacc(arg_types[0], "kind") in {"list", "dict", "class", "exc", "str", "bytes"}
    ):
        return {"kind": "int"}
    return None


def method_spec(receiver: dict[str, Any], name: str, arg_types: list[dict[str, Any]]) -> dict[str, Any] | None:
    if tacc(receiver, "kind") in {"int", "float"} and not arg_types:
        if tacc(receiver, "kind") == "int" and name in {"bit_count", "bit_length"}:
            return {"kind": "int"}
        if tacc(receiver, "kind") == "float" and name == "hex":
            return {"kind": "str"}
        if name == "is_integer":
            return {"kind": "bool"}
    if tacc(receiver, "kind") not in {"str", "bytes"}:
        return None
    if name in {"encode", "encode_latin1", "encode_ascii"}:
        # One optional str encoding argument; the value is checked in _call_attr.
        if tacc(receiver, "kind") != "str" or len(arg_types) > 1:
            return None
        if arg_types and tacc(arg_types[0], "kind") != "str":
            return None
        return {"kind": "bytes"}
    if name == "hex":
        if tacc(receiver, "kind") != "bytes" or len(arg_types) > 2:
            return None
        if len(arg_types) >= 1 and tacc(arg_types[0], "kind") not in {"str", "bytes"}:
            return None
        if len(arg_types) == 2 and tacc(arg_types[1], "kind") != "int":
            return None
        return {"kind": "str"}
    if name in {"decode", "decode_latin1", "decode_ascii"}:
        if tacc(receiver, "kind") != "bytes" or len(arg_types) > 1:
            return None
        if arg_types and tacc(arg_types[0], "kind") != "str":
            return None
        return {"kind": "str"}
    if name in {"split", "rsplit"}:
        # split([sep [, maxsplit]]); sep None is not a lowered type, so the
        # whitespace form stays the 0-arg call.
        if len(arg_types) > 2:
            return None
        if len(arg_types) >= 1 and tacc(arg_types[0], "kind") != tacc(receiver, "kind"):
            return None
        if len(arg_types) == 2 and tacc(arg_types[1], "kind") != "int":
            return None
        return {"kind": "list", "elem": {"kind": tacc(receiver, "kind")}}
    if name in {"ljust", "rjust", "center"}:
        if not 1 <= len(arg_types) <= 2:
            return None
        if tacc(arg_types[0], "kind") != "int":
            return None
        if len(arg_types) == 2 and tacc(arg_types[1], "kind") != tacc(receiver, "kind"):
            return None
        return {"kind": tacc(receiver, "kind")}
    if name == "expandtabs":
        if len(arg_types) > 1 or (arg_types and tacc(arg_types[0], "kind") != "int"):
            return None
        return {"kind": tacc(receiver, "kind")}
    if name == "replace" and len(arg_types) == 3:
        # replace(old, new, count): count caps the replacements.
        if tacc(arg_types[0], "kind") != tacc(receiver, "kind") or tacc(arg_types[1], "kind") != tacc(receiver, "kind"):
            return None
        if tacc(arg_types[2], "kind") != "int":
            return None
        return {"kind": tacc(receiver, "kind")}
    if name in {"strip", "lstrip", "rstrip"} and len(arg_types) == 1:
        # strip([chars]): the chars argument is a set of code points (or
        # bytes), not an affix.
        if tacc(arg_types[0], "kind") != tacc(receiver, "kind"):
            return None
        return {"kind": tacc(receiver, "kind")}
    if name == "join":
        if len(arg_types) != 1 or tacc(arg_types[0], "kind") != "list":
            return None
        if tacc(tacc(arg_types[0], "elem"), "kind") != tacc(receiver, "kind"):
            return None
        return {"kind": tacc(receiver, "kind")}
    if name in {"find", "rfind", "index", "rindex", "count"} and len(arg_types) in {2, 3}:
        # find family with [start [, end]] slice bounds (#1641).
        if tacc(arg_types[0], "kind") != tacc(receiver, "kind"):
            return None
        for extra in arg_types[1:]:
            if tacc(extra, "kind") != "int":
                return None
        return {"kind": "int"}
    if name == "find" and len(arg_types) == 2:
        # `s.find(needle, start)` (issue #1246): the start is a code-point
        # index the runtime wraps like a subscript.
        if tacc(arg_types[0], "kind") != tacc(receiver, "kind") or tacc(arg_types[1], "kind") != "int":
            return None
        return {"kind": "int"}
    if name not in STR_METHODS:
        return None
    spec = STR_METHODS[name]
    if tacc(receiver, "kind") not in tget(spec, "kinds", {"str", "bytes"}):
        return None
    if tget(spec, "optional_bool"):
        # One optional bool argument (the `keepends` flag).
        if len(arg_types) > 1:
            return None
        if arg_types and tacc(arg_types[0], "kind") != "bool":
            return None
        if tacc(spec, "return") == "self_list":
            return {"kind": "list", "elem": {"kind": tacc(receiver, "kind")}}
        return {"kind": tacc(spec, "return")}
    if len(arg_types) != len(tacc(spec, "params")):
        return None
    for got, want in zip(arg_types, tacc(spec, "params"), strict=True):
        if want == "self":
            if tacc(got, "kind") != tacc(receiver, "kind"):
                return None
        elif tacc(got, "kind") != want:
            return None
    if tacc(spec, "return") == "self":
        return {"kind": tacc(receiver, "kind")}
    if tacc(spec, "return") == "self_list":
        return {"kind": "list", "elem": {"kind": tacc(receiver, "kind")}}
    return {"kind": tacc(spec, "return")}
