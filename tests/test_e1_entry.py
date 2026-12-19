"""E1 item 1: module-level statements lower into a synthesized entry function.

The precision requirement: a definition-only module produces byte-identical IR,
which means no entry function exists at all. A script gets one entry named
`main`, or `__entry__` when the module defines its own `main`; a `__main__`
guard's body joins the entry in source order. A `print` statement is still an
entry statement, but it emits no body node and a fence until item 2 lands.
"""

from __future__ import annotations

from pyscriptc.lower import lower_source
from pyscriptc.tirhash import hash_module_node
from pyscriptc.tirserde import dict_to_node, dict_to_type


def _entry(mod: dict) -> dict | None:
    return next((fn for fn in mod["functions"] if fn["name"] == mod["entry"]), None)


def test_definition_only_module_synthesizes_no_entry() -> None:
    mod = lower_source(
        """
import math

K: int = 3
S = "hi"

def probe() -> int:
    return K


if __name__ == "__main__":
    pass
"""
    )
    assert mod["entry"] is not None  # first function, the pre-E1 shape
    assert "main" not in {fn["name"] for fn in mod["functions"]}
    assert "__entry__" not in {fn["name"] for fn in mod["functions"]}
    assert mod["fences"] == []
    # Byte-identical with the pre-E1 module: a frozen probe shape. Hash moved
    # with the S1 IR_VERSION 2 stamp (#473) and again with the typed hasher
    # (#830, the one canonicity gate).
    assert hash_module_node(mod) == "1794e91296cba1e6c82d12706b2d9e173606567a215b155bdfa6273cfc99444b"


def test_simple_script_produces_entry_in_source_order() -> None:
    mod = lower_source(
        """
def f(x: int) -> int:
    return x * 2


for n in range(3):
    a: int = f(n)
    b: int = f(a + 1)
"""
    )
    entry = _entry(mod)
    assert entry is not None and entry["name"] == "main"
    assert entry["params"] == [] and dict_to_type(entry["returnType"]).kind == "none"
    # The for lowers to slot init plus a while; the loop body binds a then b
    # per iteration, in source order.
    assert [local["name"] for local in entry["locals"]][:1] == ["n"]
    assert [local["name"] for local in entry["locals"]][-2:] == ["a", "b"]
    found: list[str] = []

    def walk(stmts: list[object]) -> None:
        for stmt in stmts:
            node = dict_to_node(stmt)
            if node.kind == "assign" and node.target in {"a", "b"}:
                found.append(node.target)
            for child in (node.body, node.then, node.else_):
                if isinstance(child, list):
                    walk(child)

    walk(entry["body"])
    assert found == ["a", "b", "a", "b"]  # both while legs, a before b
    # Definitions first, then the entry.
    assert [fn["name"] for fn in mod["functions"]] == ["f", "main"]
    assert mod["fences"] == []


def test_main_guard_folds_into_the_entry() -> None:
    mod = lower_source(
        """
def f(x: int) -> int:
    return x * 2


if __name__ == "__main__":
    for n in range(3):
        a: int = f(n)
"""
    )
    entry = _entry(mod)
    assert entry is not None and entry["name"] == "main"
    assert [local["name"] for local in entry["locals"]][-1:] == ["a"]
    assert mod["fences"] == []


def test_guard_assign_only_stays_a_module() -> None:
    # Assignments are not script statements on their own: a module whose only
    # non-definition text is one assignment keeps the pre-E1 behavior - the
    # constant fence and no entry. A script needs a statement that runs.
    mod = lower_source(
        """
def f() -> int:
    return 1 // 0


if __name__ == "__main__":
    a: int = f()
"""
    )
    assert mod["entry"] == "f"
    assert "main" not in {fn["name"] for fn in mod["functions"]}
    assert "call to f is not lowered" in {x["message"] for x in mod["fences"]}


def test_user_defined_main_wins_entry_becomes_dunder_entry() -> None:
    mod = lower_source(
        """
def main() -> int:
    return 1


def helper() -> int:
    return 2


for i in range(1):
    r: int = helper()
"""
    )
    names = [fn["name"] for fn in mod["functions"]]
    assert names == ["main", "helper", "__entry__"]
    assert mod["entry"] == "__entry__"


def test_script_constants_before_the_entry_stay_constant() -> None:
    mod = lower_source(
        """
N: int = 100

def f(x: int) -> int:
    return x + N


for i in range(1):
    r: int = f(i)
"""
    )
    entry = _entry(mod)
    assert entry is not None and entry["name"] == "main"
    # N const-binds (it did before E1); the for is the entry and its loop
    # body binds r.
    found_r: list[bool] = []

    def walk_r(stmts: list[object]) -> None:
        for stmt in stmts:
            node = dict_to_node(stmt)
            if node.kind == "assign" and node.target == "r":
                found_r.append(True)
            for child in (node.body, node.then, node.else_):
                if isinstance(child, list):
                    walk_r(child)

    walk_r(entry["body"])
    assert found_r
    assert mod["fences"] == []
    # The constant is still there for readers: f's body inlines it.
    f_fn = next(fn for fn in mod["functions"] if fn["name"] == "f")
    read = dict_to_node(f_fn["body"][0]).value
    assert read.right.kind == "const" and read.right.svalue == "100"


def test_failed_constant_binding_joins_the_entry_in_a_script() -> None:
    # The callee must refuse the compile-time execution for the binding to
    # fail at all (issue #1818: pure calls fold now) - a division by zero is
    # the runtime-error shape the executor declines.
    mod = lower_source(
        """
def fact(n: int) -> int:
    r: int = n // 0
    return r


f: int = fact(30)
print(f)
"""
    )
    entry = _entry(mod)
    assert entry is not None and entry["name"] == "main"
    # The print lowers too (E1 item 2), so the entry carries both statements.
    assert [dict_to_node(stmt).kind for stmt in entry["body"]] == ["assign", "expr"]
    assert mod["fences"] == []
    assert "call to fact is not lowered" not in {f["message"] for f in mod["fences"]}


def test_assign_only_module_binds_the_container_slot() -> None:
    # A module whose only non-definition text is one container assignment
    # binds the identity slot: the set is runtime state, so the constant
    # replay would hand each read a fresh object. Before #2318 the shape
    # fenced "a module assignment must be a constant"; the slot is the
    # correct compilation, verified byte-identical against CPython in
    # tests/test_module_call_identity.py. The module keeps its
    # definition-only shape: no entry synthesis for one assignment.
    mod = lower_source(
        """
ARCHS = {1 + 2, 4}

def probe() -> int:
    return 0
"""
    )
    assert mod["entry"] == "probe"
    assert "main" not in {fn["name"] for fn in mod["functions"]}
    assert "a module assignment must be a constant" not in {f["message"] for f in mod["fences"]}


def test_guard_else_stays_dropped() -> None:
    # An `else` under a `__name__` test never runs as `__main__`: only the
    # guard body joins the entry, so no local b exists.
    mod = lower_source(
        """
def f(x: int) -> int:
    return x * 2


if __name__ == "__main__":
    for n in range(3):
        a: int = f(n)
else:
    b: int = f(1)
"""
    )
    entry = _entry(mod)
    assert entry is not None and entry["name"] == "main"
    assert [local["name"] for local in entry["locals"]][-1:] == ["a"]
    assert "b" not in [local["name"] for local in entry["locals"]]
    assert mod["fences"] == []


def test_package_unit_never_synthesizes_an_entry() -> None:
    import ast

    from pyscriptc.lower import Lowerer

    source = """
def f() -> int:
    return 1


print(f())
"""
    lowerer = Lowerer("pkg.py", source)
    lowerer.module_name = "pkg.mod"
    mod = lowerer.module(ast.parse(source))
    names = {fn["name"] for fn in mod["functions"]}
    assert "main" not in names and "__entry__" not in names


def test_module_class_annotation_never_fences_not_lowered() -> None:
    # Issue #1670: the binding scan runs before the class collection, so an
    # annotation naming one of the module's own classes used to fence PS1106
    # "names a type that is not lowered" — a wrong-layer lie, since the class
    # lowers fine. The scan resolves the annotation optimistically now, and
    # the fence the binding earns is about the value, never about the class.
    mod = lower_source(
        """
from dataclasses import dataclass

@dataclass
class Rec:
    name: str

r: Rec = Rec(name="abc")
"""
    )
    assert "names a type that is not lowered" not in {f["message"] for f in mod["fences"]}


def test_unknown_annotation_still_fences_not_lowered() -> None:
    # The optimistic resolution is scoped to the module's own classes: a name
    # nothing defines keeps the exact PS1106 it always raised.
    mod = lower_source(
        """
r: Nope = 5
"""
    )
    assert "the annotation Nope names a type that is not lowered" in {f["message"] for f in mod["fences"]}


def test_script_mutation_read_in_a_function_fences_at_the_binding() -> None:
    """Issue #1892: the hidden scan must count Stores, not mere reads - a
    function that reads a script-mutated module name is exactly the case
    the binding-site fence exists for, and the compile must raise it
    instead of lowering uninitialized memory (the segfault repro). The
    mutation must resist the compile-time execution for the fence to be the
    answer at all (#1818's module-statement execution folds a provable loop
    away), so the shape reads input() - the runtime dependence the executor
    declines."""
    mod = lower_source(
        """
LAT1: str = ""
for _c in range(3):
    LAT1 = LAT1 + input()

def main() -> None:
    print(LAT1)

main()
"""
    )
    assert any("binds inside the script body" in fence["message"] for fence in mod["fences"])


def test_function_local_shadow_store_still_keeps_the_constant() -> None:
    """The scan's Store filter preserves the shadowing case: a function
    that BINDS the name locally does hide it, so an unmutated module
    constant stays a constant and nothing fences."""
    mod = lower_source(
        """
X = 1

def f() -> int:
    X = 2
    return X

print(f())
"""
    )
    assert mod["fences"] == []


def test_script_mutation_read_only_in_the_entry_still_lowers() -> None:
    """The positive case: script-mutated, read only inside the entry
    itself - no invisible read, no fence."""
    mod = lower_source(
        """
count = 0
for i in range(3):
    count = count + 1
print(count)
"""
    )
    assert mod["fences"] == []
