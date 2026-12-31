"""Statement lowering helpers and the narrow/unpack family.

Split verbatim from `lower._stmt` (E0 move for #852). `StmtAMixin` holds
the narrow/type-inference and unpack method family that moved out of
`StmtMixin`, and this module keeps the module-level helper definitions the
`_stmt` family shares (the dict-IR builders, the loop-flag plumbing, and
the jump detectors) at module level, so they stay reachable unqualified
from every module in the family. Every definition below is the code that
lived in `lower._stmt`, unchanged: the IR and diagnostics are
byte-identical.
"""

from __future__ import annotations

import ast
import copy
from typing import TYPE_CHECKING, Any  # noqa: F401  # moved-verbatim import

from pyscriptc import _irnode as _ir  # noqa: F401  # moved-verbatim import
from pyscriptc.ir import types_equal  # noqa: F401  # moved-verbatim import
from pyscriptc.lower._core import (
    _BARE_CONTAINER_NAMES,  # noqa: F401  # moved-verbatim import
    Fence,  # noqa: F401  # moved-verbatim import
    _any_contains,  # noqa: F401  # moved-verbatim import
    _assign,  # noqa: F401  # moved-verbatim import
    _attr,  # noqa: F401  # moved-verbatim import
    _binary_int,  # noqa: F401  # moved-verbatim import
    _compare,  # noqa: F401  # moved-verbatim import
    _concat_str,  # noqa: F401  # moved-verbatim import
    _const_bool,  # noqa: F401  # moved-verbatim import
    _const_int,  # noqa: F401  # moved-verbatim import
    _const_none,  # noqa: F401  # moved-verbatim import
    _const_str,  # noqa: F401  # moved-verbatim import
    _dotted,  # noqa: F401  # moved-verbatim import
    _has_typevar,  # noqa: F401  # moved-verbatim import
    _is_none_expr,  # noqa: F401  # moved-verbatim import
    _item,  # noqa: F401  # moved-verbatim import
    _len_call,  # noqa: F401  # moved-verbatim import
    _maybe_type_kind,  # noqa: F401  # moved-verbatim import
    _name,  # noqa: F401  # moved-verbatim import
    _node_kind,  # noqa: F401  # moved-verbatim import
    _node_type_kind,  # noqa: F401  # moved-verbatim import
    _raise_value,  # noqa: F401  # moved-verbatim import
    _show,  # noqa: F401  # moved-verbatim import
    _tuple_assign,  # noqa: F401  # moved-verbatim import
    _type_kind,  # noqa: F401  # moved-verbatim import
    _zero,  # noqa: F401  # moved-verbatim import
)
from pyscriptc.lower._misc_emit import _one_identity_note
from pyscriptc.tacc import tacc, tget, thas, tset
from pyscriptc.tirserde import dict_to_node, dict_to_type, node_to_dict  # noqa: F401  # moved-verbatim import

if TYPE_CHECKING:
    from pyscriptc.lower import Lowerer  # noqa: F401  # moved-verbatim import


def dict_to_list(items: list[dict[str, Any]]) -> list[Any]:
    """The typed nodes one dict-IR statement list spells."""
    return [dict_to_node(item) for item in items]


def _body_nodes(body: list[dict[str, Any]]) -> list[Any]:
    return dict_to_list(body)


def _pass_stmt(span: dict[str, Any]) -> dict[str, Any]:
    return dict_to_node({"kind": "pass", "span": span})


def _expr_wrap(expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.expr_stmt(dict_to_node(expr), _mk_span_of(span))


def _empty_container_expr(node: ast.expr) -> bool:
    """An initializer that carries no element type (issue #483): an empty
    `[]`/`{}`/set display or a nullary `list()`/`dict()`/`set()` call, so
    the body's mutations are what pin the bare annotation's `any` slots."""
    if isinstance(node, (ast.List, ast.Set)):
        return not node.elts
    if isinstance(node, ast.Dict):
        return not node.keys
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.args:
        return node.func.id in _BARE_CONTAINER_NAMES
    return False


def _mk_span_of(span: dict[str, Any]) -> Any:
    from pyscriptc.tirserde import dict_to_span

    return dict_to_span(span)


def _merge_proofs(left: dict[str, dict[str, Any]], right: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Merge two proof sets: a name both sides prove keeps the proof only
    when both sides prove the same arm."""
    merged = dict(left)
    for key, arm in right.items():
        if key in merged and not types_equal(merged[key], arm):
            merged.pop(key)
            continue
        tset(merged, key, arm)
    return merged


def _isinstance_arm(target: ast.expr) -> dict[str, Any] | None:
    """The arm type an `isinstance` target names, or None when the target is
    not one of the sum's arms (issue #1280).

    The names are the lowered scalars and the two containers, the same set
    `_isinstance` accepts for a dynamic value. A class target is not an arm
    of the sum, so it keeps its compile-time fence and proves nothing here.
    `list[T]`/`dict[K, V]` spellings fence in `_isinstance` and prove
    nothing here either.

    The two container arms carry the sum's own element and value types: the
    list arm is a sequence of tagged cells and the dict arm a map from a
    str key to a tagged cell, so a narrowed list reads as `list[object]`
    and a narrowed dict as `dict[str, object]`.
    """
    if not isinstance(target, ast.Name):
        return None
    kind = target.id
    if kind in {"int", "float", "bool", "str"}:
        return {"kind": kind}
    if kind == "list":
        return {"kind": "list", "elem": {"kind": "dynval"}}
    if kind == "dict":
        return {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "dynval"}}
    return None


def _if_stmt(
    cond: dict[str, Any], then: list[dict[str, Any]], span: dict[str, Any], else_: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    from pyscriptc.tirserde import dict_to_span

    return _ir.if_stmt(
        dict_to_node(cond),
        [dict_to_node(item) for item in then],
        [dict_to_node(item) for item in (else_ or [])],
        dict_to_span(span),
    )


def _while_loop(cond: dict[str, Any], body: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any]:
    from pyscriptc.tirserde import dict_to_span

    return _ir.while_stmt(dict_to_node(cond), [dict_to_node(item) for item in body], dict_to_span(span))


def _unary_not(operand: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.unary("not", dict_to_node(operand), dict_to_type({"kind": "bool"}), _mk_span_of(span))


def _walk_assigns(body: list[ast.stmt]) -> list[ast.stmt]:
    """The assignments in a branch body, nested `with`/`if` blocks included.

    The assigned-type narrowing reads the value a branch leaves in the
    name, and that value may sit inside a `with open(...) as fp:` block
    (the iniconfig `if data is None:` shape). A nested `def` is not
    walked: it has its own locals.
    """
    out: list[ast.stmt] = []
    stack: list[ast.stmt] = list(body)
    while stack:
        stmt = stack.pop(0)
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            out.append(stmt)
            continue
        if isinstance(stmt, ast.For):
            stack = [*stack, *stmt.body, *stmt.orelse]
        elif isinstance(stmt, ast.While):
            stack = [*stack, *stmt.body, *stmt.orelse]
        elif isinstance(stmt, ast.If):
            stack = [*stack, *stmt.body, *stmt.orelse]
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            stack = [*stack, *stmt.body]
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            stack = [*stack, *stmt.body, *stmt.orelse, *stmt.finalbody]
    return out


class StmtAMixin:
    def _plain_class_elem(self, elem: dict[str, Any]) -> bool:
        """A user class iterates like any pointer element; synthetic runtime classes do not.

        `Match` is the one synthetic exception: a finditer list materializes
        each cell on the heap and the element is the same pointer a user
        class carries, so the read is the plain pointer copy.
        """
        if _type_kind(elem) != "class":
            return False
        if tacc(elem, "name") in {"Match", "Field", "TarInfo"}:
            # `dataclasses.fields` materializes each Field cell on the heap
            # like a user-class record (issue #1819) - the same pointer
            # shape Match carries. TarInfo is the archive-lane twin: the
            # runtime materializes one cell per member behind getmembers.
            return True
        info = self.classes.get(tacc(elem, "name"), {})
        return bool(tget(info, "tuple")) or not tget(info, "synthetic")

    def _narrowable(self, name: str) -> bool:
        typ = self.locals.get(name)
        return typ is not None and bool(tget(typ, "optional")) and name not in self.fn_globals

    def _narrow_probe_key(self, node: ast.expr) -> str | None:
        """The `opt_unwrap` key an `is None` probe proves: a local name,
        or `base.attr` for a one-level attribute read off a local."""
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return f"{node.value.id}.{node.attr}"
        return None

    def _narrow_opt_type(self, key: str) -> dict[str, Any] | None:
        """The tagged-optional type `key` narrows to, or None when the
        probe is not a narrowable optional. A `base.attr` key resolves
        the field's declared type on the base's class; globals stay out
        on either side of the dot."""
        if not thas(key, "."):
            if key in self.fn_globals:
                return None
            typ = self.locals.get(key)
            return typ if typ is not None and tget(typ, "optional") else None
        base, _, attr = key.partition(".")
        if base in self.fn_globals:
            return None
        btyp = self.locals.get(base)
        if btyp is None or tget(btyp, "kind") != "class" or tget(btyp, "optional"):
            return None
        for field in tget(self.classes.get(tget(btyp, "name", ""), {}), "fields", []):
            if tget(field, "name") == attr:
                ftyp = tget(field, "type")
                return (
                    ftyp
                    if (isinstance(ftyp, dict) or hasattr(ftyp, "__dataclass_fields__")) and tget(ftyp, "optional")
                    else None
                )
        return None

    def _key_rebinds(self, key: str, scopes: list[ast.stmt] | ast.expr) -> bool:
        """Whether `key` is rebound anywhere in `scopes`: a Store/Del of
        the name itself, or for a `base.attr` key a Store/Del of the
        attribute or of the base name."""
        items = scopes if isinstance(scopes, list) else [scopes]
        if not thas(key, "."):
            return any(
                isinstance(inner, ast.Name) and inner.id == key and isinstance(inner.ctx, (ast.Store, ast.Del))
                for item in items
                for inner in ast.walk(item)
            )
        base, _, attr = key.partition(".")
        for item in items:
            for inner in ast.walk(item):
                if isinstance(inner, ast.Name) and inner.id == base and isinstance(inner.ctx, (ast.Store, ast.Del)):
                    return True
                if (
                    isinstance(inner, ast.Attribute)
                    and inner.attr == attr
                    and isinstance(inner.value, ast.Name)
                    and inner.value.id == base
                    and isinstance(inner.ctx, (ast.Store, ast.Del))
                ):
                    return True
        return False

    def _narrow_names(self, test: ast.expr) -> tuple[set[str], set[str]]:
        """The tagged optionals a test proves set when it is true and when it is false.

        `x is not None` and a bare `x` prove x set when true; `x is None`
        proves it when false; `not` swaps the two; `a and b` proves the union
        of both sides when true and what both sides prove when false; `a or b`
        is the dual. A walrus target inside the test is never narrowed.
        """
        none: set[str] = set()
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            when_true, when_false = self._narrow_names(test.operand)
            return when_false, when_true
        if isinstance(test, ast.Name):
            return ({test.id} if self._narrowable(test.id) else none), none
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Is, ast.IsNot)):
            left, right = test.left, test.comparators[0]
            probe = left if _is_none_expr(right) else right if _is_none_expr(left) else None
            key = self._narrow_probe_key(probe) if probe is not None else None
            if key is not None and self._narrow_opt_type(key) is not None:
                if isinstance(test.ops[0], ast.IsNot):
                    return {key}, none
                return none, {key}
            return none, none
        if isinstance(test, ast.BoolOp):
            parts = [self._narrow_names(value) for value in test.values]
            trues = [part[0] for part in parts]
            falses = [part[1] for part in parts]
            if isinstance(test.op, ast.And):
                return set().union(*trues), set.intersection(*falses)
            return set.intersection(*trues), set().union(*falses)
        return none, none

    def _narrow_assigned_type(self, body: list[ast.stmt], name: str) -> dict[str, Any] | None:
        """The tagged-optional type a branch leaves `name` at, or None.

        The narrowing rule for `if x is None: x = <value>`: the value's
        own type is the fact the branch leaves behind, so the name reads
        as that type after the branch (the iniconfig
        `if data is None: data = fp.read()` shape). The narrowed type is
        the optional wrapper around the assigned type, because the read
        projects the `_val` cell off the same tagged slot the branch
        wrote into.

        One assignment to the name decides; a branch that assigns the
        name twice (or assigns it a type the narrowable optional's
        payload does not match) proves nothing.
        """
        opt = self._narrow_opt_type(name)
        if opt is None:
            return None
        payload = tget(opt, "elem")
        if payload is None or isinstance(payload, (str, int, bool, list)):
            return None
        found: dict[str, Any] | None = None
        for stmt in _walk_assigns(body):
            if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                continue
            target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
            if not isinstance(target, ast.Name) or target.id != name:
                continue
            if found is not None:
                # Two assignments: the branch's end value is not one type.
                return None
            if stmt.value is None:
                return None
            # The value's own type is the fact the branch leaves behind.
            # The peek lowers it speculatively; a value the peek cannot
            # type (an ABI call like `fp.read()`) falls back to the
            # optional's payload: the assignment must be compatible with
            # the declared `T | None`, and a `None` value would be a type
            # error, so the branch leaves a `T` behind.
            try:
                found = self._infer_type_of(stmt.value)
            except Fence:
                found = None
            if found is None:
                found = payload
        if found is None or tget(found, "optional") or tget(found, "kind") == "none":
            return None
        if not types_equal(found, payload):
            # The branch assigned a type the optional does not carry: the
            # tagged cell would hold a different shape, so the read stays
            # the optional.
            return None
        return opt

    def _narrowed(self, names: set[str], scope: list[ast.stmt] | ast.expr, body: Any) -> Any:
        """Run `body()` with `names` narrowed, minus any name rebound in `scope`."""
        scopes = scope if isinstance(scope, list) else [scope]
        usable = {
            name for name in names if self._narrow_opt_type(name) is not None and not self._key_rebinds(name, scopes)
        }
        saved = dict(self.opt_unwrap)
        for name in usable:
            opt = self._narrow_opt_type(name)
            if opt is not None:
                tset(self.opt_unwrap, name, opt)
        try:
            return body()
        finally:
            self.opt_unwrap = saved

    def _nonzero_local(self, name: str) -> bool:
        """Whether `name` is a local int eligible for the phantom nonzero proof.

        Closure cells are outside the proof discipline: a nested function can
        rebind its captured outer int between the guard and the division,
        including through `nonlocal`. The spike stays conservative and drops
        every proof in a function whose body contains any nested callable.
        """
        typ = self.locals.get(name)
        if typ is None or _type_kind(typ) != "int" or name in self.fn_globals or name in self.fn_nonlocals:
            return False
        scan = getattr(self, "_nonzero_closure_scan", None)
        if scan is None or scan[0] is not self.fn_body:
            has_nested_callable = any(
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                for stmt in self.fn_body
                for node in ast.walk(stmt)
            )
            scan = (self.fn_body, has_nested_callable)
            self._nonzero_closure_scan = scan
        return not scan[1]

    def _zero_literal(self, node: ast.expr) -> bool:
        """Whether `node` is exactly a numeric zero literal, excluding bool."""
        return isinstance(node, ast.Constant) and type(node.value) in {int, float} and node.value == 0

    def _nonzero_names(self, test: ast.expr) -> tuple[set[str], set[str]]:
        """The int locals a test proves nonzero when true and when false.

        A walrus inside the test invalidates the proof conservatively: the
        comparison may have read the old value before the test rebinds the
        name, so the branch cannot reuse the fact.
        """
        yes, no = self._nonzero_names_unfiltered(test)
        yes = {name for name in yes if not self._key_rebinds(name, test)}
        no = {name for name in no if not self._key_rebinds(name, test)}
        return yes, no

    def _nonzero_names_unfiltered(self, test: ast.expr) -> tuple[set[str], set[str]]:
        """The proof lattice before walrus invalidation.

        This is the refinement spike's proof source: the fact stays in the
        compiler, never in the int representation. `x != 0` proves x on its
        true arm, `x == 0` proves it on the false arm, a bare int truth test
        proves it on the true arm, `not` swaps the arms, `and` carries every
        operand's true proof, and `or` keeps only the proof every operand
        shares. Zero-valued arms are not tracked because they buy no
        division fact.
        """
        empty: set[str] = set()
        if isinstance(test, ast.BoolOp):
            if isinstance(test.op, ast.And):
                trues: set[str] = set()
                for value in test.values:
                    part_true, _ = self._nonzero_names_unfiltered(value)
                    trues.update(part_true)
                return trues, empty
            if isinstance(test.op, ast.Or):
                true_parts: list[set[str]] = []
                for value in test.values:
                    part_true, _ = self._nonzero_names_unfiltered(value)
                    true_parts.append(part_true)
                if not true_parts:
                    return empty, empty
                shared = set(true_parts[0])
                for part in true_parts[1:]:
                    shared.intersection_update(part)
                return shared, empty
            return empty, empty
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            yes, no = self._nonzero_names_unfiltered(test.operand)
            return no, yes
        if isinstance(test, ast.Name) and self._nonzero_local(test.id):
            return {test.id}, empty
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
            name: str | None = None
            if isinstance(test.left, ast.Name) and self._zero_literal(test.comparators[0]):
                name = test.left.id
            elif self._zero_literal(test.left) and isinstance(test.comparators[0], ast.Name):
                name = test.comparators[0].id
            if name is not None and self._nonzero_local(name):
                if isinstance(test.ops[0], ast.NotEq):
                    return {name}, empty
                if isinstance(test.ops[0], ast.Eq):
                    return empty, {name}
        return empty, empty

    def _narrowed_nonzero(self, names: set[str], scope: list[ast.stmt] | ast.expr, body: Any) -> Any:
        """Run `body()` with the phantom nonzero proofs `names` carries."""
        if isinstance(scope, list):
            # A statement-list scope does not refuse the proof over a later
            # rebinding: the `_body` loop invalidates the fact statement by
            # statement, so a use before the rebinding still lowers under
            # the proof and a use after it does not.
            usable = {name for name in names if self._nonzero_local(name)}
        else:
            # An expression scope has no per-statement flow, so it keeps
            # the blanket rebinding refusal.
            usable = {name for name in names if self._nonzero_local(name) and not self._key_rebinds(name, [scope])}
        saved = set(self.nonzero_ints)
        self.nonzero_ints.update(usable)
        try:
            return body()
        finally:
            self.nonzero_ints = saved

    def _stmt_rebinds(self, stmt: ast.stmt, name: str) -> bool:
        """Whether one statement rebinds `name` (issue #1280).

        A rebinding drops the dynamic-value proof from that statement on:
        the name holds a fresh value, so the narrowed projection would read
        the wrong cell. The walk covers the statement's own nested scopes
        (a loop body, a nested function's body is not walked: a nested
        function has its own locals).
        """
        for inner in ast.walk(stmt):
            if isinstance(inner, ast.Name) and inner.id == name and isinstance(inner.ctx, (ast.Store, ast.Del)):
                return True
        return False

    def _narrow_dyn_names(self, test: ast.expr) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        """The dynamic-value locals an `isinstance` test proves, and the arm
        each proves (issue #1280).

        The first dict is what the test proves when it is true, the second
        what it proves when it is false. `isinstance(x, T)` on a `dynval`
        local narrows x to T inside the taken branch: a read of x there
        lowers to the arm's projection off the same cell. The false side
        proves nothing: the complement of one arm is the rest of the sum,
        which is not one type. `not isinstance(x, T)` swaps the two sides.
        `a and b` carries both sides' proofs into the taken branch; `a or
        b` carries none, because only one of the two tests ran. A
        rebinding anywhere in the branch kills the proof, the same rule
        the optional narrowing applies.
        """
        none: dict[str, dict[str, Any]] = {}
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            when_true, when_false = self._narrow_dyn_names(test.operand)
            return when_false, when_true
        if isinstance(test, ast.Call) and isinstance(test.func, ast.Name) and test.func.id == "isinstance":
            if len(test.args) != 2 or not isinstance(test.args[0], ast.Name):
                return none, none
            name = test.args[0].id
            typ = self.locals.get(name)
            if typ is None or _type_kind(typ) != "dynval" or name in self.fn_globals:
                return none, none
            arm = _isinstance_arm(test.args[1])
            if arm is None:
                return none, none
            return {name: arm}, none
        if isinstance(test, ast.BoolOp):
            if isinstance(test.op, ast.And):
                # `a and b` is true when both are true, so the taken branch
                # carries both sides' proofs; the false branch carries only
                # what both sides prove when false.
                trues: dict[str, dict[str, Any]] = {}
                falses: dict[str, dict[str, Any]] = {}
                for value in test.values:
                    part_true, part_false = self._narrow_dyn_names(value)
                    for key, arm in part_true.items():
                        if key in trues and not types_equal(trues[key], arm):
                            # Two different arms proven for one name: the
                            # proof is contradictory, so keep neither.
                            return none, none
                        tset(trues, key, arm)
                    falses = _merge_proofs(falses, part_false)
                return trues, falses
            # `a or b` is true when either is true, so the taken branch
            # carries only what both sides prove when true, and the false
            # branch carries both sides' false proofs.
            trues = none
            falses: dict[str, dict[str, Any]] = {}
            for value in test.values:
                part_true, part_false = self._narrow_dyn_names(value)
                trues = _merge_proofs(trues, part_true)
                falses = _merge_proofs(falses, part_false)
            return trues, falses
        return none, none

    def _narrow_union_names(
        self, test: ast.expr, non_none: frozenset[str] = frozenset()
    ) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        """The discriminated-union locals an `isinstance` test proves, and the
        arm each proves (issue #1677).

        Mirrors `_narrow_dyn_names`: `isinstance(x, Cat)` on a union local
        narrows x to Cat inside the taken branch, where a read projects the
        payload out of the tagged cell typed as the arm. The false side
        proves the complement arms only when exactly one remains: a two-arm
        union minus one arm is the other arm. `not` swaps the sides. `and`
        carries both sides' true proofs only: its false branch may be decided
        by an earlier operand before a later test runs, so no later
        complement proof holds there. `or` carries none.
        """
        none: dict[str, dict[str, Any]] = {}
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            when_true, when_false = self._narrow_union_names(test.operand, non_none)
            return when_false, when_true
        if isinstance(test, ast.Call) and isinstance(test.func, ast.Name) and test.func.id == "isinstance":
            if len(test.args) != 2 or not isinstance(test.args[0], ast.Name) or isinstance(test.args[1], ast.Tuple):
                return none, none
            name = test.args[0].id
            typ = self.locals.get(name)
            if typ is None or name in self.fn_globals:
                return none, none
            effective = typ
            if tget(typ, "optional") and (name in self.opt_unwrap or name in non_none):
                # `Cat | Dog | None` stores the union as the optional's
                # payload. A preceding non-None proof (including the left
                # side of an `and` chain) makes that payload the effective
                # union the isinstance test reads.
                effective = tget(typ, "elem") or {}
            if tget(effective, "kind") == "union" and tget(effective, "union"):
                arms = tget(effective, "arms") or []
            else:
                uinfo = self.classes.get(tget(effective, "name") or "") if tget(effective, "kind") == "class" else None
                if uinfo is None or not tget(uinfo, "union"):
                    return none, none
                arms = tget(uinfo, "arms") or []
            try:
                want_type = self._isinstance_type(test.args[1])
            except Fence:
                return none, none
            overlaps = []
            for arm in arms:
                if self._isinstance_holds(arm, want_type):
                    overlaps.append(arm)
                elif self._isinstance_holds(want_type, arm):
                    # A base-class arm can hold the tested subclass even though
                    # the union tag itself stays the base arm. A true test then
                    # proves the narrower target, not the whole arm.
                    overlaps.append(want_type)
            when_true = {name: overlaps[0]} if len(overlaps) == 1 else {}
            if not when_true and tget(want_type, "kind") == "int":
                overlap_kinds = {tget(arm, "kind") for arm in overlaps}
                if overlap_kinds and overlap_kinds <= {"bool", "int"}:
                    # bool is an int subclass and the union scalar cell stores
                    # both shapes in the same integer word, so an isinstance-int
                    # proof may project either overlapping arm as int.
                    when_true = {name: {"kind": "int"}}
            # The complement removes every arm the test could match. It is a
            # proof only when exactly one arm remains: `Cat | Dog` minus Cat
            # is Dog, while a wider remainder is still a union.
            rest = [arm for arm in arms if not self._isinstance_holds(arm, want_type)]
            when_false = {name: rest[0]} if len(rest) == 1 else {}
            return when_true, when_false
        if isinstance(test, ast.BoolOp):
            if isinstance(test.op, ast.And):
                trues: dict[str, dict[str, Any]] = {}
                proven_non_none = set(non_none)
                for value in test.values:
                    part_true, _ = self._narrow_union_names(value, frozenset(proven_non_none))
                    for key, arm in part_true.items():
                        if key in trues and not types_equal(trues[key], arm):
                            trues.pop(key)
                        elif key not in trues:
                            tset(trues, key, arm)
                    # The conjunction's false side is not a proof that any
                    # particular operand was evaluated and failed: an earlier
                    # operand may already have decided it. In particular
                    # `x is not None and isinstance(x, Cat)` is false both
                    # for None and for Dog, so the second operand's
                    # complement must not narrow the whole false branch.
                    opt_true, _ = self._narrow_names(value)
                    proven_non_none.update(opt_true)
                return trues, none
            return none, none
        return none, none

    def _narrowed_dyn(self, proven: dict[str, dict[str, Any]], scope: list[ast.stmt] | ast.expr, body: Any) -> Any:
        """Run `body()` with the dynamic-value names narrowed to their arms.

        A rebinding inside the scope drops the proof from the rebinding on
        (see `_body`), so the scope argument is not read here: the proof
        survives the statements before the rebinding, which is what CPython's
        flow analysis does too.
        """
        saved = dict(self.dyn_narrow)
        self.dyn_narrow.update(proven)
        try:
            return body()
        finally:
            self.dyn_narrow = saved

    def _narrowed_union(self, proven: dict[str, dict[str, Any]], scope: list[ast.stmt] | ast.expr, body: Any) -> Any:
        """Run `body()` with the union names narrowed to their arms (issue #1677).

        Same scoping rule as `_narrowed_dyn`: a rebinding inside the scope
        drops the proof from the rebinding on.
        """
        saved = dict(self.union_narrow)
        self.union_narrow.update(proven)
        try:
            return body()
        finally:
            self.union_narrow = saved

    def _match(self, stmt: ast.Match, span: dict[str, Any]) -> list[dict[str, Any]]:
        """`match` is an if chain; a case's prelude (binds, guard eval) runs only when earlier cases miss."""
        subject_name = stmt.subject.id if isinstance(stmt.subject, ast.Name) else None
        subject_expr = self._expr(stmt.subject)
        temp = self._temp("subj")
        tset(self.locals, temp, tacc(subject_expr, "type"))
        self.prelude.append(_assign(temp, subject_expr, span))
        for case in stmt.cases:
            pat = case.pattern
            if not (isinstance(pat, ast.MatchAs) and pat.pattern is None and pat.name) or pat.name in self.locals:
                continue
            self.locals[pat.name] = tacc(subject_expr, "type")  # fresh capture: zero-init like a `for` target
            if _node_type_kind(subject_expr) != "none":
                self.prelude.append(_assign(pat.name, _zero(tacc(subject_expr, "type"), span), span))
        chain: list[dict[str, Any]] = []
        for case in reversed(stmt.cases):
            saved, self.prelude = self.prelude, []
            cond = self._match_case(case, temp, span)
            proof = self._match_class_proof(case.pattern, subject_name)
            if proof is None:
                then = self._body(list(case.body))
            else:
                saved_narrow = dict(self.union_narrow)
                saved_unwrap = dict(self.opt_unwrap)
                subject_type = self.locals.get(subject_name or "", {})
                if tget(subject_type, "optional"):
                    self.opt_unwrap[subject_name or ""] = subject_type
                self.union_narrow[subject_name or ""] = proof
                try:
                    then = self._body(list(case.body))
                finally:
                    self.union_narrow = saved_narrow
                    self.opt_unwrap = saved_unwrap
            self.prelude, pre = saved, self.prelude
            chain = [*pre, _if_stmt(cond, then, span, chain)]
        return chain

    def _match_class_proof(self, pat: ast.pattern, subject_name: str | None) -> dict[str, Any] | None:
        """The one exact type a bare class pattern proves about a simple-name union subject."""
        if subject_name is None or not isinstance(pat, ast.MatchClass) or pat.patterns or pat.kwd_attrs:
            return None
        try:
            want = self._isinstance_type(pat.cls)
        except Fence:
            return None
        typ = self.locals.get(subject_name)
        if typ is None:
            return None
        effective = tget(typ, "elem") or {} if tget(typ, "optional") else typ
        if tget(effective, "kind") == "union" and tget(effective, "union"):
            arms = tget(effective, "arms") or []
        else:
            info = self.classes.get(tget(effective, "name") or "") if tget(effective, "kind") == "class" else None
            if info is None or not tget(info, "union"):
                return None
            arms = tget(info, "arms") or []
        overlaps = []
        for arm in arms:
            if self._isinstance_holds(arm, want):
                overlaps.append(arm)
            elif self._isinstance_holds(want, arm):
                overlaps.append(want)
        return overlaps[0] if len(overlaps) == 1 else None

    def _match_case(self, case: ast.match_case, subject: str, span: dict[str, Any]) -> dict[str, Any]:
        """A case's condition: alternatives or'd, guard and'd; a capture binds the subject."""
        pat = case.pattern
        values: list[ast.expr] = []
        always = False
        for part in pat.patterns if isinstance(pat, ast.MatchOr) else [pat]:
            if isinstance(part, ast.MatchAs) and part.pattern is None:
                if part.name is not None and isinstance(pat, ast.MatchOr):
                    self.fail(part, "PS2002", "a capture pattern is not lowered")
                if part.name is not None:
                    self._expect(part, self.locals[subject], self.locals[part.name], part.name)
                    self.prelude.append(_assign(part.name, _name(subject, self.locals[subject], span), span))
                always = True
                continue
            left = ast.copy_location(ast.Name(id=subject, ctx=ast.Load()), part)
            if isinstance(part, ast.MatchClass) and not part.patterns and not part.kwd_attrs:
                # A bare class pattern is exactly isinstance(subject, T). The
                # subject stays pinned in the hidden temp, while the optional
                # flow proof for the body is computed separately in `_match`.
                test_call = ast.copy_location(
                    ast.Call(func=ast.Name(id="isinstance", ctx=ast.Load()), args=[left, part.cls], keywords=[]),
                    part,
                )
                if tget(self.locals.get(subject, {}), "optional"):
                    non_null = ast.copy_location(
                        ast.Compare(left=left, ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]),
                        part,
                    )
                    test_call = ast.copy_location(ast.BoolOp(op=ast.And(), values=[non_null, test_call]), part)
                values.append(test_call)
                continue
            if isinstance(part, ast.MatchValue) and isinstance(part.value, ast.Constant):
                right, op = part.value, ast.Eq()
            elif isinstance(part, ast.MatchSingleton) and part.value is None:
                right, op = ast.Constant(value=None), ast.Is()
            else:
                self._refuse_pattern(part)
            compare = ast.copy_location(ast.Compare(left=left, ops=[op], comparators=[right]), part)
            values.append(compare)
        test: ast.expr | None = None
        if values and not always:
            test = values[0] if len(values) == 1 else ast.BoolOp(op=ast.Or(), values=values)
        if case.guard is not None:
            test = case.guard if test is None else ast.BoolOp(op=ast.And(), values=[test, case.guard])
        if test is not None:
            ast.copy_location(test, pat)
        return _const_bool(True, span) if test is None else self._bool_cond(test)

    def _refuse_pattern(self, pat: ast.pattern) -> None:
        if isinstance(pat, ast.MatchAs):
            if pat.name is None:
                self.fail(pat, "PS2002", "a wildcard pattern is not lowered")
            self.fail(pat, "PS2002", "a capture pattern is not lowered")
        if isinstance(pat, ast.MatchOr):
            self.fail(pat, "PS2002", "an or pattern is not lowered")
        if isinstance(pat, ast.MatchSequence) or isinstance(pat, ast.MatchStar):
            self.fail(pat, "PS2002", "a sequence pattern is not lowered")
        if isinstance(pat, ast.MatchClass):
            self.fail(pat, "PS2002", "a class pattern is not lowered")
        if isinstance(pat, ast.MatchMapping):
            self.fail(pat, "PS2002", "a mapping pattern is not lowered")
        if isinstance(pat, ast.MatchSingleton):
            self.fail(pat, "PS2002", "a singleton pattern is not lowered")
        if isinstance(pat, ast.MatchValue):
            self.fail(pat, "PS2002", "a match value that is not a literal is not lowered")
        self.fail(pat, "PS2002", f"{type(pat).__name__} is not lowered")

    def _delete(self, stmt: ast.Delete, span: dict[str, Any]) -> list[dict[str, Any]]:
        """`del` of one unread local is dropped.

        The name stays in the local table so the earlier assignment still
        type-checks, and nothing reads it. A later load stays fenced: this
        compiler cannot raise UnboundLocalError, and an empty `for` target
        already reads as 0. Other targets stay fenced.
        """
        if len(stmt.targets) != 1:
            self.fail(stmt, "PS2002", "del of more than one name is not lowered")
        target = stmt.targets[0]
        if isinstance(target, ast.Attribute):
            self.fail(stmt, "PS2002", "del of an attribute is not lowered")
        if isinstance(target, ast.Subscript):
            if isinstance(target.slice, ast.Slice):
                self.fail(stmt, "PS2002", "del of a slice is not lowered")
            # del d[k] lowers to ps_map_del for a declared dict local; every
            # other subscript target keeps the subscript fence.
            if isinstance(target.value, ast.Name):
                local = self.locals.get(target.value.id, {})
                kind = _maybe_type_kind(local)
                if kind == "dict":
                    container = self._expr(target.value)
                    index = self._expr(target.slice)
                    self._expect(stmt, tacc(index, "type"), tacc(tacc(container, "type"), "key"), "dict key")
                    dtype = tacc(container, "type")
                    counted = (
                        _type_kind(tacc(dtype, "key")) in {"str", "bytes"}
                        or self._is_tuple_annotation(tacc(dtype, "key"))
                        or _type_kind(tacc(dtype, "value")) in {"str", "bytes", "list", "dict", "set"}
                    )
                    call = self._abi_call(
                        "builtins",
                        "dict.delitem",
                        [container, index],
                        {"kind": "none"},
                        "ps_map_del_owning" if counted else "ps_map_del",
                        span,
                    )
                    return [_expr_wrap(call, span)]
                if kind == "list" and not tget(local, "set"):
                    container = self._expr(target.value)
                    index = self._expr(target.slice)
                    if _node_type_kind(index) != "int":
                        self.fail(stmt, "PS1003", "a list index is int")
                    elem = tacc(tacc(container, "type"), "elem")
                    ekind = _type_kind(elem)
                    if ekind in {"str", "bytes"}:
                        symbol = "ps_seq_del_str"
                    elif ekind in {"list", "dict", "set"}:
                        symbol = "ps_seq_del_obj"
                    else:
                        symbol = "ps_seq_del"
                    call = self._abi_call(
                        "builtins",
                        "list.delitem",
                        [container, index],
                        {"kind": "none"},
                        symbol,
                        span,
                    )
                    return [_expr_wrap(call, span)]
                if kind == "class" and not tget(local, "island"):
                    # The container resolution (decision 2026-11-23, O3b):
                    # a class operand with a `__delitem__` definer takes
                    # the index as the one argument.
                    container = self._expr(target.value)
                    index = self._expr(target.slice)
                    call = self._delitem_dispatch(stmt, container, index, span)
                    if call is not None:
                        return [_expr_wrap(call, span)]
            self.fail(stmt, "PS2002", "del of a subscript is not lowered")
        if isinstance(target, (ast.Tuple, ast.List)):
            self.fail(stmt, "PS2002", "del of a tuple of names is not lowered")
        if not isinstance(target, ast.Name):
            self.fail(stmt, "PS2002", "del of this target is not lowered")
        name = target.id
        if name in self.fn_globals:
            self.fail(stmt, "PS2002", "del of a global is not lowered")
        if name not in self.locals:
            self.fail(stmt, "PS2002", "del of an unbound name is not lowered")
        if self._name_read_after(stmt, name):
            self.fail(stmt, "PS2002", "del of a name that is read later is not lowered")
        return [_pass_stmt(span)]

    def _name_read_after(self, delete: ast.Delete, name: str) -> bool:
        state = {"seen": False, "hit": False}

        def visit(node: ast.AST) -> None:
            if tacc(state, "hit"):
                return
            if node is delete:
                tset(state, "seen", True)
                return
            if (
                tacc(state, "seen")
                and isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Load)
                and node.id == name
            ):
                tset(state, "hit", True)
                return
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                return
            for child in ast.iter_child_nodes(node):
                visit(child)

        for stmt in self.fn_body:
            visit(stmt)
        return (not tacc(state, "seen")) or tacc(state, "hit")

    def _infer_accumulated_type(self, stmt: ast.Assign | ast.AnnAssign) -> dict[str, Any] | None:
        """The container type an empty display accumulates in this body.

        An empty `[]` or `{}` says nothing about its element type: the uses
        do. This scans the rest of the function body for `name.append(v)`
        and `name[k] = v` shapes on the display's own name, lowers each
        contributing value under the peek, and returns the list or dict
        type when every use agrees on it. The scan is structural and order
        free: a key or value naming a local bound earlier in the same body
        still resolves, because that binding lowers before the mutation in
        a real run. Mixed element types, a use the peek cannot lower, or a
        mutation that is not a plain append or item write is a refusal
        (None): the name keeps its annotation fence. A display that is not
        empty has its own element type and never reaches here.

        An `x: list`, `x: dict` or `x: set` annotated assignment (issue
        #483) scans the same way and pins the bare annotation's `any`
        slots: `set` reads `name.add(v)` writes, `list` reads `append` and
        int-subscript writes, and `dict` reads `setdefault` and item writes
        (the key type pins too, so an int-keyed write keeps a concrete
        dict). A mutation that does not match the annotated shape refuses.
        """
        bare: str | None = None
        annotated: dict[str, Any] | None = None
        if isinstance(stmt, ast.AnnAssign):
            if not isinstance(stmt.target, ast.Name):
                return None
            if stmt.value is not None and not _empty_container_expr(stmt.value):
                return None
            target = stmt.target.id
            if isinstance(stmt.annotation, ast.Name) and stmt.annotation.id in _BARE_CONTAINER_NAMES:
                bare = stmt.annotation.id
            elif isinstance(stmt.annotation, ast.Subscript):
                # Issue #2467: a partially bare container annotation
                # (`list[list]`, `dict[str, list]`) carries unresolved `any`
                # slots the same scan pins: the writes prove the concrete
                # nesting, and the pinned result must agree with the shape
                # the annotation spells or the inference refuses.
                try:
                    resolved = self._annotation(stmt.annotation)
                except Fence:
                    return None
                kind = _maybe_type_kind(resolved)
                if kind == "list":
                    bare = "set" if tget(resolved, "set") else "list"
                elif kind == "dict":
                    bare = "dict"
                else:
                    return None
                if not _any_contains(resolved):
                    return None
                annotated = resolved
            else:
                return None
        else:
            nullary = (
                isinstance(stmt.value, ast.Call)
                and isinstance(stmt.value.func, ast.Name)
                and not stmt.value.args
                and not stmt.value.keywords
                and stmt.value.func.id in _BARE_CONTAINER_NAMES
            )
            if nullary:
                # The constructor spelling `x = list()`/`dict()`/`set()` is
                # the same empty container the display spells: the writes
                # pin its type exactly as they do for the bare annotation,
                # so the constructor name plays the annotation's role.
                bare = stmt.value.func.id
            elif not isinstance(stmt.value, (ast.List, ast.Dict, ast.Set)):
                return None
            elif isinstance(stmt.value, ast.List) and stmt.value.elts:
                return None
            elif isinstance(stmt.value, ast.Set) and stmt.value.elts:
                return None
            elif isinstance(stmt.value, ast.Dict) and stmt.value.keys:
                return None
            target = stmt.targets[0].id
        if self.inf_peek:
            return None
        module_window: list[ast.stmt] | None = None
        if self.function is None or self.function in ("__module__", "__entry__"):
            # Module scope: an unannotated `CACHE = {}` types from the item
            # writes the module's own functions make. The window is the
            # module's statements minus every function body that binds the
            # name itself (a plain assignment, parameter, loop or with
            # target): inside those the name is function-local and its
            # writes never reach the module global. Subscript writes in
            # every other body refer to the module slot whether or not a
            # `global` declaration says so - mutation never rebinds.
            stmts = getattr(self, "_module_stmts", None)
            if stmts is None:
                return None

            def _binds_name(fn: ast.FunctionDef) -> bool:
                for node in ast.walk(fn):
                    if isinstance(node, ast.arg) and node.arg == target:
                        return True
                    if isinstance(node, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id == target for t in node.targets
                    ):
                        return True
                    if (
                        isinstance(node, ast.AnnAssign)
                        and isinstance(node.target, ast.Name)
                        and node.target.id == target
                    ):
                        return True
                    if (
                        isinstance(node, (ast.For, ast.AsyncFor))
                        and isinstance(node.target, ast.Name)
                        and node.target.id == target
                    ):
                        return True
                    if (
                        isinstance(node, ast.NamedExpr)
                        and isinstance(node.target, ast.Name)
                        and node.target.id == target
                    ):
                        return True
                return False

            module_window = [
                item
                for item in stmts
                if not (isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and _binds_name(item))
            ]

        def _locals_upto(node: ast.AST) -> None:
            """Bind the names assigned before `node` in source order.

            The peek lowers a use of a local the body bound earlier (a key
            variable); without the binding the peek sees a name error and
            refuses. The types come from the same peek, so a value that
            does not lower leaves the name out and the mutation is refused
            later on its own read.
            """

            for item in self.fn_body:
                if item is node:
                    break
                for inner in ast.walk(item):
                    if isinstance(inner, ast.Assign) and isinstance(inner.targets[0], ast.Name):
                        name = inner.targets[0].id
                        if name == target or name in self.locals:
                            continue
                        if inner.value is stmt.value:
                            continue
                        typ = self._infer_type_of(inner.value)
                        if typ is not None and _type_kind(typ) != "none":
                            tset(self.locals, name, typ)
                    if isinstance(inner, ast.AnnAssign) and isinstance(inner.target, ast.Name):
                        # An annotated binding carries its type in the
                        # annotation: the appended inner list of a nested
                        # accumulator is usually spelled `b: list[int] = ...`
                        # (issue #2467), and the scan resolves the write
                        # through this binding exactly like the plain
                        # assignment above.
                        name = inner.target.id
                        if name == target or name in self.locals:
                            continue
                        try:
                            typ = self._annotation(inner.annotation)
                        except Fence:
                            continue
                        if _type_kind(typ) != "none":
                            tset(self.locals, name, typ)

        def _bind_for_targets() -> None:
            """Bind loop targets to their iterable's element type.

            A key or value inside a `for` loop reads the loop variable; a
            named iterable is already a local (the loop lowered before in a
            real run), so the element type is its `elem`. A `range(...)`
            iterable peeks directly: its element type is the int the loop
            binds. Any other iterable the subset cannot read leaves the
            target out. The whole body is scanned: the mutation node sits
            inside the loop, not under it.
            """

            for outer in self.fn_body:
                for loop in ast.walk(outer):
                    if not isinstance(loop, ast.For) or not isinstance(loop.target, ast.Name):
                        continue
                    name = loop.target.id
                    if name in self.locals:
                        continue
                    if isinstance(loop.iter, ast.Name):
                        iter_typ = self.locals.get(loop.iter.id)
                    else:
                        # A display or call iterable peeks directly: its
                        # element type is the fact, or the peek refuses and
                        # the target stays out.
                        iter_typ = self._infer_type_of(loop.iter)
                    if iter_typ is None:
                        continue
                    kind = _maybe_type_kind(iter_typ)
                    if kind == "list":
                        tset(self.locals, name, tacc(iter_typ, "elem"))
                    elif kind == "dict":
                        tset(self.locals, name, tacc(iter_typ, "key"))
                    elif kind == "str":
                        tset(self.locals, name, {"kind": "str"})
                    elif kind == "bytes":
                        tset(self.locals, name, {"kind": "int"})

        def _written_value(node: ast.expr) -> dict[str, Any] | None:
            """The written value's type, read through the accumulator.

            `dic[k] = dic.get(k, 0) + 1` is the count pattern: the read of
            the accumulator itself is what the peek cannot resolve (the
            type is being derived), so the read is replaced by the
            default's type and the arithmetic runs on that. An int default
            means int counts. Any other shape peeks with the partial
            accumulator type bound, and refuses when the read still does
            not resolve.
            """

            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
                left = _written_value(node.left)
                right = self._infer_type_of(node.right)
                if left is None or right is None or _type_kind(right) != "int":
                    return None
                if _type_kind(left) == "int":
                    return left
                return None
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                recv = node.func.value
                if node.func.attr == "get" and isinstance(recv, ast.Name) and recv.id == target and len(node.args) == 2:
                    default = self._infer_type_of(node.args[1])
                    if default is None or _type_kind(default) == "none":
                        return None
                    return default
            saved = dict(self.locals)
            tset(
                self.locals,
                target,
                {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "int"}}
                if value is None
                else {"kind": "dict", "key": {"kind": "str"}, "value": value},
            )
            try:
                return self._infer_type_of(node)
            finally:
                self.locals = saved

        saved_locals = dict(self.locals)
        elem: dict[str, Any] | None = None
        key_t: dict[str, Any] | None = None
        value: dict[str, Any] | None = None
        saved_fn_body = self.fn_body
        if module_window is not None:
            self.fn_body = list(module_window)
        try:
            _bind_for_targets()
            for item in self.fn_body:
                for node in ast.walk(item):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                        continue
                    if node.func.attr != "append" or not isinstance(node.func.value, ast.Name):
                        continue
                    if node.func.value.id != target or len(node.args) != 1 or bare == "set":
                        continue
                    _locals_upto(node)
                    _bind_for_targets()
                    typ = self._infer_type_of(node.args[0])
                    if typ is None or _type_kind(typ) in {"none", "bool", "func"}:
                        return None
                    if elem is None:
                        elem = typ
                    elif not types_equal(elem, typ):
                        return None
                for node in ast.walk(item):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                        continue
                    if node.func.attr != "add" or not isinstance(node.func.value, ast.Name):
                        continue
                    if node.func.value.id != target or len(node.args) != 1 or bare != "set":
                        continue
                    _locals_upto(node)
                    _bind_for_targets()
                    typ = self._infer_type_of(node.args[0])
                    if typ is None or _type_kind(typ) not in {"int", "str"}:
                        return None
                    if elem is None:
                        elem = typ
                    elif not types_equal(elem, typ):
                        return None
                for node in ast.walk(item):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                        continue
                    if node.func.attr != "setdefault" or not isinstance(node.func.value, ast.Name):
                        continue
                    if node.func.value.id != target or len(node.args) != 2 or bare in {"list", "set"}:
                        continue
                    _locals_upto(node)
                    _bind_for_targets()
                    key = self._infer_type_of(node.args[0])
                    val = self._infer_type_of(node.args[1])
                    if key is None or val is None or _type_kind(key) not in {"int", "str"}:
                        return None
                    if key_t is None:
                        key_t = key
                    elif not types_equal(key_t, key):
                        return None
                    if value is None:
                        value = val
                    elif not types_equal(value, val):
                        return None
                for node in ast.walk(item):
                    if (
                        isinstance(node, ast.Assign)
                        and isinstance(node.targets[0], ast.Subscript)
                        and isinstance(node.targets[0].value, ast.Name)
                        and node.targets[0].value.id == target
                    ):
                        _locals_upto(node)
                        _bind_for_targets()
                        key = self._infer_type_of(node.targets[0].slice)
                        if bare == "list":
                            # `x[i] = v` on a `list` annotee pins the element
                            # like an append does; a non-int subscript write
                            # refuses, and the real write keeps its own fence.
                            val = self._infer_type_of(node.value)
                            if key is None or val is None or _type_kind(key) != "int":
                                return None
                            if elem is None:
                                elem = val
                            elif not types_equal(elem, val):
                                return None
                            continue
                        if bare == "set":
                            continue
                        val = _written_value(node.value)
                        if key is None or val is None or _type_kind(key) not in {"int", "str"}:
                            return None
                        if key_t is None:
                            key_t = key
                        elif not types_equal(key_t, key):
                            return None
                        if value is None:
                            value = val
                        elif not types_equal(value, val):
                            return None
        finally:
            self.locals = saved_locals
            self.fn_body = saved_fn_body

        def _empty_kind(node: ast.expr) -> str | None:
            if isinstance(node, ast.List) and not node.elts:
                return "list"
            if isinstance(node, ast.Dict) and not node.keys:
                return "dict"
            if isinstance(node, ast.Set) and not node.elts:
                return "set"
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and not node.args
                and not node.keywords
                and node.func.id in _BARE_CONTAINER_NAMES
            ):
                return node.func.id
            return None

        def _same_container(typ: dict[str, Any], want: str) -> bool:
            kind = _maybe_type_kind(typ)
            if want == "dict":
                return kind == "dict"
            if want == "set":
                return kind == "list" and bool(tget(typ, "set"))
            return kind == "list" and not tget(typ, "set")

        def _rebinding_proof() -> dict[str, Any] | None:
            """The one concrete container type every same-scope rebinding agrees on.

            `d = {}; d = {"a": 1}` types the initial empty display as the
            later dict without guessing: the empty value is a valid value of
            the proven container. Empty rebinds are neutral, nested scopes do
            not vote, and any unproven, dynamic or disagreeing concrete
            rebinding refuses the proof.
            """

            want = bare
            if want is None and stmt.value is not None:
                want = _empty_kind(stmt.value)
            if want is None:
                return None
            proven: dict[str, Any] | None = None
            contradicted = False

            def visit(node: ast.AST) -> None:
                nonlocal contradicted, proven
                if (
                    contradicted
                    or node is stmt
                    or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda))
                ):
                    return
                value_node: ast.expr | None = None
                if (
                    isinstance(node, ast.Assign)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == target
                ):
                    value_node = node.value
                elif (
                    isinstance(node, ast.AnnAssign)
                    and isinstance(node.target, ast.Name)
                    and node.target.id == target
                    and node.value is not None
                ):
                    value_node = node.value
                if value_node is not None:
                    empty = _empty_kind(value_node)
                    if empty is not None:
                        if empty != want:
                            contradicted = True
                            return
                    else:
                        typ = self._infer_type_known(value_node) or self._infer_type_of(value_node)
                        if typ is None or _any_contains(typ) or _has_typevar(typ) or not _same_container(typ, want):
                            contradicted = True
                            return
                        if proven is None:
                            proven = typ
                        elif not types_equal(proven, typ):
                            contradicted = True
                            return
                for child in ast.iter_child_nodes(node):
                    visit(child)

            for item in self.fn_body:
                visit(item)
            return None if contradicted else proven

        rebound = _rebinding_proof()
        scanned: dict[str, Any] | None = None
        if bare == "dict":
            if value is not None and key_t is not None:
                scanned = {"kind": "dict", "key": key_t, "value": value}
        elif bare == "set":
            scanned = {"kind": "list", "elem": elem, "set": True} if elem is not None else None
        elif elem is not None:
            scanned = {"kind": "list", "elem": elem}
        elif bare is None and value is not None and key_t is not None:
            # The unannotated empty display takes the key type its writes
            # prove: hardcoding str keys here sent every int-keyed
            # accumulator (`d = {}; d[1] = 2`) out of the mir lane on the
            # write's own key mismatch.
            scanned = {"kind": "dict", "key": key_t, "value": value}
        if scanned is not None and rebound is not None and not types_equal(scanned, rebound):
            return None
        if scanned is None:
            scanned = rebound
        if scanned is None:
            return None
        if annotated is not None:
            return self._pin_annotation_slots(annotated, scanned)
        return scanned

    def _pin_annotation_slots(self, ann: dict[str, Any], scan: dict[str, Any]) -> dict[str, Any] | None:
        """The annotation's unresolved slots filled from the write-proven type.

        Positional (issue #2467): an `any` slot in the annotation takes the
        scanned subtree wholesale; a concrete position must agree with the
        scan, recursing through container slots. A contradiction - the
        writes prove a shape the annotation does not spell - refuses: the
        name keeps its annotation fence rather than silently retyping.
        """
        akind = _maybe_type_kind(ann)
        if akind == "any":
            return scan
        if akind != _maybe_type_kind(scan):
            return None
        if akind in {"list", "dict"}:
            merged: dict[str, Any] = {"kind": akind}
            if tget(scan, "set"):
                merged["set"] = True
            for field in ("elem", "key", "value"):
                inner_a = tget(ann, field)
                inner_s = tget(scan, field)
                if inner_a is not None and inner_s is not None:
                    pinned = self._pin_annotation_slots(inner_a, inner_s)
                    if pinned is None:
                        return None
                    merged[field] = pinned
            return merged
        return scan if types_equal(ann, scan) else None

    def _aug_assign(self, stmt: ast.AugAssign, span: dict[str, Any]) -> list[dict[str, Any]]:
        if isinstance(stmt.target, (ast.Attribute, ast.Subscript)):
            # `t[i] op= v` / `o.f op= v` desugar to the plain store of the
            # binary result: the Assign paths already lower subscript and
            # attribute targets. Only the outermost target node carries the
            # Store context, so a Load-context copy of it reads the current
            # value back.
            target = stmt.target
            left = copy.deepcopy(target)
            left.ctx = ast.Load()
            assign = ast.Assign(
                targets=[target],
                value=ast.BinOp(left=left, op=stmt.op, right=stmt.value),
            )
            ast.copy_location(assign, stmt)
            ast.copy_location(assign.value, stmt)
            ast.copy_location(left, stmt)
            return self._stmt_core(assign)
        if not isinstance(stmt.target, ast.Name):
            self.fail(stmt, "PS2002", "augmented assignment is only lowered for a name")
        target = stmt.target.id
        if (
            target in self.fn_globals
            or target in self.fn_nonlocals
            or (self.function == self.entry_fn_name and target in self.global_slots)
        ):
            assign = ast.Assign(
                targets=[stmt.target],
                value=ast.BinOp(left=ast.Name(id=target, ctx=ast.Load()), op=stmt.op, right=stmt.value),
            )
            ast.copy_location(assign, stmt)
            ast.copy_location(assign.value, stmt)
            ast.copy_location(assign.value.left, stmt)
            return self._stmt_core(assign)
        if target not in self.locals:
            self.fail(stmt, "PS1001", f"{target} needs an annotation before use")
        if tacc(self.locals.get(target), "kind") == "bytearray" and isinstance(stmt.op, ast.Add):
            # `ba += x` extends in place (issue #2477): CPython's bytearray
            # iadd mutates the receiver, so every alias observes the new
            # bytes - the rebind desugar would hide the mutation.
            value = self._expr(stmt.value)
            vkind = tacc(tacc(value, "type"), "kind")
            if vkind not in {"bytes", "bytearray"}:
                self.fail(stmt, "PS1003", "bytearray += takes a bytes or bytearray")
            recv = _name(target, self.locals[target], span)
            sym = "ps_seq_extend" if vkind == "bytearray" else "ps_ba_extend_buf"
            call = self._abi_call("builtins", "bytearray.iadd", [recv, value], {"kind": "none"}, sym, span)
            return [_expr_wrap(call, span)]
        iassigned = self._user_dunder_aug(stmt, target, span)
        if iassigned is not None:
            return iassigned
        left = ast.Name(id=target, ctx=ast.Load())
        ast.copy_location(left, stmt)
        node = ast.BinOp(left=left, op=stmt.op, right=stmt.value)
        ast.copy_location(node, stmt)
        value = self._expr(node)
        self._expect(stmt, tacc(value, "type"), self.locals[target], target)
        return [_assign(target, value, span)]

    def _user_dunder_aug(self, stmt: ast.AugAssign, target: str, span: dict[str, Any]) -> list[dict[str, Any]] | None:
        """`a += b` on a user class with `__iadd__` dispatches to it: CPython
        tries the in-place dunder before falling back to the plain operator,
        and the difference is observable - the in-place arm mutates the
        receiver, so aliases see the change, where the fallback rebinds. The
        lowered shape is `a = a.__iadd__(b)`, the rebind of the dunder's
        return exactly like CPython's own slot contract. A class without the
        in-place dunder falls through to the plain-operator desugar, which
        reaches `__add__` and friends through the binary dispatch."""
        idunder = {
            ast.Add: "__iadd__",
            ast.Sub: "__isub__",
            ast.Mult: "__imul__",
            ast.Div: "__itruediv__",
            ast.FloorDiv: "__ifloordiv__",
            ast.Mod: "__imod__",
            ast.Pow: "__ipow__",
            ast.BitOr: "__ior__",
            ast.BitAnd: "__iand__",
            ast.BitXor: "__ixor__",
            ast.LShift: "__ilshift__",
            ast.RShift: "__irshift__",
        }.get(type(stmt.op))
        if idunder is None:
            return None
        typ = self.locals[target]
        info = self.classes.get(tget(typ, "name") or "")
        if info is None or tget(info, "synthetic"):
            return None
        sig = tget(info, "methods", {}).get(idunder)
        kind = tget(info, "method_kind", {}).get(idunder, "method")
        if sig is None or kind != "method":
            return None
        params = [param for param in sig[0] if tacc(param, "name") != "self"]
        if len(params) != 1:
            return None
        right = self._expr(stmt.value)
        if not types_equal(tacc(params[0], "type"), tacc(right, "type")):
            return None
        owner = self._emit_owner(tacc(typ, "name"), idunder)
        receiver = _name(target, typ, span)
        value = _ir.call(
            dict_to_node({"kind": "function", "name": f"cls.{owner}.{idunder}"}),
            [dict_to_node(receiver), dict_to_node(right)],
            dict_to_type(sig[1]),
            _mk_span_of(span),
            "",
            "",
            -1,
        )
        self._expect(stmt, tacc(value, "type"), self.locals[target], target)
        return [_assign(target, value, span)]

    def _spread_assign(self, stmt: ast.Assign, span: dict[str, Any]) -> list[dict[str, Any]]:
        """Chained (`a = b = c`) and destructuring (`a, b = pair`, `first, *rest = xs`) targets.

        The RHS lowers once; a non-name value pins to a temp when several
        targets share it or a destructuring needs repeated reads.
        """
        if (
            len(stmt.targets) > 1
            and isinstance(stmt.value, ast.Name)
            and (const := self._module_const_container(stmt.value)) is not None
        ):
            name, typ = const
            self.fail(
                stmt,
                "PS2002",
                f"a chained assignment from the module-scope constant {name} binds a copy: "
                f"a copy-on-alias is not representable — {_one_identity_note(name, typ)}",
            )
        value = self._expr(stmt.value)
        stmts: list[dict[str, Any]] = []
        for target in stmt.targets:
            if isinstance(target, (ast.Tuple, ast.List)):
                value = self._pin(value, stmts, span)
                stmts.extend(self._unpack(stmt, target.elts, value, span))
            elif isinstance(target, ast.Name):
                if len(stmt.targets) > 1:
                    value = self._pin(value, stmts, span)
                stmts.append(self._store_target(stmt, target.id, value, span))
                self._note_frozen(target.id, stmt.value)
            else:
                self.fail(stmt, "PS2002", "only a single name can be assigned")
        return stmts

    def _pin(self, value: dict[str, Any], stmts: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any]:
        if _node_kind(value) == "name":
            return value
        holder = self._temp("hold")
        tset(self.locals, holder, tacc(value, "type"))
        stmts.append(_assign(holder, value, span))
        return _name(holder, tacc(value, "type"), span)

    def _pin_strict(self, value: dict[str, Any], stmts: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any]:
        """Pin even a plain name, preserving the pre-side-effect binding.

        `_pin` deliberately leaves names alone for the ordinary read-once
        shape. Operator and receiver evaluation need the stronger form when
        a later operand may rebind the same name: CPython has already loaded
        the object reference by then, so the lowered graph must copy it into
        a temporary before the later operand's prelude runs.
        """
        if _node_kind(value) != "name":
            return self._pin(value, stmts, span)
        holder = self._temp("hold")
        tset(self.locals, holder, tacc(value, "type"))
        stmts.append(_assign(holder, value, span))
        return _name(holder, tacc(value, "type"), span)

    def _store_target(self, node: ast.AST, name: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """One name target: a global slot stores through `ps_global_set`; a local binds."""
        if name in self.fn_globals:
            slot = self.global_slots.get(name)
            if slot is None or not tget(slot, "active"):
                self.fail(node, "PS2002", f"global {name} is not a module slot")
            self._expect(node, tacc(value, "type"), tacc(slot, "type"), name)
            return self._global_set(name, value, span)
        self._bind_target(name, tacc(value, "type"), node)
        return _assign(name, value, span)

    def _bind_target(self, name: str, typ: dict[str, Any], node: ast.AST) -> None:
        """An unpack or chained target binds a fresh name implicitly, like a for target."""
        if name in self.bindings or name in self.classes:
            self.fail(node, "PS2002", f"{name} is already bound and cannot be an unpack target")
        if name not in self.locals:
            tset(self.locals, name, typ)
            return
        if not types_equal(self.locals[name], typ):
            self.fail(node, "PS1003", f"{name} is {_show(self.locals[name])}, and the unpack target is {_show(typ)}")

    def _unpack(
        self, node: ast.AST, elts: list[ast.expr], value: dict[str, Any], span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """A tuple or list destructuring target.

        Element targets are names or a nested tuple/list; a single `*name`
        collects the middle. The value is a tuple (static field reads) or a
        list (runtime length checks).
        """
        star = -1
        for index, elt in enumerate(elts):
            inner = elt.value if isinstance(elt, ast.Starred) else elt
            if not isinstance(inner, (ast.Name, ast.Tuple, ast.List, ast.Subscript, ast.Attribute)):
                self.fail(elt, "PS2002", "unpack targets are names")
            if isinstance(elt, ast.Starred):
                if star >= 0:
                    self.fail(elt, "PS2002", "unpack keeps a single star")
                star = index
        typ = tacc(value, "type")
        if _type_kind(typ) == "class" and tget(self.classes.get(tacc(typ, "name"), {}), "tuple"):
            return self._unpack_fixed(node, elts, star, value, span)
        if _type_kind(typ) == "class" and not tget(typ, "island"):
            # A user iterable class unpacks through the shared resolver: the
            # elements materialize into a list (the eager model) and the
            # sized unpack applies (issue #446).
            pair = self._class_iterable_value(node, value, span)
            if pair is not None:
                return self._unpack_sized(elts, star, pair[0], span)
        if _type_kind(typ) == "list" and not tget(typ, "set"):
            return self._unpack_sized(elts, star, value, span)
        import os as _os

        if tget(_os.environ, "PYSC_DBG_TOL"):
            print(
                "UNPACK",
                tget(typ, "name"),
                "in classes:",
                tget(typ, "name") in self.classes,
                "tuple:",
                tget(self.classes.get(tget(typ, "name", ""), {}), "tuple"),
                file=_os.sys.stderr,
            )
        self.fail(node, "PS2002", "unpacking needs a tuple or list value")
        raise AssertionError("unreachable")

    def _unpack_fixed(
        self, node: ast.AST, elts: list[ast.expr], star: int, value: dict[str, Any], span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """A tuple RHS reads fields; a wrong name count is a static fence (the checker rejects it first anyway)."""
        fields = tacc(self.classes[tacc(tacc(value, "type"), "name")], "fields")
        if star < 0:
            if len(fields) != len(elts):
                self.fail(node, "PS2002", f"unpacking a {len(fields)}-tuple needs {len(fields)} names")
        elif len(fields) < len(elts) - 1:
            self.fail(node, "PS2002", f"starred unpack of a {len(fields)}-tuple needs {len(fields)} fields")
        tail = len(elts) - star - 1 if star >= 0 else 0
        span_fields = fields[star : len(fields) - tail] if star >= 0 else []
        elem: dict[str, Any] | None = None
        if star >= 0:
            if not span_fields:
                self.fail(elts[star], "PS2002", "starred unpack needs an element type")
            elem = tacc(span_fields[0], "type")
            if any(not types_equal(tacc(field, "type"), elem) for field in span_fields):
                self.fail(elts[star], "PS2002", "starred unpack needs uniform element types")
        stmts: list[dict[str, Any]] = []
        for index, elt in enumerate(elts):
            if index == star:
                member: dict[str, Any] = {
                    "kind": "list",
                    "elems": [_attr(value, tacc(field, "name"), tacc(field, "type"), span) for field in span_fields],
                    "type": {"kind": "list", "elem": elem},
                    "span": span,
                }
            else:
                f_index = index if star < 0 or index < star else len(fields) - (len(elts) - index)
                member = _attr(value, tacc(fields[f_index], "name"), tacc(fields[f_index], "type"), span)
            stmts.extend(self._unpack_name(elt, member, span))
        return stmts

    def _unpack_sized(
        self, elts: list[ast.expr], star: int, value: dict[str, Any], span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """A list RHS length-checks at run time; a wrong count raises the CPython ValueError."""
        stmts: list[dict[str, Any]] = []
        if _node_kind(value) != "name":
            seq = self._temp("seq")
            tset(self.locals, seq, tacc(value, "type"))
            stmts.append(_assign(seq, value, span))
            value = _name(seq, tacc(value, "type"), span)
        length = _len_call(value, span)
        got = _ir.call(
            _ir.builtin("str"), [dict_to_node(length)], dict_to_type({"kind": "str"}), _mk_span_of(span), "", "", -1
        )
        need = len(elts) - 1 if star >= 0 else len(elts)
        checks: list[tuple[dict[str, Any], dict[str, Any]]] = []
        if star < 0:
            checks.append(
                (
                    _compare("<", length, _const_int(need, span), span),
                    _concat_str(
                        [
                            _const_str(f"not enough values to unpack (expected {need}, got ", span),
                            got,
                            _const_str(")", span),
                        ],
                        span,
                    ),
                )
            )
            checks.append(
                (
                    _compare(">", length, _const_int(need, span), span),
                    _const_str(f"too many values to unpack (expected {need})", span),
                )
            )
        else:
            checks.append(
                (
                    _compare("<", length, _const_int(need, span), span),
                    _concat_str(
                        [
                            _const_str(f"not enough values to unpack (expected at least {need}, got ", span),
                            got,
                            _const_str(")", span),
                        ],
                        span,
                    ),
                )
            )
        for cond, message in checks:
            stmts.append(_if_stmt(cond, [_raise_value(message, span)], span))
        elem = tacc(tacc(value, "type"), "elem")
        for index, elt in enumerate(elts):
            if index == star:
                tail = len(elts) - star - 1
                member = self._abi_call(
                    "builtins",
                    "slice",
                    [
                        value,
                        _const_int(star, span),
                        _const_int(-tail, span),
                        _const_int(1, span),
                        _const_int(1 if tail else 0, span),
                        _const_int(1, span),
                    ],
                    {"kind": "list", "elem": elem},
                    "ps_seq_slice",
                    span,
                )
            else:
                offset = index if star < 0 or index < star else index - len(elts)
                member = _item(value, _const_int(offset, span), elem, span)
            stmts.extend(self._unpack_name(elt, member, span))
        return stmts

    def _unpack_name(self, elt: ast.expr, member: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """One unpack element: a Name binds; a nested tuple/list recurses; a
        subscript or attribute target stores the member through the same
        nodes a plain `t[i] = v` / `o.f = v` assignment emits."""
        if isinstance(elt, ast.Starred):
            elt = elt.value
        if isinstance(elt, ast.Name):
            return [self._store_target(elt, elt.id, member, span)]
        if isinstance(elt, ast.Subscript):
            return [self._unpack_setitem(elt, member, span)]
        if isinstance(elt, ast.Attribute):
            return [self._unpack_setattr(elt, member, span)]
        assert isinstance(elt, (ast.Tuple, ast.List))
        return self._unpack(elt, elt.elts, member, span)

    def _unpack_setitem(self, target: ast.Subscript, member: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """`t[i]` as an unpack target: the `_setitem` store with the member
        value already lowered (the RHS evaluated once, before any store)."""
        if isinstance(target.slice, ast.Slice):
            self.fail(target, "PS2002", "slices are not lowered")
        container = self._expr(target.value)
        index = self._expr(target.slice)
        kind = _node_type_kind(container)
        if kind == "list" and tget(tacc(container, "type"), "set"):
            self.fail(target, "PS2002", "a set has no item assignment")
        if kind == "list":
            if _node_type_kind(index) != "int":
                self.fail(target, "PS1003", "a list index is int")
            self._expect(target, tacc(member, "type"), tacc(tacc(container, "type"), "elem"), "list item")
        elif kind == "dict":
            self._expect(target, tacc(index, "type"), tacc(tacc(container, "type"), "key"), "dict key")
            self._expect(target, tacc(member, "type"), tacc(tacc(container, "type"), "value"), "dict value")
        else:
            self.fail(target, "PS2002", "item assignment targets a list or dict")
        return _ir.setitem_stmt(dict_to_node(container), dict_to_node(index), dict_to_node(member), _mk_span_of(span))

    def _unpack_setattr(self, target: ast.Attribute, member: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """`o.f` as an unpack target: the `_setattr` store with the member
        value already lowered."""
        obj = self._expr(target.value)
        if _node_type_kind(obj) != "class":
            self.fail(target, "PS2001", f"attribute assignment is not lowered ({_dotted(target)})")
        class_name = tacc(tacc(obj, "type"), "name")
        # boxed:begin
        if tget(tacc(obj, "type"), "island"):
            self.fail(
                target,
                "PS2001",
                f"{class_name} is an island handle: mutate it on the island, or read the result back",
            )
        # boxed:end
        info = self.classes[class_name]
        if tget(info, "namedtuple"):
            self.fail(target, "PS2002", f"{class_name}.{target.attr} is read-only on a namedtuple")
        field = next((item for item in tacc(info, "fields") if tacc(item, "name") == target.attr), None)
        if field is None:
            self.fail(target, "PS2001", f"{class_name}.{target.attr} is not a field")
        self._expect(target, tacc(member, "type"), tacc(field, "type"), target.attr)
        return _ir.setattr_stmt(dict_to_node(obj), target.attr, dict_to_node(member), _mk_span_of(span))


def _is_main_guard(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.If) or not isinstance(stmt.test, ast.Compare):
        return False
    test = stmt.test
    return (
        isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "__main__"
    )


def _not_bool(name: str, span: dict[str, Any]) -> dict[str, Any]:
    return _unary_not(_name(name, {"kind": "bool"}, span), span)


def _always_returns(body: list[dict[str, Any]]) -> bool:
    for stmt in body:
        if _node_kind(stmt) == "return" or _node_kind(stmt) == "raise":
            return True
        if _node_kind(stmt) == "if":
            cond = tget(stmt, "cond") or {}
            if _node_kind(cond) == "const" and tget(cond, "value") is True:
                # A constant-true test never falls to the else arm: the if
                # always returns exactly when the then arm does. The match
                # lowering ends its chain in a wildcard case's if-true, so
                # this is what makes an exhaustive match read as
                # exhaustive to the return-flow scan.
                if _always_returns(tacc(stmt, "then")):
                    return True
                continue
            if _node_kind(cond) == "const" and tget(cond, "value") is False:
                if _always_returns(tacc(stmt, "else")):
                    return True
                continue
            if _always_returns(tacc(stmt, "then")) and _always_returns(tacc(stmt, "else")):
                return True
        if _node_kind(stmt) == "try":
            body: list[dict[str, Any]] = tacc(stmt, "body")
            handlers: list[dict[str, Any]] = tacc(stmt, "handlers")
            if _always_returns(body) and all(_always_returns(tacc(handler, "body")) for handler in handlers):
                return True
    return False
