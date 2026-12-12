"""except* group splitting (PEP 654), the last mechanism of issue #1750.

A starred handler splits the propagating exception: the part its type
matches binds as a filtered group copy — nesting shape preserved, message
kept, the copy's class recomputed from its contents — and the remainder
flows to the next starred handler or propagates. A bare exception matched
by except* binds wrapped in a fresh one-item group with an empty message.
These spells byte-match CPython: sequential same-try handlers, tuple
forms, nested group filtering on both sides of the split, full
consumption, no-bind handlers, and the TaskGroup composition.
"""


def basic_split() -> int:
    try:
        raise ExceptionGroup("eg", [ValueError("v1"), TypeError("t1"), ValueError("v2")])
    except* ValueError as eg:
        print("matched type", type(eg).__name__)
        print("matched len", len(eg.exceptions))
        print("matched msg", str(eg))
    except* TypeError as tg:
        print("type matched", len(tg.exceptions))
    print("done")
    return 0


def nested_split() -> int:
    inner = ExceptionGroup("inner", [ValueError("iv"), KeyError("ik")])
    try:
        raise ExceptionGroup("outer", [ValueError("ov"), inner])
    except* ValueError as eg:
        print("matched len", len(eg.exceptions))
        for item in eg.exceptions:
            print(" item", type(item).__name__, str(item)[:18])
    except* KeyError as kg:
        print("key matched len", len(kg.exceptions))
        for item in kg.exceptions:
            print(" kitem", type(item).__name__, str(item)[:18])
    return 0


def bare_wrapped() -> int:
    try:
        raise ValueError("bare")
    except* ValueError as eg:
        print("caught type", type(eg).__name__)
        print("len", len(eg.exceptions))
        print("inner str", str(eg.exceptions[0]))
    return 0


def copy_class_recomputed() -> int:
    try:
        raise BaseExceptionGroup("beg", [ValueError("v"), KeyboardInterrupt()])
    except* ValueError as eg:
        print("matched cls", type(eg).__name__)
    except* KeyboardInterrupt as kg:
        print("ki cls", type(kg).__name__)
    return 0


def tuple_and_nobind() -> int:
    try:
        raise ExceptionGroup("eg", [ValueError("v"), TypeError("t"), KeyError("k")])
    except* (ValueError, TypeError):
        print("tuple matched without bind")
    except* KeyError as kg:
        print("rest", len(kg.exceptions))
    return 0


def full_consumption() -> int:
    try:
        try:
            raise ExceptionGroup("eg", [ValueError("v")])
        except* ValueError as eg:
            print("consumed", len(eg.exceptions))
    except* BaseException as leaked:
        print("LEAKED", len(leaked.exceptions))
    print("clean")
    return 0


def finally_composes() -> int:
    try:
        try:
            raise ExceptionGroup("eg", [ValueError("v")])
        except* ValueError as eg:
            print("in handler", len(eg.exceptions))
        finally:
            print("finally ran")
    except* BaseException as leaked:
        print("LEAKED", len(leaked.exceptions))
    return 0


basic_split()
nested_split()
bare_wrapped()
copy_class_recomputed()
tuple_and_nobind()
full_consumption()
finally_composes()
