# SPDX-License-Identifier: Apache-2.0
"""Direct-lane borrow-position proof for user functions and methods.

This scan is intentionally independent of the MIR adapter: the direct LLVM
emitter needs the same callee borrow facts without importing the MIR kernel,
which keeps the browser compiler payload free of the experimental lane.
"""

from __future__ import annotations

from typing import Any

from pyscriptc.emit._ir import _items, _opt_str
from pyscriptc.tacc import tacc, tget

_DL_PURE_BUILTINS = frozenset(
    {
        "print",
        "len",
        "str",
        "repr",
        "int",
        "float",
        "bool",
        "type",
        "isinstance",
        "hash",
        "ord",
        "chr",
        "abs",
        "min",
        "max",
        "sum",
        "round",
        "sorted",
        "reversed",
        "enumerate",
        "range",
        "any",
        "all",
        "zip",
        "hex",
        "oct",
        "bin",
        "divmod",
        "pow",
    }
)


def _dl_each_stmt(stmts: Any, visit: Any) -> None:
    for stmt in stmts or []:
        visit(stmt)
        for key in ("then", "else", "body", "orelse", "finalbody"):
            sub = tget(stmt, key)
            if sub:
                _dl_each_stmt(sub, visit)
        handlers = tget(stmt, "handlers")
        if handlers:
            for handler in handlers:
                _dl_each_stmt(tget(handler, "body"), visit)


def _dl_any_carrier(expr: Any, carriers: set) -> bool:
    """Whether a carrier name reference appears anywhere in the tree -
    the unknown-shape fallback, context blind."""
    if expr is None or isinstance(expr, (str, int, bool)):
        return False
    if isinstance(expr, list):
        for item in expr:
            if _dl_any_carrier(item, carriers):
                return True
        return False
    if not hasattr(expr, "keys"):
        return False
    if tget(expr, "kind") == "name" and tget(expr, "id") in carriers:
        return True
    for key in expr.keys():
        if key in ("kind", "span", "type", "id"):
            continue
        if _dl_any_carrier(tget(expr, key), carriers):
            return True
    return False


def _dl_expr_escape(expr: Any, carriers: set, proven: dict[str, set], dangerous: bool) -> bool:
    """Whether a carrier reference in `expr` sits in an ownership-moving
    position for a direct-lane callee. `dangerous` is the inherited
    context: the value position of a store, a return, a display element or
    an unproven call argument. Direct lane stores never retain, so every
    position that moves the object into memory which outlives the call is
    disqualifying - only pure reads are benign."""
    if expr is None or isinstance(expr, (str, int, bool)):
        return False
    if not hasattr(expr, "keys"):
        return False
    kind = tget(expr, "kind")
    if kind == "name":
        return dangerous and tget(expr, "id") in carriers
    if kind == "const":
        return False
    if kind == "call":
        callee = tget(expr, "callee")
        args = tget(expr, "args") or []
        # The callee tree carries the receiver of a builtin-type method:
        # a pure read of the object, never a move.
        if _dl_expr_escape(callee, carriers, proven, False):
            return True
        ckind = tget(callee, "kind")
        cname = tget(callee, "name") or ""
        for pos, arg in enumerate(args):
            if ckind == "builtin" and cname in _DL_PURE_BUILTINS:
                pos_dangerous = False
            elif ckind == "module" and (cname.startswith("union.") or cname == "class.is") and pos == 0:
                # The closed-union runtime predicates and projections borrow
                # the cell for the duration of the call. Their projected
                # payload carries ownership of its own; no reference to the
                # union cell itself moves into the runtime.
                pos_dangerous = False
            elif ckind == "function" and pos in proven.get(cname, set()):
                pos_dangerous = False
            else:
                pos_dangerous = True
            if _dl_expr_escape(arg, carriers, proven, pos_dangerous):
                return True
        return False
    if kind in ("list", "tuple", "dict", "set"):
        # Display elements move the object into a fresh container the
        # direct lane never counts: always a dangerous position.
        for key in expr.keys():
            if key in ("kind", "span", "type"):
                continue
            child = tget(expr, key)
            if isinstance(child, list):
                for item in child:
                    if _dl_expr_escape(item, carriers, proven, True):
                        return True
                    if isinstance(item, list):
                        for pair in item:
                            if _dl_expr_escape(pair, carriers, proven, True):
                                return True
            elif _dl_expr_escape(child, carriers, proven, True):
                return True
        return False
    if kind in ("binary", "compare", "boolop", "unary", "cast", "contains", "attr", "subscript", "ternary"):
        # Pure reads: the object is inspected, never moved. Nested
        # dangerous positions (a call argument inside an operand) still
        # surface through their own context.
        for key in expr.keys():
            if key in ("kind", "span", "type"):
                continue
            child = tget(expr, key)
            if isinstance(child, list):
                for item in child:
                    if _dl_expr_escape(item, carriers, proven, False):
                        return True
            elif _dl_expr_escape(child, carriers, proven, False):
                return True
        return False
    # Unknown shapes refuse the benefit of the doubt: any carrier
    # reference at all disqualifies.
    return _dl_any_carrier(expr, carriers)


def _direct_lane_borrow_summary(module: dict[str, Any], mir_names: set) -> dict[str, set]:
    """The borrow positions of user functions and methods the mir lane
    does not lower - the direct-lane twin of `_param_borrow_summary`.

    Class methods never mir-lower, so the mir kernel's callee summaries
    never cover them, and every object passed to any method escaped -
    the dominant real-world memory hole, since `r = Rec(); r.m()` in a
    mir-lane loop dropped the whole slot out of the counting discipline.
    The scan here proves the common case directly on the IR body: a
    parameter whose uses are pure reads (attribute access, comparisons,
    iteration, passing into already-proven borrow positions) never moves
    ownership anywhere, because the direct lane neither retains nor
    consumes - so the caller's teardown of the argument's owner slot is
    balanced. Positions that move the object into memory which outlives
    the call stay disqualifying: store values (field, item, display
    element), returns (the mir caller would treat the alias as owned
    while the callee never increfs - a double-free), unproven call
    arguments, and global bindings. The pass-through fixpoint mirrors
    the mir kernel's: seeds are positions with no escaping use, each
    round admits positions whose call edges all land in proven ones.
    """
    bodies: dict[str, Any] = {}
    for fn in tget(module, "functions") or []:
        fname = tget(fn, "name")
        if fname not in mir_names:
            bodies[fname] = fn
    for cls in _items(module, "classes"):
        cls_name = _opt_str(cls, "name")
        for method in _items(cls, "methods"):
            bodies["cls." + cls_name + "." + _opt_str(method, "name")] = method

    def param_escapes(entry: Any, position: int, proven: dict[str, set]) -> bool:
        params = tget(entry, "params") or []
        if position >= len(params):
            return True
        pname = tget(params[position], "name")
        local_names = set()
        for local in tget(entry, "locals") or []:
            local_names.add(tget(local, "name"))
        for param in params:
            local_names.add(tget(param, "name"))
        # Carrier propagation: `x = self` and copies of copies. A bare
        # name copy is the only shape that carries the object itself -
        # every other expression produces a borrow or a new object.
        carriers = {pname}
        assigns: list[Any] = []
        _dl_each_stmt(tget(entry, "body"), lambda s: assigns.append(s) if tacc(s, "kind") == "assign" else None)
        changed = True
        rounds = len(assigns) + 1
        while changed and rounds > 0:
            changed = False
            rounds -= 1
            for stmt in assigns:
                target = tget(stmt, "target")
                value = tget(stmt, "value")
                if (
                    isinstance(target, str)
                    and target not in carriers
                    and target in local_names
                    and tget(value, "kind") == "name"
                    and tget(value, "id") in carriers
                ):
                    carriers.add(target)
                    changed = True
        escaped = False

        def visit(stmt: Any) -> None:
            nonlocal escaped
            if escaped:
                return
            kind = tget(stmt, "kind")
            if kind == "assign":
                target = tget(stmt, "target")
                value = tget(stmt, "value")
                if tget(value, "kind") == "name" and tget(value, "id") in carriers:
                    # A bare copy: benign into a local, a stash into
                    # anything else (a global binding).
                    if not isinstance(target, str) or target not in local_names:
                        escaped = True
                    return
                if _dl_expr_escape(value, carriers, proven, False):
                    escaped = True
                return
            if kind == "return":
                value = tget(stmt, "value")
                if value is not None and _dl_expr_escape(value, carriers, proven, True):
                    escaped = True
                return
            if kind == "setattr":
                if _dl_expr_escape(tget(stmt, "object"), carriers, proven, False):
                    escaped = True
                    return
                if _dl_expr_escape(tget(stmt, "value"), carriers, proven, True):
                    escaped = True
                return
            if kind == "setitem":
                if _dl_expr_escape(tget(stmt, "container"), carriers, proven, False):
                    escaped = True
                    return
                if _dl_expr_escape(tget(stmt, "index"), carriers, proven, False):
                    escaped = True
                    return
                if _dl_expr_escape(tget(stmt, "value"), carriers, proven, True):
                    escaped = True
                return
            if kind in ("expr", "raise"):
                sub = tget(stmt, "expr")
                if sub is None:
                    sub = tget(stmt, "value")
                if _dl_expr_escape(sub, carriers, proven, False):
                    escaped = True
                return
            if kind in ("if", "while"):
                if _dl_expr_escape(tget(stmt, "cond"), carriers, proven, False):
                    escaped = True
                return
            if kind in ("pass", "break", "continue", "try"):
                return
            # Unknown statement shapes: context-blind refusal.
            for key in stmt.keys() if hasattr(stmt, "keys") else []:
                if key in ("kind", "span"):
                    continue
                if _dl_any_carrier(tget(stmt, key), carriers):
                    escaped = True
                    return

        _dl_each_stmt(tget(entry, "body"), visit)
        return escaped

    out: dict[str, set] = {name: set() for name in bodies}
    changed = True
    rounds = len(bodies) + 1
    while changed and rounds > 0:
        changed = False
        rounds -= 1
        for name, entry in bodies.items():
            params = tget(entry, "params") or []
            for position in range(len(params)):
                if position in out[name]:
                    continue
                if not param_escapes(entry, position, out):
                    out[name].add(position)
                    changed = True
    return out
