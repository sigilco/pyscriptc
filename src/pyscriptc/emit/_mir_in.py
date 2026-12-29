"""The MIR-or-direct adapter seam (B11).

One module owns the per-function lane verdict so the flip decision has a
single place to land: today `emit_llvm_mir` splices MIR-lowered bodies over
the direct emitter's text, and each function the slice rejects rides the
direct path unchanged. This module is where that hand-off is recorded: for
every IR function the plan says either MIR (the `MirFunction` the lane
lowered) or the direct path (a fallback record), so the telemetry the
design note (`.agents/docs/design/mir-adapter-telemetry.md`) specifies has
one producer and one call site.

The verdict itself is not re-decided here: `mirlower.lower_module` already
runs the slice predicates and the callee fixpoint, and its `skipped` list is
the authoritative out-of-lane set. The adapter maps each IR function to its
`MirFunction` or records the fallback with the reason the coverage script's
predicate chain reports (`out_of_slice_reason`, the same walk
`scripts/mir_coverage.py` uses; the script delegates here so the vocabulary
has one source). A function `supported_fn` accepts but the callee fixpoint
rejects records `fn:callee out of slice`, matching the coverage report.

Records carry exactly the note's three fields — `module` (the IR
`sourceFile`), `function` (the IR function name) and `reason` — and nothing
else. They surface through `last_plan()` for the CLI's `--debug` table and
`summary.json`, and through the `emit.mir` / `emit.mir.adapter` audit-log
events. All of it is a side channel: the emitted `.ll`, the IR and the TIR
hashes do not move.

Self-host spell: IR payloads are `Dict[str, Any]` and node reads go through
`in` checks and subscripts, the same shape `mirlower.py` lowers clean.
"""

from __future__ import annotations

from typing import Any, Dict

from pyscriptc.emit._ir import _items, _opt_str
from pyscriptc.log import emit_event
from pyscriptc.mir import MirFunction, MirModule
from pyscriptc.mirlower import lower_module, supported_expr, supported_fn, supported_stmt, supported_type
from pyscriptc.tacc import tacc, tget, thas, tset

# The reason walk's child tables, the same keys `scripts/mir_coverage.py`
# used before the walk moved here. Lists iterate and the frozenset is the
# membership table, the spellings `mirlower.py` lowers clean.
_EXPR_CHILDREN = ["operand", "left", "right", "value", "hay", "needle"]
_STMT_EXPRS = ["object", "value", "expr", "cond"]
_STMT_BODIES = ["then", "else", "body"]

_CALLEE_REASON = "fn:callee out of slice"


def _expr_label(expr: Dict[str, Any]) -> str:
    """The rejected expression's label: kind, plus op and type kind where the
    node carries them (`expr:binary & int`, `expr:call`, ...)."""
    kind: str = tacc(expr, "kind")
    tkind: str = "None"
    if thas(expr, "type"):
        typ: Dict[str, Any] = tacc(expr, "type")
        if thas(typ, "kind"):
            tkind = tacc(typ, "kind")
    if kind in ("binary", "compare", "unary") and thas(expr, "op"):
        op: str = tacc(expr, "op")
        return f"expr:{kind} {op} {tkind}"
    if kind in ("const", "name"):
        return f"expr:{kind} {tkind}"
    return f"expr:{kind}"


def _expr_reason(expr: Dict[str, Any]) -> str:
    """The innermost rejected node under an expression `supported_expr` rejects."""
    for key in _EXPR_CHILDREN:
        if not thas(expr, key):
            continue
        raw: Dict[str, Any] | None = tacc(expr, key)
        if raw is None:
            continue
        child: Dict[str, Any] = raw
        if not thas(child, "kind"):
            continue
        if not supported_expr(child):
            return _expr_reason(child)
    return _expr_label(expr)


def _stmt_reason(stmt: Dict[str, Any]) -> str:
    """The innermost rejected node under a statement `supported_stmt` rejects."""
    for key in _STMT_EXPRS:
        if not thas(stmt, key):
            continue
        raw: Dict[str, Any] | None = tacc(stmt, key)
        if raw is None:
            continue
        child: Dict[str, Any] = raw
        if not thas(child, "kind"):
            continue
        none_typed = False
        if thas(child, "type"):
            ctyp: Dict[str, Any] = tacc(child, "type")
            if thas(ctyp, "kind"):
                ctype_kind: str = tacc(ctyp, "kind")
                if ctype_kind == "none":
                    none_typed = True
        if none_typed and key != "cond":
            ckind: str = tacc(child, "kind")
            if ckind not in ("const", "name"):
                return f"{_expr_label(child)} (none-typed)"
            continue
        if not supported_expr(child):
            return _expr_reason(child)
    for key in _STMT_BODIES:
        if not thas(stmt, key):
            continue
        body: list[Dict[str, Any] | None] = tacc(stmt, key)
        for item in body:
            if item is None:
                continue
            inner: Dict[str, Any] = item
            if thas(inner, "kind") and not supported_stmt(inner):
                return _stmt_reason(inner)
    skind: str = tacc(stmt, "kind")
    return f"stmt:{skind}"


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


def _dl_expr_escape(expr: Any, carriers: set, proven: Dict[str, set], dangerous: bool) -> bool:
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


def _direct_lane_borrow_summary(module: Dict[str, Any], mir_names: set) -> Dict[str, set]:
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
    bodies: Dict[str, Any] = {}
    for fn in tget(module, "functions") or []:
        fname = tget(fn, "name")
        if fname not in mir_names:
            bodies[fname] = fn
    for cls in _items(module, "classes"):
        cls_name = _opt_str(cls, "name")
        for method in _items(cls, "methods"):
            bodies["cls." + cls_name + "." + _opt_str(method, "name")] = method

    def param_escapes(entry: Any, position: int, proven: Dict[str, set]) -> bool:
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

    out: Dict[str, set] = {name: set() for name in bodies}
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


def out_of_slice_reason(fn: Dict[str, Any]) -> str | None:
    """Why `supported_fn` rejects `fn`, or None when it is in the slice.

    The first failing check wins, in `supported_fn`'s own order: closure
    env, return type, params, locals, then the first rejected statement.
    """
    if supported_fn(fn):
        return None
    if thas(fn, "env"):
        env: str | None = tacc(fn, "env")
        if env is not None:
            return "fn:closure env"
    rt: Dict[str, Any] = tacc(fn, "returnType")
    rtk: str = tacc(rt, "kind")
    if rtk != "none" and not supported_type(rt):
        return f"return:{rtk}"
    for key, label, allow_none in (("params", "param", False), ("locals", "local", True)):
        entries: list[Dict[str, Any]] = tacc(fn, key)
        for entry in entries:
            typ: Dict[str, Any] = tacc(entry, "type")
            kind: str = tacc(typ, "kind")
            if kind == "none":
                if allow_none:
                    continue
                return f"{label}:{kind}"
            if not supported_type(typ):
                return f"{label}:{kind}"
    body: list[Dict[str, Any]] = tacc(fn, "body")
    for stmt in body:
        if not supported_stmt(stmt):
            return _stmt_reason(stmt)
    return "fn:unclassified"


def route_function(fn: Dict[str, Any], lowered: Dict[str, MirFunction]) -> MirFunction | None:
    """One IR function's lane verdict: its `MirFunction` on the MIR lane,
    None when the function rides the direct path unchanged.

    The verdict is membership in the set `lower_module` admitted — the
    slice predicates plus the callee fixpoint — not `supported_fn` alone,
    so a caller of an out-of-lane callee stays on the direct path with
    them.
    """
    name: str = tacc(fn, "name")
    return lowered.get(name)


def _fallback_record(fn: Dict[str, Any], source_file: str) -> Dict[str, Any]:
    """The three-field record for one function leaving the MIR lane."""
    name: str = tacc(fn, "name")
    reason = out_of_slice_reason(fn)
    record_reason: str = _CALLEE_REASON
    if reason is not None:
        record_reason = reason
    record: Dict[str, Any] = {"module": source_file, "function": name, "reason": record_reason}
    return record


def plan_module(module: Dict[str, Any]) -> Dict[str, Any]:
    """Lower `module` through the MIR lane and record every fallback.

    This is the adapter's one entry point: `emit_llvm_mir` calls it once
    per compile. The returned payload carries the `MirModule` the emitter
    splices (`plan["mir"]`), the fallback records sorted by function name
    (`plan["fallbacks"]`), the in-lane count (`plan["lowered"]`) and the
    module's `sourceFile` (`plan["source_file"]`); the CLI's debug surface
    reads the same payload through `last_plan()`.
    """
    mir: MirModule = lower_module(module)
    by_name: Dict[str, MirFunction] = {}
    for mir_fn in mir.functions:
        by_name[mir_fn.name] = mir_fn
    source_file: str = tacc(module, "sourceFile")
    fns: list[Dict[str, Any]] = tacc(module, "functions")
    names: list[str] = []
    record_by_name: Dict[str, Any] = {}
    for ir_fn in fns:
        if route_function(ir_fn, by_name) is not None:
            continue
        record = _fallback_record(ir_fn, source_file)
        fname: str = tacc(record, "function")
        names.append(fname)
        tset(record_by_name, fname, record)
    # One module per plan, so module-then-function order is function order.
    # `sorted(key=)` does not lower on record elements; sorting the names
    # and looking each record back up keeps the same order fence-free.
    fallbacks: list[Dict[str, Any]] = []
    for name in sorted(names):
        rec: Dict[str, Any] = record_by_name[name]
        fallbacks.append(rec)
    lowered: int = len(mir.functions)
    plan: Dict[str, Any] = {}
    tset(plan, "mir", mir)
    tset(plan, "fallbacks", fallbacks)
    tset(plan, "lowered", lowered)
    tset(plan, "source_file", source_file)
    tset(_LAST_PLAN, "plan", plan)
    _log_plan(lowered, fallbacks)
    return plan


def _log_plan(lowered: int, fallbacks: list[Dict[str, Any]]) -> None:
    """The audit-log surface: one INFO summary per compile, one DEBUG
    record per adapter function (the local log may hold the source path).

    The payloads go through `emit_event` positionally: keyword arguments
    and mixed-type dict literals are outside the self-host subset, so the
    summary dict is built by subscript stores into a `Dict[str, Any]`.
    """
    reasons: Dict[str, int] = {}
    for record in fallbacks:
        reason: str = tacc(record, "reason")
        if reason in reasons:
            tset(reasons, reason, reasons[reason] + 1)
        else:
            tset(reasons, reason, 1)
    payload: Dict[str, Any] = {}
    tset(payload, "lowered", lowered)
    tset(payload, "adapter", len(fallbacks))
    tset(payload, "reasons", reasons)
    emit_event("info", "emit.mir", payload)
    for record in fallbacks:
        emit_event("debug", "emit.mir.adapter", record)


# The most recent plan, for the CLI's debug surface: a dict cell so the
# write stays a plain subscript store (no `global` declaration).
_LAST_PLAN: Dict[str, Any] = {}


def last_plan() -> Dict[str, Any] | None:
    """The plan the most recent `plan_module` call recorded, or None."""
    if not thas(_LAST_PLAN, "plan"):
        return None
    plan: Dict[str, Any] = tacc(_LAST_PLAN, "plan")
    return plan
