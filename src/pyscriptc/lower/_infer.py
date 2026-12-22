"""Type inference and pinning, split verbatim from `lower.__init__`.

`TypeInferMixin` holds the inference peek, signature inference, call-site
type collection and the pin/bridge family; `Lowerer` composes it, so every
method stays reachable as `self._infer_type_of(...)` and friends. Every body
below is the code that lived in `lower.__init__`, unchanged: the IR and
diagnostics are byte-identical.
"""

from __future__ import annotations

import ast
from typing import Any, NoReturn

from pyscriptc.ir import types_equal
from pyscriptc.lower._core import (
    Fence,
    _has_typevar,
    _ir_kinds_of,
    _maybe_type_kind,
    _peek_annotated_params,
    _peek_annotation,
    _show,
    _type_kind,
    _type_rt,
)
from pyscriptc.tacc import tacc, tget, tset


class TypeInferMixin:
    def _record_inference(self, record: dict[str, Any]) -> None:
        """Record one accepted inference fact.

        The list lives on the bridge when one is wired (a package compile
        gathers every file's records in one place) and on the lowerer
        otherwise (a single-file compile with no bridge).
        """
        target = self.bridge
        sink = getattr(target, "infer_records", None)
        if sink is None:
            self.infer_records.append(record)
        else:
            sink.append(record)

    def _bridge_type(self, node: ast.expr) -> dict[str, Any] | None:
        """The IR type the checker inferred for an expression, or None.

        The bridge answers only when it proved a type the lowered subset can
        express; anything else returns None and the caller keeps its fence.
        """
        if self.bridge is None:
            return None
        inferred = self.bridge.inferred_type(node, self.classes)
        if inferred is None:
            return None
        return inferred

    def _bridge_def(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> Any:
        """DefFacts the checker holds for one `def`, or None without a bridge."""
        if self.bridge is None:
            return None
        return self.bridge.def_facts(node)

    def _bridge_param_type(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, arg: ast.arg) -> dict[str, Any] | None:
        """The IR type the checker proved for an unannotated parameter, or None."""
        if self.bridge is None:
            return None
        return self.bridge.param_type(fn, arg.arg, self.classes)

    def _checker_pin_type(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, arg: ast.arg) -> dict[str, Any] | None:
        """The IR type the package's call sites proved for this parameter, or None.

        The pin is a whole-package fact (`pyscriptc infer` ran the checker
        over every module and reduced the call sites to the parameters
        every caller agreed on). It applies only to a module-level def the
        pin names by its qualified name; a method or a def the pin does not
        name keeps its fence.
        """
        if self.call_site_facts is None:
            return None
        from pyscriptc.inferfacts import parse_pin_type

        pins = self.call_site_facts.pins_for(f"{self.module_name}.{fn.name}" if self.module_name else fn.name)
        pin = pins.get(arg.arg)
        if pin is None:
            return None
        from pyscriptc.factsbridge import facts_to_ir

        parsed = parse_pin_type(pin.kind)
        if parsed is None:
            return None
        ir = facts_to_ir(parsed, self.classes)
        if ir is not None:
            self._record_inference(
                {
                    "kind": "param",
                    "module": self.module_name,
                    "name": f"{fn.name}.{arg.arg}",
                    "type": pin.kind,
                    "proof": (
                        f"pyrefly proved the type of every argument passed to {arg.arg} across {pin.sites} call site(s)"
                    ),
                }
            )
        return ir

    def _bridge_return_type(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, Any] | None:
        """The IR type the checker inferred for a missing return annotation."""
        if self.bridge is None:
            return None
        return self.bridge.return_type(fn, self.classes)

    _PEEK_UNSAFE = {"abi_call", "free", "consume", "yield_expr", "await_expr"}

    def _infer_type_of(self, node: ast.expr) -> dict[str, Any] | None:
        """The type lowering would give `node`, or None when it does not lower.

        The peek (issue #500) lowers the expression speculatively: the IR
        goes to a throwaway prelude and the temp counter is restored, so a
        non-trivial value lowers twice. Comprehension scaffolding is nested
        and restored like any other state; the read-only expressions return
        identical types on the real pass, which then emits the effects.
        Calls whose results are lowered outside the IR (abi thunks, handle
        frees and consumes) are refused: the peek must not run the runtime
        twice. A fence inside the peek is the refusal, not a diagnostic:
        inference never guesses, and the caller keeps its own message.
        """

        class _Peek:
            def __enter__(s) -> bool:
                if self.inf_peek:
                    return False
                s.saved_prelude = self.prelude
                s.saved_temp_n = self.temp_n
                s.saved_fences = self.caught
                s.saved_comp = (
                    self.comp_elt,
                    self.comp_key,
                    self.comp_kind,
                    self.comp_gens,
                    self.comp_ifs,
                    self.comp_dest,
                    self.comp_init,
                    self.comp_expect,
                    self.comp_ready,
                    self.comp_pred,
                )
                s.saved_dead = self.dead_names
                s.saved_exc = self.exc_stack
                s.saved_broke = self.broke_flag
                s.saved_break = self.break_flag
                s.saved_cont = self.continue_flag
                # boxed:begin
                # A peek cannot bind an island module handle local (issues
                # #650, #643): the island calls it walks return an isolated
                # handle node instead of touching the scope's prelude.
                s.saved_peeking = self.peeking
                self.peeking = True
                # boxed:end
                self.prelude = []
                self.caught = []
                self.inf_peek = True
                self.inf_depth += 1
                return True

            def __exit__(s, *exc) -> None:
                if not hasattr(s, "saved_prelude"):
                    return
                self.inf_depth -= 1
                if self.inf_depth == 0:
                    self.inf_peek = False
                self.prelude = s.saved_prelude
                self.temp_n = s.saved_temp_n
                self.caught = s.saved_fences
                (
                    self.comp_elt,
                    self.comp_key,
                    self.comp_kind,
                    self.comp_gens,
                    self.comp_ifs,
                    self.comp_dest,
                    self.comp_init,
                    self.comp_expect,
                    self.comp_ready,
                    self.comp_pred,
                ) = s.saved_comp
                self.dead_names = s.saved_dead
                self.exc_stack = s.saved_exc
                self.broke_flag = s.saved_broke
                self.break_flag = s.saved_break
                self.continue_flag = s.saved_cont
                # boxed:begin
                self.peeking = s.saved_peeking
                # boxed:end

        if any(k in self._PEEK_UNSAFE for k in _ir_kinds_of(node)):
            return None
        with _Peek() as ok:
            if not ok:
                return None
            try:
                value = self._expr(node)
            except Fence:
                return None
            if self.caught:
                return None
            return tacc(value, "type")

    def _infer_type_known(self, node: ast.expr) -> dict[str, Any] | None:
        """The type of a call to a `def` this module already signed, or None.

        The peek cannot lower a user call speculatively (the callee's body
        may not have lowered yet), but the signature pass has already
        proven the return types of every def that signed. A direct call
        whose callee is one of those names returns the signature's return
        type without lowering anything: the real pass emits the call.
        """

        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            return None
        # boxed:begin
        # The boxed tier (issue #612): a call to an island function is an
        # opaque handle, never a typed return; the peek must not give the
        # call site the signature's return type, because the body never
        # lowers and the trampoline marshals by annotation only.
        if node.func.id in self.island_fns:
            return None
        # boxed:end
        sig = self.sigs.get(node.func.id)
        if sig is None or node.func.id in self.generic_fns:
            return None
        params, ret = sig
        if _type_kind(ret) == "none" or _has_typevar(ret):
            return None
        if any(k in self._PEEK_UNSAFE for k in _ir_kinds_of(node)):
            return None
        return ret

    def _tuple_fields_of(self, typ: dict[str, Any] | None) -> list[dict[str, Any]] | None:
        """The field types of a synthetic tuple class type, or None.

        `_tuple_type` spells the fields into the class name
        (`tuple_3_str_str_str`); this decodes the slugs back to the IR
        types. A type that is not a synthetic tuple, or a slug the subset
        cannot express, returns None so the caller refuses rather than
        approximate.
        """

        if not isinstance(typ, dict) or _maybe_type_kind(typ) != "class":
            return None
        info = self.classes.get(tacc(typ, "name"))
        if info is None or not tget(info, "tuple") or not tget(info, "synthetic"):
            return None
        return [tacc(field, "type") for field in tacc(info, "fields")]

    def _infer_signature(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, Any] | None:
        """The return type the function's own body proves, or None.

        The peek (issue #500) scans the body's `return` statements, lowers
        each returned expression under the peek, and keeps the type when
        every return agrees, at least one return exists, and every path
        returns. Only what the body proves is acceptable: a missing
        parameter annotation, a call that does not lower or a type the
        subset cannot express means the peek returns None and the caller
        keeps its fence. Defaults are irrelevant here on purpose: a typed
        default is a value at the call site, never the body's parameter
        type, so it does not flow into the inferred return. The PS1004
        fall-off-the-end fence is replayed by the real pass, which signs
        and lowers the body for real.

        When the body's own proof fails, the checker's proof is the
        fallback (`--bridge pyrefly`, `pyscriptc infer`): the checker
        types the whole body, so it sees returns the subset's peek cannot
        lower. The checker's answer is used only when the subset can
        express it, and it is recorded so `compile --debug` shows it.
        """
        if fn.returns is not None or self.function is None:
            return None
        if self.inf_peek:
            # A signature being peeked proves no further def's return: the
            # nested peek would replay the same fences and recurse.
            return None
        if isinstance(fn, ast.AsyncFunctionDef):
            return None
        for node in ast.walk(fn):
            if isinstance(node, (ast.Yield, ast.YieldFrom)):
                return None
        # The body's own local assignments participate: a returned value
        # may name a local (`return mapping.get(k)`), and the local's type
        # is the same body-proven fact this peek derives. The scan is the
        # same top-level shape the real body lowers; a value that does not
        # lower leaves the name out.
        saved_locals = self.locals
        body_locals = dict(_peek_annotated_params(self, fn))
        # The annotated parameters are visible to the scan immediately: a
        # value expression may name one (`[0.0] * n` under `n: int`), and
        # the fact is the def's own annotation, not a guess.
        self.locals = {**saved_locals, **body_locals}
        saved_fn_body = self.fn_body
        self.fn_body = list(fn.body)
        try:
            for item in fn.body:
                if isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name):
                    name = item.targets[0].id
                    if name in body_locals:
                        continue
                    # An empty display says nothing on its own; the same
                    # accumulated-type pass the real assignment uses reads
                    # the appends and item writes in this body. The fn_body
                    # window above is what that pass scans.
                    typ = self._infer_accumulated_type(item) or self._infer_type_of(item.value)
                    if typ is not None and _type_kind(typ) != "none":
                        tset(body_locals, name, typ)
                        tset(self.locals, name, typ)
                elif (
                    isinstance(item, ast.Assign)
                    and len(item.targets) == 1
                    and isinstance(item.targets[0], ast.Tuple)
                    and all(isinstance(elt, ast.Name) for elt in item.targets[0].elts)
                ):
                    # `stem, dot, ext = value.rpartition(".")`: a fixed-arity
                    # tuple unpack of a call the peek can prove. The synthetic
                    # tuple class name carries the field kinds
                    # (`tuple_3_str_str_str`), and each name takes its field
                    # type; a type the name does not decode leaves the whole
                    # unpack out (never a guess).
                    typ = self._infer_type_of(item.value)
                    fields = self._tuple_fields_of(typ)
                    if fields is not None and len(fields) == len(item.targets[0].elts):
                        for elt, field in zip(item.targets[0].elts, fields, strict=True):
                            body_locals[elt.id] = field
                            self.locals[elt.id] = field
        finally:
            self.fn_body = saved_fn_body
        self.locals = {**saved_locals, **body_locals}
        returns: list[dict[str, Any]] = []
        # The return scan lowers returned values through `_infer_type_of`,
        # whose own peek guard refuses a nested peek. The scan window sets
        # no flag here: the peek opens per returned expression.
        try:
            for stmt in ast.walk(fn):
                if isinstance(stmt, ast.Return):
                    returns.append(stmt)
            if any(item.value is None for item in returns):
                # A bare `return`: the body proves nothing beyond None, but
                # mixing bare and valued returns means the paths disagree.
                # Fall back to the zero-return rule below only when none
                # carries a value.
                if not all(item.value is None for item in returns):
                    return None
            if not returns or all(item.value is None for item in returns):
                # No return at all, or only bare ones: every path falls off
                # the end, so the body proves `None` (CPython semantics,
                # not a guess). A generator is refused above by the yield
                # scan. The PS1004 fence does not apply: nothing can fall
                # off because nothing expects a value.
                return _type_rt({"kind": "none"})
            inferred = None
            for item in returns:
                assert item.value is not None
                typ = self._infer_type_of(item.value)
                if typ is None or _type_kind(typ) == "none":
                    return None
                if inferred is None:
                    inferred = typ
                elif not types_equal(inferred, typ):
                    return None
        finally:
            self.locals = saved_locals
        assert inferred is not None
        if _has_typevar(inferred):
            return None
        return inferred

    def _infer_yield_type(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, Any] | None:
        """The yielded element type an unannotated generator body proves, or None.

        The yield-side counterpart of `_infer_signature` (issue #500): a
        `def g(...)` carrying `yield` and no return annotation gets the one
        type every yield agrees on, which the coro signature reads as
        `Iterator[elem]` with send and return both None. Only the shape the
        pass lowers without a send or stop type qualifies: no `yield
        from`, no valued `return`, and the yields are collected in the
        function's own scope (a nested def's yields do not vote). Anything
        else returns None and the caller keeps its PS1001 fence:
        inference never guesses.
        """
        if fn.returns is not None or self.function is None or self.inf_peek:
            return None
        if isinstance(fn, ast.AsyncFunctionDef):
            return None
        yields: list[ast.Yield] = []
        stack: list[ast.AST] = list(reversed(fn.body))
        refused = False
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(node, ast.YieldFrom) or (isinstance(node, ast.Return) and node.value is not None):
                refused = True
                break
            if isinstance(node, ast.Yield):
                yields.append(node)
            stack.extend(reversed(list(ast.iter_child_nodes(node))))
        if refused or not yields:
            return None
        saved_locals = self.locals
        saved_fn_body = self.fn_body
        body_locals = dict(_peek_annotated_params(self, fn))
        self.locals = {**saved_locals, **body_locals}
        self.fn_body = list(fn.body)
        try:
            self._yield_bind_locals(fn.body)
            inferred = None
            for node in yields:
                if node.value is None:
                    return None
                typ = self._infer_type_of(node.value)
                if typ is None or _type_kind(typ) == "none":
                    return None
                if inferred is None:
                    inferred = typ
                elif not types_equal(inferred, typ):
                    return None
        finally:
            self.fn_body = saved_fn_body
            self.locals = saved_locals
        if inferred is None or _has_typevar(inferred):
            return None
        return inferred

    def _yield_elem_of_iter(self, iter_node: ast.expr) -> dict[str, Any] | None:
        """The element type a `for` target takes, or None when unproven.

        `range(...)` yields int without a peek; a list, dict, set or str
        iterable yields its element (a dict its keys, bytes its ints), and
        a resumable or iterator class yields the element its class record
        carries. Anything else stays unbound so a yield that reads the
        target refuses the inference.
        """
        if isinstance(iter_node, ast.Call) and isinstance(iter_node.func, ast.Name) and iter_node.func.id == "range":
            return {"kind": "int"}
        typ = self._infer_type_of(iter_node)
        if typ is None:
            return None
        kind = _maybe_type_kind(typ)
        if kind == "list":
            return tacc(typ, "elem")
        if kind == "dict":
            return tacc(typ, "key")
        if kind == "str":
            return {"kind": "str"}
        if kind == "bytes":
            return {"kind": "int"}
        if kind == "iter" and tget(typ, "elem") is not None:
            return tacc(typ, "elem")
        if kind == "class":
            name = tget(typ, "name")
            info = self.classes.get(name) if isinstance(name, str) else None
            if info is not None and tget(info, "iterator") and tget(typ, "elem") is not None:
                return tacc(typ, "elem")
            if info is not None and tget(info, "coro") and tget(info, "coro_elem") is not None:
                return tacc(info, "coro_elem")
        return None

    def _yield_bind_locals(self, body: list[ast.stmt]) -> None:
        """Bind the body's own local names for the yield-type peek.

        The same source-order walk `_call_site_types` runs for call-site
        pins, trimmed to what a yield value can read: assigns, annotated
        assigns, augmented assigns, `for` targets (range and the iterable
        kinds `_yield_elem_of_iter` proves), and the compound statements
        that nest them. A name bound twice with different types leaves the
        table: the ambiguity refuses the peek rather than guessing.
        """

        def _bind(name: str, typ: dict[str, Any] | None) -> None:
            if typ is None or name in self.bindings or _type_kind(typ) == "none":
                return
            known = self.locals.get(name)
            if known is not None and not types_equal(known, typ):
                self.locals.pop(name, None)
                return
            tset(self.locals, name, typ)

        def _visit(stmts: list[ast.stmt]) -> None:
            for item in stmts:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                if isinstance(item, ast.Assign):
                    if len(item.targets) == 1 and isinstance(item.targets[0], ast.Name):
                        _bind(item.targets[0].id, self._infer_type_of(item.value))
                    elif (
                        len(item.targets) == 1
                        and isinstance(item.targets[0], ast.Tuple)
                        and all(isinstance(elt, ast.Name) for elt in item.targets[0].elts)
                    ):
                        value_type = self._infer_type_of(item.value)
                        fields = self._tuple_fields_of(value_type)
                        if (
                            fields is None
                            and isinstance(value_type, dict)
                            and _maybe_type_kind(value_type) == "list"
                            and not tget(value_type, "set")
                        ):
                            fields = [tacc(value_type, "elem")] * len(item.targets[0].elts)
                        if fields is not None and len(fields) == len(item.targets[0].elts):
                            for elt, field in zip(item.targets[0].elts, fields, strict=True):
                                _bind(elt.id, field)
                elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    typ = _peek_annotation(item.annotation)
                    if _maybe_type_kind(typ) == "__peek_unresolved__":
                        typ = self._infer_type_of(item.value) if item.value is not None else None
                    _bind(item.target.id, typ)
                elif isinstance(item, ast.AugAssign) and isinstance(item.target, ast.Name):
                    left = self.locals.get(item.target.id)
                    if left is not None:
                        binop = ast.BinOp(
                            left=ast.Name(id=item.target.id, ctx=ast.Load()), op=item.op, right=item.value
                        )
                        ast.copy_location(binop, item)
                        _bind(item.target.id, self._infer_type_of(binop))
                elif isinstance(item, (ast.For, ast.AsyncFor)):
                    if isinstance(item.target, ast.Name):
                        _bind(item.target.id, self._yield_elem_of_iter(item.iter))
                    _visit(item.body)
                    _visit(item.orelse)
                elif isinstance(item, ast.While):
                    _visit(item.body)
                    _visit(item.orelse)
                elif isinstance(item, ast.If):
                    _visit(item.body)
                    _visit(item.orelse)
                elif isinstance(item, ast.With):
                    for entry in item.items:
                        if isinstance(entry.optional_vars, ast.Name):
                            opened = self._infer_type_of(entry.context_expr)
                            if opened is not None and _maybe_type_kind(opened) == "class":
                                _bind(entry.optional_vars.id, opened)
                    _visit(item.body)
                elif isinstance(item, (ast.Try, ast.TryStar)):
                    _visit(item.body)
                    for handler in item.handlers:
                        _visit(handler.body)
                    _visit(item.orelse)
                    _visit(item.finalbody)
                elif isinstance(item, ast.Match):
                    for case in item.cases:
                        _visit(case.body)

        _visit(body)

    def _bridged_signature(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, Any] | None:
        """The return type the checker proved for this def, or None.

        The checker's answer is the fallback for the body's own proof: it
        types the whole body, so it proves a return the subset's peek
        cannot lower (a call the subset refuses, a builtin it does not
        know). Only a type the subset can express is used, and only when
        the checker proved a concrete one (never `Any`).

        The soundness rule is the compiler's: the compiled function must
        return what the body returns. So the checker's answer is accepted
        only when every `return` expression in the body carries a fact
        that agrees with it. A return the checker could not type, or one
        that disagrees, refuses the inference and the fence stands: a
        wrong inference is a miscompile, not a warning.
        """
        if self.bridge is None:
            return None
        proven = self._bridge_return_type(fn)
        if proven is None:
            return None
        if not self._returns_agree(fn, proven):
            return None
        facts = self._bridge_def(fn)
        rendered = None
        if facts is not None and facts.return_type is not None:
            rendered = facts.return_type.runtime_repr
        self._record_inference(
            {
                "kind": "return",
                "module": self.module_name,
                "name": fn.name,
                "type": rendered or str(proven),
                "proof": "the checker proved this return type from the function body, and every return agrees",
            }
        )
        return proven

    def _returns_agree(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, proven: dict[str, Any]) -> bool:
        """Whether every return expression in the body carries the proven type.

        The checker's per-expression facts are the evidence: a return the
        checker typed `str` under a proven `int` means the two disagree
        and the inference is refused. A return with no fact (the checker
        could not type it) refuses the inference too, because the
        compiler cannot prove the body returns what the signature says.
        """
        if self.bridge is None:
            return False
        returns = [stmt.value for stmt in ast.walk(fn) if isinstance(stmt, ast.Return) and stmt.value is not None]
        if not returns:
            # A def with no value return returns None; the checker must
            # have proved None too.
            return tacc(proven, "kind") == "none"
        for value in returns:
            fact = self.bridge.inferred_type(value, self.classes)
            if fact is None:
                return False
            if not types_equal(fact, proven):
                return False
        return True

    def _bindings_types(self) -> dict[str, dict[str, Any]]:
        """The import-bound modules as peekable types.

        The peek lowers module attribute calls (`os.path.splitext(x)`) and
        needs the module names in `locals` as opaque records the attribute
        path resolves. The binding table already proved each import lowers
        (a bad import fenced in `_live_statements`), so this trusts it.
        """

        out: dict[str, dict[str, Any]] = {}
        for name, binding in self.bindings.items():
            if binding.kind == "module":
                tset(out, name, _type_rt({"kind": "module", "name": binding.module}))
        return out

    def _pin_namespace_locals(
        self, functions: list[ast.FunctionDef | ast.AsyncFunctionDef]
    ) -> list[dict[str, Any]] | None:
        """The Namespace fields the module's `add_argument` calls register.

        The pin pass runs before any body lowers, so a namespace attribute
        argument (`batch_rename(args.work_dir, ...)`) has no field types yet:
        the real `add_argument` lowering registers them later. This reads the
        same closed keyword set from the AST, without lowering anything, so
        the peek can type the attribute. Anything the real handler would
        fence (an unknown keyword, a non-constant name) returns None and the
        pin refuses the parameter, exactly as today.

        The scan covers every function in the module, not one caller: an
        argparse parser is module state, and a script may build it in one
        function (`get_parser`) and read the namespace in another (`main`).
        """

        from pyscriptc.restlower._argparse import peek_namespace_fields

        body: list[ast.stmt] = []
        for fn in functions:
            body.extend(fn.body)
        fields = peek_namespace_fields(self, body)
        if fields is None:
            return None
        info = tget(self.classes, "Namespace")
        if info is None:
            return None
        # The peek's Namespace layout is the registered one. The real
        # `add_argument` lowering overwrites it with the same records, so
        # the two agree; the peek never runs the real handler.
        tset(info, "fields", fields)
        tset(info, "own_fields", fields)
        return fields

    def _pin_call_site_params(
        self, functions: list[ast.FunctionDef | ast.AsyncFunctionDef], fences: list[Fence]
    ) -> None:
        """Pin unannotated parameters from their call sites (issue #500).

        Runs after the first signature pass, before any body lowers. A
        parameter with no annotation and no default, whose every call site
        passes a value of one proven type, gets that type: the signature
        pass re-runs for the defs that changed, so their return inference
        sees the pinned parameter. Soundness: every call site must agree,
        a parameter any call passes an unprovable value to stays fenced,
        and nothing here reads a def whose signature already exists with
        all parameters annotated. Recursion through the pinned def itself
        is skipped (the call inside its own body is not a pinning site).
        """

        by_name = {fn.name: fn for fn in functions if isinstance(fn, ast.FunctionDef)}
        self._pin_epoch = 0
        self._pin_caller_calls = {}
        self._pin_caller_locals = {}
        pending = [
            fn
            for fn in by_name.values()
            if not isinstance(fn, ast.AsyncFunctionDef)
            and any(
                arg.annotation is None and not self._has_default(fn, arg.arg)
                for arg in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
            )
        ]
        if not pending:
            return
        # The Namespace field scan is def-independent: one run serves every
        # pending def of this pass (the scan re-derives the same fields each
        # time, so a per-def call inside `_call_site_types` is pure waste).
        namespace_fields = self._pin_namespace_locals(list(by_name.values())) or []
        # The first signature pass fenced the unannotated parameters this
        # pass is about to prove. A def the pin rescues has its stale
        # first-pass fence dropped: the rescued signature is the answer and
        # the earlier PS1001 was a state this pass replaces.
        for _round in range(3):
            changed = False
            for fn in pending:
                if fn.name in self.sigs:
                    continue
                unannotated = [
                    arg
                    for arg in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
                    if arg.annotation is None and not self._has_default(fn, arg.arg)
                ]
                if not unannotated:
                    continue
                pins = self._call_site_types(fn, unannotated, by_name, namespace_fields)
                if not pins:
                    continue
                for arg, typ in pins.items():
                    arg.annotation = self._pin_annotation(typ)
                # The pin mutated caller-visible state: a caller whose own
                # parameter got an annotation reads differently in the
                # caller walk, and every table derived before this point
                # is stale. Bump the epoch so the cached caller walk
                # recomputes (issue #500, the per-round invalidation).
                self._pin_epoch += 1
                saved_prelude = self.prelude
                saved_caught = self.caught
                saved_temp_n = self.temp_n
                saved_function = self.function
                self.prelude = []
                self.caught = []
                self.temp_n = saved_temp_n
                self.function = fn.name
                changed = True
                try:
                    signed = self._signature(fn, None, "method")
                    if signed is None or self.caught:
                        continue
                except Fence:
                    continue
                finally:
                    self.prelude = saved_prelude
                    self.caught = saved_caught
                    self.temp_n = saved_temp_n
                    self.function = saved_function
                self.sigs[fn.name] = signed
                # A new signature is caller-visible state for the peeks
                # (`_call_site_types` reads returns through `self.sigs`).
                self._pin_epoch += 1
                pinned_names = {arg.arg for arg in pins}
                # The fallback tier's signature pass island-planned this def
                # on the first-pass fence the pin just replaced (issue
                # #1616): the rescue voids that fence as a whole, so the
                # island membership it caused goes with it. Nothing else has
                # added names this early - the probe cascade runs after this
                # pass - so the discard cannot undo a legitimate routing.
                self._boxed_island.discard(fn.name)
                fences[:] = [
                    item
                    for item in fences
                    if not (
                        item.code == "PS1001"
                        and item.function == fn.name
                        and item.message in {f"parameter {name} needs an annotation" for name in pinned_names}
                    )
                ]
            if not changed:
                break

    def _has_default(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
        """True when the named positional or keyword-only parameter has a default."""

        plain = fn.args.posonlyargs + fn.args.args
        missing = len(plain) - len(fn.args.defaults)
        for index, arg in enumerate(plain):
            if arg.arg == name:
                return index >= missing
        for arg, default in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True):
            if arg.arg == name:
                return default is not None
        return False

    def _call_site_types(
        self,
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        unannotated: list[ast.arg],
        by_name: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
        namespace_fields: list[dict[str, Any]] | None = None,
    ) -> dict[ast.arg, dict[str, Any]]:
        """The one type every call site proves for each unannotated parameter.

        A call site inside any function body (not the pinned def's own, to
        skip recursion) contributes the argument's peeked type. The first
        disagreement, or a call whose argument does not lower, refuses the
        parameter: no pin.
        """

        wanted = {arg.arg: arg for arg in unannotated}
        pins: dict[str, dict[str, Any]] = {}

        def _call_site_locals(caller: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, dict[str, Any]]:
            """Bind the caller body's own local names for the argument peeks.

            `get_category(ext)` passes a local the caller bound earlier; the
            pin pass runs before any body lowers, so the peek needs those
            names. The walk is recursive in source order (`if`/`for`/`while`
            bodies hold the binding the call site reads, like
            `file_names = sys.argv[1:]` under an `if len(sys.argv)`), and a
            name bound twice with different types leaves the table: the
            ambiguity refuses the pin rather than guessing. Loop targets
            resolve from their iterable when its type is known.

            The table is returned rather than installed: the pin pass asks
            for the same caller once per pending def, and the table is a
            def-independent fact of the caller (it names no def), so the
            caller caches it per pin epoch.
            """

            self.locals = self._bindings_types()

            def _bind(name: str, typ: dict[str, Any] | None) -> None:
                if typ is None or _type_kind(typ) == "none":
                    return
                known = self.locals.get(name)
                if known is not None and not types_equal(known, typ):
                    self.locals.pop(name, None)
                    return
                tset(self.locals, name, typ)

            def _ns_type() -> dict[str, Any] | None:
                """The Namespace type, when the caller registered arguments.

                `args = parser.parse_args()` lowers late; the pin walk binds
                the local so an attribute argument (`args.work_dir`) peeks
                through the field table the add_argument scan built.
                """

                if tget(tget(self.classes, "Namespace", {}), "fields"):
                    return _type_rt({"kind": "class", "name": "Namespace"})
                return None

            def _assign_type(value: ast.expr) -> dict[str, Any] | None:
                if (
                    isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Attribute)
                    and value.func.attr == "parse_args"
                    and (typ := _ns_type()) is not None
                ):
                    return typ
                return self._infer_type_of(value)

            def _visit(body: list[ast.stmt]) -> None:
                for item in body:
                    if isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name):
                        if item.targets[0].id in self.bindings:
                            continue
                        _bind(item.targets[0].id, _assign_type(item.value))
                    elif (
                        isinstance(item, ast.Assign)
                        and len(item.targets) == 1
                        and isinstance(item.targets[0], ast.Tuple)
                        and all(isinstance(elt, ast.Name) for elt in item.targets[0].elts)
                    ):
                        # `_, ext = os.path.splitext(name)`: a fixed-arity
                        # tuple decodes like the return peek's unpack, each
                        # name taking its field's type. A list RHS decodes
                        # as its element type for every name: the real
                        # unpack length-checks at run time and a length
                        # mismatch is CPython's ValueError, so the binding
                        # is exactly as proven as the unpack itself.
                        value_type = self._infer_type_of(item.value)
                        fields = self._tuple_fields_of(value_type)
                        if (
                            fields is None
                            and isinstance(value_type, dict)
                            and _maybe_type_kind(value_type) == "list"
                            and not tget(value_type, "set")
                        ):
                            fields = [tacc(value_type, "elem")] * len(item.targets[0].elts)
                        if fields is not None and len(fields) == len(item.targets[0].elts):
                            for elt, field in zip(item.targets[0].elts, fields, strict=True):
                                _bind(elt.id, field)
                    if isinstance(item, ast.AugAssign) and isinstance(item.target, ast.Name):
                        left = self.locals.get(item.target.id)
                        if left is not None:
                            binop = ast.BinOp(
                                left=ast.Name(id=item.target.id, ctx=ast.Load()), op=item.op, right=item.value
                            )
                            ast.copy_location(binop, item)
                            _bind(item.target.id, self._infer_type_of(binop))
                    if isinstance(item, ast.For) and isinstance(item.target, ast.Name):
                        iter_typ = self._infer_type_of(item.iter)
                        if iter_typ is not None and _maybe_type_kind(iter_typ) in {"list", "dict"}:
                            elem = tacc(iter_typ, "elem") if _type_kind(iter_typ) == "list" else tacc(iter_typ, "key")
                            _bind(item.target.id, elem)
                    if isinstance(item, ast.If):
                        _visit(item.body)
                        _visit(item.orelse)
                    if isinstance(item, (ast.For, ast.While)):
                        if isinstance(item, ast.For) and isinstance(item.target, ast.Name):
                            iter_typ = self._infer_type_of(item.iter)
                            if iter_typ is not None and _maybe_type_kind(iter_typ) in {"list", "dict"}:
                                elem = (
                                    tacc(iter_typ, "elem") if _type_kind(iter_typ) == "list" else tacc(iter_typ, "key")
                                )
                                _bind(item.target.id, elem)
                        _visit(item.body)
                        _visit(item.orelse)
                    if isinstance(item, ast.With):
                        # `with open(p) as f` binds the handle local like the
                        # real lowering does; a general context manager is
                        # refused by its own expression peek.
                        named = [
                            it.optional_vars
                            for it in item.items
                            if it.optional_vars is not None and isinstance(it.optional_vars, ast.Name)
                        ]
                        for it in item.items:
                            if isinstance(it.optional_vars, ast.Name):
                                opened = self._infer_type_of(it.context_expr)
                                if opened is not None and _maybe_type_kind(opened) == "class":
                                    _bind(it.optional_vars.id, opened)
                        if len(item.items) == 1 or named:
                            _visit(item.body)
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue

            # Annotated parameters of the caller are facts the def states,
            # not guesses: an argument the call site passes as a bare
            # parameter (`format_array("t", [n])`) peeks through them. The
            # pins from the caller's own rescue ride along the same way.
            # They bind before the walk: a local's own value may read a
            # parameter (`f = open(fname)`), and the peek needs it then.
            for arg in caller.args.posonlyargs + caller.args.args + caller.args.kwonlyargs:
                if arg.annotation is None:
                    continue
                typ = _peek_annotation(arg.annotation)
                if _maybe_type_kind(typ) not in {None, "__peek_unresolved__"} and arg.arg not in self.bindings:
                    self.locals[arg.arg] = typ
            _visit(caller.body)
            return self.locals

        saved_pin_locals = self.locals
        # The Namespace field scan is a pure function of the module AST and
        # the closed add_argument keyword set: it does not read the pin in
        # flight, and every call computes the same fields. The pin pass asks
        # `_call_site_types` once per pending def, so without the hoist the
        # same scan runs once per def: run it once per `_pin_call_site_params` instead.
        if namespace_fields is None:
            namespace_fields = self._pin_namespace_locals(list(by_name.values())) or []
        for caller in by_name.values():
            # The caller's own facts are def-independent: the call list is a
            # pure AST walk, the locals table names no def. Both are cached
            # per pin epoch (the epoch bumps when a pin lands, so a table
            # computed before the pin is not reused after it).
            calls = self._pin_caller_calls.get(id(caller))
            if calls is None:
                calls = [
                    node for node in ast.walk(caller) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                ]
                self._pin_caller_calls[id(caller)] = calls
            key = (id(caller), self._pin_epoch)
            table = self._pin_caller_locals.get(key)
            if table is None:
                table = _call_site_locals(caller)
                tset(self._pin_caller_locals, key, dict(table))
            else:
                # A fresh copy: the argument peeks below add their own
                # temporaries to the installed table, and the cached one
                # must stay the caller's own names.
                self.locals = dict(table)
            for node in calls:
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                    continue
                if node.func.id != fn.name:
                    continue
                if caller is fn:
                    continue
                for index, arg_node in enumerate(node.args):
                    plain = fn.args.posonlyargs + fn.args.args
                    if index >= len(plain) or plain[index].arg not in wanted:
                        continue
                    name = plain[index].arg
                    typ = self._infer_type_of(arg_node)
                    if typ is None or _type_kind(typ) == "none":
                        pins.pop(name, None)
                        wanted.pop(name, None)
                        continue
                    if name in pins and not types_equal(pins[name], typ):
                        pins.pop(name, None)
                        wanted.pop(name, None)
                        continue
                    if name in wanted:
                        tset(pins, name, typ)
                for kw in node.keywords:
                    if kw.arg is None or kw.arg not in wanted:
                        continue
                    typ = self._infer_type_of(kw.value)
                    if typ is None or _type_kind(typ) == "none":
                        pins.pop(kw.arg, None)
                        wanted.pop(kw.arg, None)
                        continue
                    if kw.arg in pins and not types_equal(pins[kw.arg], typ):
                        pins.pop(kw.arg, None)
                        wanted.pop(kw.arg, None)
                        continue
                    if kw.arg in wanted:
                        pins[kw.arg] = typ
        self.locals = saved_pin_locals
        out: dict[ast.arg, dict[str, Any]] = {}
        for name, typ in pins.items():
            if name in wanted:
                out[wanted[name]] = typ
        return out

    def _pin_annotation(self, typ: dict[str, Any]) -> ast.AST:
        """The annotation spelling for a pinned parameter type, or a poison one.

        `_annotation` re-reads the annotation when the signature pass
        re-runs, so the spelling must round-trip: scalars spell as
        themselves, lists and dicts as generics, a class as its name. A
        type with no spelling here means the pin is refused (the caller
        never sees it: `_call_site_types` only produces the subset this
        helper reads).
        """

        kind = _maybe_type_kind(typ)
        if kind in {"int", "float", "bool", "str", "bytes"}:
            return ast.Name(id=kind, ctx=ast.Load())
        if kind == "list" and tget(typ, "set"):
            return ast.Subscript(
                value=ast.Name(id="set", ctx=ast.Load()), slice=ast.Name(id="int", ctx=ast.Load()), ctx=ast.Load()
            )
        if kind == "list":
            elem = self._pin_annotation(tacc(typ, "elem"))
            return ast.Subscript(value=ast.Name(id="list", ctx=ast.Load()), slice=elem, ctx=ast.Load())
        if kind == "dict":
            key = self._pin_annotation(tacc(typ, "key"))
            value = self._pin_annotation(tacc(typ, "value"))
            return ast.Subscript(
                value=ast.Name(id="dict", ctx=ast.Load()),
                slice=ast.Tuple(elts=[key, value], ctx=ast.Load()),
                ctx=ast.Load(),
            )
        if kind == "class":
            return ast.Name(id=tacc(typ, "name"), ctx=ast.Load())
        return ast.Name(id="__pin_unsupported__", ctx=ast.Load())

    def _infer_widened_none_type(self, stmt: ast.Assign | ast.AnnAssign, target: str) -> dict[str, Any] | None:
        """The `T | None` a None-initialised local widens to (issue #1370).

        A local whose first binding is bare `None` says nothing on its own
        (a fence by the inference contract), but the later typed bindings
        in the same body do: when every other plain `name = v` binding in
        this function's body lowers to one and the same type `T`, the
        local is `T | None` — the value-level reading CPython gives the
        idiom (`section = None` before the loop, `section = name` inside
        it). The None itself never names a type: with no other typed
        binding, or two later bindings that disagree, or any later binding
        the peek cannot lower, the scan refuses and the caller keeps its
        PS1001 fence. Nothing else is inferred from the None alone.

        The scan walks this function's own body the way the real body
        lowers it: a later binding is read under the narrowing context it
        sits in (`section = name` inside `elif name is not None:` reads
        the narrowed `str`, not the `str | None` the unpack bound), and
        the names the body binds earlier are visible to the peek
        (`section = line[1:]` reads the `for` target). Every later
        binding must lower to the same `T` under its own context or the
        widening refuses.
        """
        if self.function is None or self.inf_peek or target in self.bindings:
            return None
        state = _WidenScan(target)
        saved_locals = self.locals
        saved_unwrap = dict(self.opt_unwrap)
        self.locals = dict(saved_locals)
        self.opt_unwrap = {}
        try:
            self._widen_scan_body(self.fn_body, state)
        finally:
            self.locals = saved_locals
            self.opt_unwrap = saved_unwrap
        if state.proven is None or len(state.binds) < 2:
            return None
        first = state.binds[0]
        if not (isinstance(first.value, ast.Constant) and first.value.value is None):
            # The None must be the local's first binding: a `section = name`
            # before the `section = None` is the type the local already
            # proved, and the None after it is a rebind of a live concrete
            # value, not the not-seen-yet state.
            return None
        opt = self._opt_type(state.proven, stmt)
        self._record_inference(
            {
                "kind": "local",
                "module": self.module_name,
                "name": f"{self.function}.{target}",
                "type": _show(opt),
                "proof": (
                    f"{target} is None first and every later binding proves "
                    f"{_show(state.proven)}, so the local widens to {_show(opt)}"
                ),
            }
        )
        return opt

    def _widen_scan_body(self, body: list[ast.stmt], state: _WidenScan) -> None:
        """Walk the body for the widening proof, in source order.

        The walk mirrors the real body pass: the plain assignments and the
        tuple unpacks bind the names the later values read, the `for`
        targets bind the iterable's element, and an `if`/`elif` branch
        narrows the optionals its test proves. A binding of the target
        itself is read under that context, and every one of them must
        lower to the same type.

        The narrowing rides `opt_unwrap`, the same table the real read
        consults (`_expr` reads a narrowed name as its `_val`), so the
        peek of a narrowed name answers the narrowed type.
        """
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(stmt, ast.Assign):
                self._widen_bind_assign(stmt, state)
                continue
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                name = stmt.target.id
                if name not in self.locals:
                    typ = None
                    if stmt.value is not None:
                        typ = self._infer_type_known(stmt.value) or self._infer_type_of(stmt.value)
                    if typ is not None and _type_kind(typ) not in {"none", "func"}:
                        tset(self.locals, name, typ)
                continue
            if isinstance(stmt, ast.For):
                if isinstance(stmt.target, ast.Name):
                    elem = self._yield_elem_of_iter(stmt.iter)
                    if elem is not None and stmt.target.id not in self.locals:
                        self.locals[stmt.target.id] = elem
                self._widen_scan_body(stmt.body, state)
                self._widen_scan_body(stmt.orelse, state)
                continue
            if isinstance(stmt, ast.While):
                self._widen_scan_body(stmt.body, state)
                self._widen_scan_body(stmt.orelse, state)
                continue
            if isinstance(stmt, ast.If):
                self._widen_scan_if(stmt, state)
                continue
            if isinstance(stmt, ast.With):
                for entry in stmt.items:
                    if isinstance(entry.optional_vars, ast.Name):
                        opened = self._infer_type_known(entry.context_expr) or self._infer_type_of(entry.context_expr)
                        if opened is not None and _maybe_type_kind(opened) == "class":
                            self.locals[entry.optional_vars.id] = opened
                self._widen_scan_body(stmt.body, state)
                continue
            if isinstance(stmt, (ast.Try, ast.TryStar)):
                self._widen_scan_body(stmt.body, state)
                for handler in stmt.handlers:
                    self._widen_scan_body(handler.body, state)
                self._widen_scan_body(stmt.orelse, state)
                self._widen_scan_body(stmt.finalbody, state)
                continue

    def _widen_scan_if(self, stmt: ast.If, state: _WidenScan) -> None:
        """Scan an `if`/`elif` chain, narrowing each branch.

        The branch a test proves carries the narrowed names: `elif name is
        not None and data is None:` binds `section = name` under the
        narrowing, so the value reads as the `str` the test proved, not
        as the `str | None` the unpack bound. The narrowing rides the
        same `opt_unwrap` table the real read consults.
        """
        when_true, when_false = self._narrow_names(stmt.test)
        saved = dict(self.opt_unwrap)
        for name in when_true:
            opt = self._narrow_opt_type(name)
            if opt is not None:
                tset(self.opt_unwrap, name, opt)
        self._widen_scan_body(stmt.body, state)
        self.opt_unwrap = saved
        for name in when_false:
            opt = self._narrow_opt_type(name)
            if opt is not None:
                tset(self.opt_unwrap, name, opt)
        self._widen_scan_body(stmt.orelse, state)
        self.opt_unwrap = saved

    def _widen_bind_assign(self, stmt: ast.Assign, state: _WidenScan) -> None:
        """Bind one assignment's names, and read the target's own binding."""
        if len(stmt.targets) != 1:
            return
        tgt = stmt.targets[0]
        if isinstance(tgt, ast.Tuple) and all(isinstance(elt, ast.Name) for elt in tgt.elts):
            self._widen_bind_unpack(stmt)
            return
        if not isinstance(tgt, ast.Name):
            return
        name = tgt.id
        if name == state.target:
            typ = self._infer_accumulated_type(stmt) or self._infer_type_of(stmt.value)
            state.binds.append(stmt)
            if typ is None or _type_kind(typ) in {"none", "func"} or _has_typevar(typ):
                # A binding the peek cannot lower says nothing: the proof
                # needs every later binding to agree.
                state.proven = None
                return
            if state.proven is None:
                state.proven = typ
            elif not types_equal(state.proven, typ):
                state.proven = None
            return
        if name in self.locals:
            return
        typ = (
            self._infer_accumulated_type(stmt) or self._infer_type_known(stmt.value) or self._infer_type_of(stmt.value)
        )
        if typ is not None and _type_kind(typ) not in {"none", "func"}:
            tset(self.locals, name, typ)

    def _widen_bind_unpack(self, stmt: ast.Assign) -> None:
        """Bind the names of a tuple unpack, for the widening peek.

        `name, data = _parseline(...)` binds each name the field's type.
        A tuple class decodes through its field list, a list RHS gives
        every name the element type (the real unpack length-checks at run
        time, so the binding is as proven as the unpack itself). A shape
        the peek cannot decode leaves the names out.
        """
        value_type = self._infer_type_known(stmt.value) or self._infer_type_of(stmt.value)
        fields = self._tuple_fields_of(value_type)
        if fields is None and isinstance(value_type, dict) and _maybe_type_kind(value_type) == "list":
            if not tget(value_type, "set"):
                fields = [tacc(value_type, "elem")] * len(stmt.targets[0].elts)
        if fields is None:
            return
        for elt, field in zip(stmt.targets[0].elts, fields, strict=True):
            if elt.id not in self.locals:
                self.locals[elt.id] = field

    def _infer_fence(self, node: ast.AST, target: str) -> NoReturn:
        """The refusal fence, byte-identical to the pre-inference message.

        The rule and the hint stay where the reader looks them up: the
        `param-inference` / `local-inference` / `return-inference` families
        carry the refactor hint, and `pyscriptc explain PS1001` the rule.
        Ambiguity (a bare `None`, a lambda, an empty display, a call that
        does not lower) is a fence, never a guess.
        """
        self.fail(node, "PS1001", f"{target} needs an annotation before use")


class _WidenScan:
    """The state the widening scan carries through the body walk.

    `binds` holds the target's own assignments in source order, `proven`
    the one type every later binding agrees on (None when they disagree
    or when one of them did not lower).
    """

    def __init__(self, target: str) -> None:
        self.target = target
        self.binds: list[ast.Assign] = []
        self.proven: dict[str, Any] | None = None
