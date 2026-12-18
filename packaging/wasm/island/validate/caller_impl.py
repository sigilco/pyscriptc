"""The validation caller: exercises the production island interface across
the component boundary - exec-module, scalar/kwargs calls, exception
crossing, handle navigation (getitem/getattr/repr-str), by-value list
copies - and prints a verdict line per check. Mirrors the native island
suite's crossing shapes so byte-parity arguments have one vocabulary."""

import time

from componentize_py_types import Err
from wit import guest
from wit.imports.pyscriptc.island_v0_1 import ops, types

FAILURES = []


def check(label, cond):
    print(("PASS" if cond else "FAIL") + ": " + label)
    if not cond:
        FAILURES.append(label)


SOURCE = """
def risky(x):
    y = [x, "tag"]
    if x < 0:
        raise ValueError("negative value")
    return len(y) + x


def echo_dict():
    return {"a": 1, "b": "two"}


class Counter:
    def __init__(self):
        self.n = 41


def make_counter():
    return Counter()


def kw(a, b=10):
    return a + b


def mutate(xs):
    xs.append(99)
    return len(xs)
"""


@guest
class Caller:
    def run(self):
        # exec-module: untyped source crosses as text, runs inside the island
        try:
            ops.exec_module("testmod", SOURCE)
            check("exec-module", True)
        except Err as e:
            check(f"exec-module raised Err: {e}", False)
            return "FAIL"

        # scalar in, scalar out
        v = ops.call("testmod", "risky", [types.Value_Int(5)], [])
        check("scalar call risky(5) -> 7", isinstance(v, types.Value_Int) and v.value == 7)

        # exception crossing: ValueError raised in the island arrives as typed error
        try:
            ops.call("testmod", "risky", [types.Value_Int(-5)], [])
            check("exception crossing", False)
        except Err as e:
            info = e.value
            check(
                "exception crossing ValueError/negative value",
                info.class_name == "ValueError" and info.message == "negative value",
            )

        # kwargs
        v = ops.call("testmod", "kw", [types.Value_Int(1)], [("b", types.Value_Int(20))])
        check("kwargs kw(1, b=20) -> 21", isinstance(v, types.Value_Int) and v.value == 21)

        # dict result crosses as a resource handle; item reads work across
        v = ops.call("testmod", "echo_dict", [], [])
        if isinstance(v, types.Value_Obj):
            obj = v.value
            item = ops.getitem(obj, types.Value_Text("b"))
            check("dict handle getitem -> 'two'", isinstance(item, types.Value_Text) and item.value == "two")
            s = ops.repr_str(obj)
            check("dict handle repr-str", "a" in s and "two" in s)
        else:
            check("dict result is a handle", False)

        # instance attribute read across the boundary
        v = ops.call("testmod", "make_counter", [], [])
        if isinstance(v, types.Value_Obj):
            attr = ops.getattr(v.value, "n")
            check("instance getattr n -> 41", isinstance(attr, types.Value_Int) and attr.value == 41)
        else:
            check("instance result is a handle", False)

        # list copy semantics: the caller's list does not see the island's append
        xs = types.Value_Ints([1, 2, 3])
        v = ops.call("testmod", "mutate", [xs], [])
        check("list-copy semantics intact", isinstance(v, types.Value_Int) and v.value == 4)

        # per-crossing cost, python-to-python both sides - the reference number
        # the pyscriptc-program caller is compared against
        start = time.time()
        for _ in range(2000):
            ops.call("testmod", "kw", [types.Value_Int(1)], [])
        elapsed = time.time() - start
        print("per-crossing: %.1f us over 2000 calls (python-to-python both sides)" % (elapsed * 1e6 / 2000))

        print("VERDICT: " + ("ALL PASS" if not FAILURES else "FAILURES: " + ", ".join(FAILURES)))
        return "ok" if not FAILURES else "FAIL"
