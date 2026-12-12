"""The compile-time statement executor (issue #1774, phase 2 core).

The executor runs pure user functions over the dict IR: assignments,
conditionals, the desugared loop machinery, container mutation, and
calls to other pure functions, bounded by fuel and depth budgets. The
oracle cases check computed answers against CPython's own semantics;
the refusal cases check that runtime-error shapes, unknown nodes and
runaway loops answer MISSING — never a wrong compile-time value.
"""

from __future__ import annotations

from pyscriptc.ctfe import execute_function, MISSING
from pyscriptc.lower import lower_source


def _load(src: str) -> dict:
    out = lower_source(src, "probe.py")
    return {f["name"]: ([p["name"] for p in f["params"]], f["body"]) for f in out["functions"]}


def test_loop_desugar_executes() -> None:
    fns = _load(
        """
def compute(x: int) -> int:
    total = 0
    for i in range(x):
        total += i * 2
    return total
"""
    )
    assert execute_function("compute", [4], fns) == 12
    assert execute_function("compute", [0], fns) == 0


def test_container_mutation_executes() -> None:
    fns = _load(
        """
def build(n: int) -> int:
    xs: list[int] = [1, 2]
    xs.append(3)
    xs[0] = 9
    total = 0
    for i in range(len(xs)):
        total += xs[i]
    return total
"""
    )
    assert execute_function("build", [0], fns) == 14


def test_dict_mutation_executes() -> None:
    fns = _load(
        """
def table() -> int:
    d: dict[str, int] = {"a": 1, "b": 2}
    d["c"] = 3
    return d["a"] + d["c"]
"""
    )
    assert execute_function("table", [], fns) == 4


def test_conditionals_and_recursion_execute() -> None:
    fns = _load(
        """
def fib(n: int) -> int:
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    )
    assert execute_function("fib", [10], fns) == 55


def test_string_accumulation_executes() -> None:
    fns = _load(
        """
def repeat_word(n: int) -> str:
    out = ""
    for i in range(n):
        out = out + "ab"
    return out
"""
    )
    assert execute_function("repeat_word", [3], fns) == "ababab"


def test_mutual_recursion_inside_depth_cap() -> None:
    fns = _load(
        """
def even(n: int) -> bool:
    if n == 0:
        return True
    return odd(n - 1)

def odd(n: int) -> bool:
    if n == 0:
        return False
    return even(n - 1)
"""
    )
    assert execute_function("even", [10], fns) is True
    assert execute_function("odd", [10], fns) is False


def test_infinite_loop_fences_on_fuel() -> None:
    fns = _load(
        """
def evil() -> int:
    while True:
        pass
    return 1
"""
    )
    assert execute_function("evil", [], fns) is MISSING


def test_runtime_error_shapes_refuse() -> None:
    fns = _load(
        """
def boom() -> int:
    x = 1
    y = 0
    return x // y
"""
    )
    # Division by zero raises catchably at runtime — folding it away
    # would change the program, so the execution refuses whole.
    assert execute_function("boom", [], fns) is MISSING


def test_unknown_statements_refuse() -> None:
    fns = _load(
        """
def raiser() -> int:
    raise ValueError("nope")
    return 1
"""
    )
    assert execute_function("raiser", [], fns) is MISSING


def test_deep_recursion_fences_at_the_cap() -> None:
    fns = _load(
        """
def down(n: int) -> int:
    if n == 0:
        return 0
    return down(n - 1)
"""
    )
    # 200 nested frames exceed the depth cap: the answer is the fence,
    # not a crash and not a wrong value.
    assert execute_function("down", [200], fns) is MISSING
    assert execute_function("down", [20], fns) == 0


def _lower_functions(source: str) -> dict:
    from pyscriptc.lower import lower_source

    out = lower_source(source, "probe.py")
    return {
        f["name"]: ([p["name"] for p in f.get("params", [])], f["body"])
        for f in out.get("functions", [])
    }


def test_global_registration_mutation_lands_in_the_shared_table():
    fns = _lower_functions(
        """
REGISTRY: dict[str, int] = {}

def register(name: str, code: int) -> int:
    REGISTRY[name] = code
    return code
"""
    )
    globals_table: dict = {"REGISTRY": {}}
    result = execute_function("register", ["handler", 42], fns, globals_table)
    assert result == 42
    assert globals_table["REGISTRY"] == {"handler": 42}
    execute_function("register", ["other", 7], fns, globals_table)
    assert globals_table["REGISTRY"] == {"handler": 42, "other": 7}


def test_global_get_miss_refuses():
    fns = _lower_functions(
        """
def read_it() -> int:
    return TABLE["x"]
"""
    )
    assert execute_function("read_it", [], fns, {}) is MISSING


def test_frames_share_the_globals_table():
    fns = _lower_functions(
        """
LOG: list[str] = {}

def inner(tag: str) -> int:
    LOG.append(tag)
    return 1

def outer() -> int:
    return inner("a") + inner("b")
""".replace("{}", "[]")
    )
    globals_table: dict = {"LOG": []}
    assert execute_function("outer", [], fns, globals_table) == 2
    assert globals_table["LOG"] == ["a", "b"]
