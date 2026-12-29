"""Nested definitions, lambdas and callable values (R13/R22 pack 1).

A callable value is an opaque cell holding an implementation entry point and
an environment pointer; the env stores pointers into the parent's stack
slots, so `nonlocal` writes and transitive captures share one cell.
"""

import ast
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.coro import _lift_nested
from pyscriptc.errors import span_of
from pyscriptc.ir import types_equal
from pyscriptc.lower._core import Fence, _assign, _has_typevar, _mk_span, _mk_type, _name
from pyscriptc.lower._stmt import _always_returns
from pyscriptc.tacc import tacc, tget, thas, tset
from pyscriptc.tirserde import dict_to_node


def _pass_stmt(span: dict[str, Any]) -> dict[str, Any]:
    """The pass statement one dict-IR pass spells."""

    return dict_to_node({"kind": "pass", "span": span})


def _func_type(param_types: list[dict[str, Any]], ret: dict[str, Any]) -> dict[str, Any]:
    """The func type dict one parameter/return pair spells."""

    return _ir.t_func([_mk_type(param) for param in param_types], _mk_type(ret))


def _env_item(entry: dict[str, Any]) -> _ir.EnvItem:
    """The EnvItem record one dict-IR env entry spells."""

    if thas(entry, "init"):
        return _ir.EnvItem(dict_to_node(tacc(entry, "init")), _mk_type(tacc(entry, "type")), "")
    return _ir.EnvItem(None, _mk_type(tacc(entry, "type")), tacc(entry, "name"))


def _closure_node(
    name: str,
    env: list[dict[str, Any]],
    ftype: dict[str, Any],
    span: dict[str, Any],
    stub: _ir.Stub | None = None,
) -> _ir.IrNode:
    """The typed closure node one dict-IR closure spells."""

    return _ir.closure(name, [_env_item(item) for item in env], _mk_type(ftype), _mk_span(span), stub)


# Lowerer fields swapped for the duration of one nested body's lowering.
_FN_STATE = (
    "locals",
    "captures",
    "function",
    "fn_globals",
    "fn_nonlocals",
    "fn_body",
    "frozen_names",
    "dead_names",
    "exc_stack",
    "prelude",
    "break_flag",
    "continue_flag",
    "broke_flag",
    "bindings",
    "type_aliases",
    "declared",
    "boxed_names",
    # boxed:begin
    # The island handle bookkeeping is per function scope (issue #702): the
    # module and class handle caches must not answer for the parent frame,
    # and a nested scope owns and frees its own handles instead of joining
    # the parent's scope-exit free list.
    "island_modules",
    "island_class_handles",
    "handle_locals",
    "consumed_handles",
    "returned_handles",
    "borrowed_handles",
    # boxed:end
)


class ClosuresMixin:
    def _nested_def(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, span: dict[str, Any]) -> list[dict[str, Any]]:
        if isinstance(fn, ast.AsyncFunctionDef):
            self.fail(fn, "PS2002", "async functions are not lowered")
        lifted = _lift_nested(fn, "")
        if lifted is not None:
            return self._nested_generator_def(fn, span)
        params, ret = self._signature(fn, None, "static")
        if _has_typevar(ret) or any(_has_typevar(tacc(param, "type")) for param in params):
            # A nested generic def has no call-site monomorphization pass:
            # lowering it once would carry the placeholder into IR validation
            # (PS0001), while CPython simply closes over the generic function
            # object. Under the fallback plane the enclosing definition joins
            # the island floor; strict compilation keeps the honest concrete-
            # type fence here instead of emitting a partial native closure.
            self.fail(fn, "PS1001", f"nested function {fn.name} needs concrete parameter and return types")
        ftype = _func_type([tacc(param, "type") for param in params], ret)
        # Bind the name before building the env so the def can capture itself
        # (self-recursion reads its own stack slot through the env pointer).
        self.locals[fn.name] = ftype
        self.local_sigs[id(ftype)] = (ftype, params)
        built = self._build_callable(fn.name, params, ret, fn.body, fn)
        if built is None:
            return [_pass_stmt(span)]
        name, env, _ = built
        stmts = [_assign(fn.name, _closure_node(name, env, ftype, span), span)]
        stmts.extend(self._decorators(fn, span))
        return stmts

    def _nested_generator_def(
        self, fn: ast.FunctionDef | ast.AsyncFunctionDef, span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """The G3b lift: a nested generator def binds as a callable value.

        `_coro_plan_lifted` registered the frame class and the plan (keyed
        `outer.inner`); this lowers the nested body as a closure the
        existing env machinery carries: the captured names ride the env
        (`_build_callable`'s free-name scan sees them, and every captured
        local becomes heap storage), the body returns None (the frame
        carries the values, the same body shape a generator method
        lowers), and the pass's lifted wrapper (`_wrapper` for the plan,
        rekeyed to the closure's own name) allocates the frame, stores the
        env entries and every parameter into it and returns it. The
        callable's type is params -> the frame (a generator frame iterates
        through its own `__iter__`/`__next__`).
        """
        owner = self.function or ""
        key = f"{owner}.{fn.name}"
        plan = self._coro_plans().get(key)
        if plan is None:
            self.fail(fn, "PS2002", "a nested generator def is not lowered yet")
        # The body lowers under the closure's own name (the plan's key stays
        # `outer.inner`); the active plan makes every yield in the body plan
        # through the frame (`_coro_current` matches on the plan's function).
        frame_t: dict[str, Any] = {"kind": "class", "name": plan.frame}
        ftype = _func_type([tacc(param, "type") for param in plan.params], frame_t)
        self.locals[fn.name] = ftype
        self.local_sigs[id(ftype)] = (ftype, plan.params)
        saved_active = tget(self.__dict__, "_coro_active")
        tset(self.__dict__, "_coro_active", plan)
        try:
            built = self._build_callable(fn.name, plan.params, {"kind": "none"}, fn.body, fn)
        finally:
            if saved_active is None:
                self.__dict__.pop("_coro_active", None)
            else:
                tset(self.__dict__, "_coro_active", saved_active)
        if built is None:
            return [_pass_stmt(span)]
        name, env, _ = built
        plan.ir_name = name
        return [_assign(fn.name, _closure_node(name, env, ftype, span), span)]

    def _decorators(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, span: dict[str, Any]) -> list[dict[str, Any]]:
        """`@dec` on a nested def rewrites the just-bound name to `name =
        dec(name)`; the local's type updates to the decorator's return."""
        if not fn.decorator_list:
            return []
        stmts: list[dict[str, Any]] = []
        for dec in reversed(fn.decorator_list):
            if self._shadow_deco_name(dec) is not None:
                # The shadow module's decorators are the identity (issue
                # #1306): the nested def keeps its own type and no wrap runs.
                continue
            value = self._apply_decorator(dec, _name(fn.name, self.locals[fn.name], span), span)
            self.locals[fn.name] = tacc(value, "type")
            stmts.append(_assign(fn.name, value, span))
        return stmts

    def _is_wraps_erasure(self, dec: ast.expr) -> bool:
        """`functools.wraps(fn)` as a decorator expression, or False.

        What wraps copies - `__name__`, `__doc__`, the module and the
        `__wrapped__` link - is invisible in the subset: reading
        `fn.__name__` fences PS2001, so no compiled program can observe
        the copy. The wrap is the identity here and erases with no
        divergence, the way the shadow module's own decorators do.
        """
        if not isinstance(dec, ast.Call) or dec.keywords:
            return False
        func = dec.func
        if isinstance(func, ast.Name):
            binding = self.bindings.get(func.id)
            return (
                binding is not None
                and getattr(binding, "module", None) == "functools"
                and getattr(binding, "attr", None) == "wraps"
            )
        if isinstance(func, ast.Attribute):
            if func.attr != "wraps":
                return False
            resolved = self._resolve_module(func)
            if resolved is not None:
                return resolved[1] == "functools" and resolved[2] == "wraps"
            return isinstance(func.value, ast.Name) and func.value.id == "functools"
        return False

    def _apply_decorator(self, dec: ast.expr, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """`dec(value)` as a callable-value call; the result must stay callable."""
        if self._is_wraps_erasure(dec):
            return value
        dec_expr: dict[str, Any] | None = None
        try:
            dec_expr = self._expr(dec)
        except Fence:
            pass
        if dec_expr is None or tget(tacc(dec_expr, "type"), "kind") != "func":
            # A decorator expression the pass cannot type as a lowered func (a
            # class instance with `__call__`, an island value, an untyped name)
            # carries no `params` key: name the fence instead of reading one
            # the type does not have (issue #626).
            self.fail(
                dec,
                "PS2006",
                f"decorator {ast.unparse(dec)} is not a lowered callable",
            )
        params = tacc(tacc(dec_expr, "type"), "params")
        result: dict[str, Any] = tacc(tacc(dec_expr, "type"), "return")
        if len(params) != 1 or tacc(tacc(tacc(dec_expr, "type"), "return"), "kind") != "func":
            self.fail(dec, "PS2002", "user decorators are not lowered")
        if not types_equal(params[0], tacc(value, "type")):
            # G3b (issue #442): a pass-through decorator's parameter spells
            # the iterator annotation (`Callable[[int], Iterator[int]]`),
            # while the value it wraps is the generator's frame-returning
            # closure. The frame narrows to the annotation the same way a
            # direct call argument does (`_narrows_to_generator`), so the
            # wrap type-checks — and the wrap result keeps the truthful
            # frame-returning callable type: a pass-through decorator hands
            # the same callable back, and a `for` over a call to the bound
            # name dispatches on the frame's real `__iter__`/`__next__`.
            param_t = params[0]
            value_t = tacc(value, "type")
            same_params = (
                isinstance(tget(param_t, "params"), list)
                and isinstance(tget(value_t, "params"), list)
                and len(tacc(param_t, "params")) == len(tacc(value_t, "params"))
                and all(
                    types_equal(a, b) for a, b in zip(tacc(param_t, "params"), tacc(value_t, "params"), strict=True)
                )
            )
            if not (
                tget(param_t, "kind") == "func"
                and tget(value_t, "kind") == "func"
                and same_params
                and self._narrows_to_generator(tget(param_t, "return", {}), tget(value_t, "return", {}))
            ):
                self.fail(dec, "PS2002", "user decorators are not lowered")
            result = value_t
        return _ir.call(
            _ir.value_callee(dict_to_node(dec_expr)),
            [dict_to_node(value)],
            _mk_type(result),
            _mk_span(span),
            "",
            "",
            -1,
        )

    def _partial_callable(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`functools.partial(f, a, ...)`: a callable cell whose env holds the
        bound arguments and the target pair; a synthesized env-first stub
        prepends them at each call. Any failure falls back to the standing
        `functools.partial is not lowered` fence."""
        try:
            return self._partial_callable_inner(node, span)
        except Fence:
            self.fail(node, "PS2001", "functools.partial is not lowered")

    def _partial_callable_inner(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        if node.keywords:
            self.fail(node, "PS2001", "functools.partial is not lowered")
        if not node.args:
            self.fail(node, "PS2001", "functools.partial is not lowered")
        target = self._expr(node.args[0])
        ftype = tacc(target, "type")
        if tacc(ftype, "kind") != "func":
            self.fail(node, "PS2001", "functools.partial is not lowered")
        bound = list(node.args[1:])
        if len(bound) > len(tacc(ftype, "params")):
            self.fail(node, "PS2001", "functools.partial is not lowered")
        env: list[dict[str, Any]] = []
        for index, arg in enumerate(bound):
            expect = tacc(tacc(ftype, "params"), index)
            value = self._expr(arg, expect)
            self._expect(arg, tacc(value, "type"), expect, f"functools.partial argument {index + 2}")
            env.append({"init": value, "type": expect})
        env.append({"init": target, "type": ftype})
        result = _func_type(tacc(ftype, "params")[len(bound) :], tacc(ftype, "return"))
        typed_env = [_env_item(item) for item in env]
        return _closure_node(
            "pa.partial",
            env,
            result,
            span,
            _ir.Stub(
                [item.type for item in typed_env[:-1]],
                [_mk_type(param) for param in tacc(result, "params")],
                _mk_type(tacc(result, "return")),
            ),
        )

    def _callable_name_type(self, name: str) -> dict[str, Any] | None:
        """The func type a bare name carries, from any scope, else None."""
        if name in self.sigs and name not in self.generic_fns:
            params, ret = self.sigs[name]
            return _func_type([tacc(param, "type") for param in params], ret)
        ftype = self.locals.get(name, self.captures.get(name))
        if ftype is not None and tacc(ftype, "kind") == "func":
            return ftype
        slot = self.global_slots.get(name)
        if slot is not None and tget(slot, "active") and tacc(tacc(slot, "type"), "kind") == "func":
            return tacc(slot, "type")
        return None

    def _nonlocal(self, stmt: ast.Nonlocal, span: dict[str, Any]) -> list[dict[str, Any]]:
        for name in stmt.names:
            if name not in self.captures:
                self.fail(stmt, "PS2002", f"nonlocal {name} has no enclosing binding")
        return [_pass_stmt(span)]

    def _lambda(self, node: ast.Lambda, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        """`f: Callable[[int], int] = lambda x: x + 1`. Parameter types come from
        the annotation; the body is a single return."""
        if expect is None or tacc(expect, "kind") != "func":
            self.fail(node, "PS1001", "a lambda needs a Callable[[args], ret] annotation")
        args = node.args
        if args.vararg or args.kwarg or args.kwonlyargs or args.defaults or args.posonlyargs:
            self.fail(node, "PS2002", "lambda arguments beyond plain parameters are not lowered")
        if len(args.args) != len(tacc(expect, "params")):
            self.fail(node, "PS1003", "the lambda does not match its Callable annotation")
        params = [{"name": arg.arg, "type": typ} for arg, typ in zip(args.args, tacc(expect, "params"), strict=True)]
        ret_stmt = ast.Return(value=node.body)
        ast.copy_location(ret_stmt, node.body)
        built = self._build_callable("lam", params, tacc(expect, "return"), [ret_stmt], node)
        if built is None:
            self.fail(node, "PS2002", "the lambda body is not lowered")
        name, env, _ = built
        return _closure_node(name, env, expect, span)

    def _future_capture_type(self, name: str) -> dict[str, Any] | None:
        """The type of a local the enclosing body binds after this def."""
        found: dict[str, Any] | None = None
        conflict = False

        def note(typ: dict[str, Any] | None) -> None:
            nonlocal found, conflict
            if typ is None or tget(typ, "kind") in {"none", "any"}:
                return
            if found is None:
                found = typ
            elif not types_equal(found, typ):
                conflict = True

        stack = list(reversed(self.fn_body))
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            stack.extend(reversed(list(ast.iter_child_nodes(node))))
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
                try:
                    note(self._annotation(node.annotation))
                except Fence:
                    pass
            elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == name for target in node.targets
            ):
                note(self._infer_type_of(node.value))
            elif isinstance(node, ast.For) and isinstance(node.target, ast.Name) and node.target.id == name:
                iter_typ = self._infer_type_of(node.iter)
                if iter_typ is not None:
                    kind = tget(iter_typ, "kind")
                    if kind in {"list", "set"}:
                        note(tget(iter_typ, "elem"))
                    elif kind == "dict":
                        note(tget(iter_typ, "key"))
                    elif kind == "class":
                        fields = self._tuple_fields_of(iter_typ)
                        if fields and all(types_equal(fields[0], field) for field in fields):
                            note(fields[0])
                    elif kind == "str":
                        note({"kind": "str"})
                    elif kind == "bytes":
                        note({"kind": "int"})
        return None if conflict else found

    def _build_callable(
        self,
        name: str,
        params: list[dict[str, Any]],
        ret: dict[str, Any],
        body: list[ast.stmt],
        fn: ast.AST,
    ) -> tuple[str, list[dict[str, Any]], dict[str, Any]] | None:
        """Lower one nested body into an env-first IR function.

        Captures are the free names the subtree needs from enclosing scopes
        (including names a deeper `nonlocal` resolves through this frame). Each
        env entry binds a parent stack slot by pointer. Returns None when the
        body already collected fences, like a fenced top-level function.
        """
        qname = self._nested_name(name)
        env: list[dict[str, Any]] = []
        for free in self._free_names(body):
            typ = self.locals.get(free, self.captures.get(free))
            if typ is None:
                typ = self._future_capture_type(free)
            if typ is not None:
                env.append({"name": free, "type": typ})
                if free in self.locals or free not in self.captures:
                    # The env stores a pointer to this local, so a cell handed
                    # to a closure that outlives the frame must be heap
                    # storage, not an alloca. A forward local is boxed before
                    # its assignment statement binds the name.
                    self.boxed_names.add(free)
        ftype = _func_type([tacc(param, "type") for param in params], ret)
        saved = {field: getattr(self, field) for field in _FN_STATE}
        self.locals = {tacc(param, "name"): tacc(param, "type") for param in params}
        self.captures = {tacc(item, "name"): tacc(item, "type") for item in env}
        self.function = qname
        self.fn_globals = self._globals_for(list(body))
        # Nonlocal may sit inside an if/while; nested defs keep their own set.
        self.fn_nonlocals = set()
        stack: list[ast.AST] = list(body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(node, ast.Nonlocal):
                self.fn_nonlocals.update(node.names)
            else:
                stack.extend(ast.iter_child_nodes(node))
        self.fn_body = list(body)
        self.frozen_names = set()
        self.dead_names = set()
        self.exc_stack = []
        self.prelude = []
        self.break_flag = None
        self.continue_flag = None
        self.broke_flag = None
        self.bindings = dict(self.bindings)
        self.type_aliases = dict(self.type_aliases)
        self.declared = set(self.declared)
        # boxed:begin
        # A nested scope owns nothing (issue #224, the same rule the
        # top-level passes apply): its handles start owned-by-nobody and
        # its borrowed set is empty because no parameter is a handle yet.
        self.island_modules = {}
        self.island_class_handles = {}
        self.handle_locals = {}
        self.consumed_handles = set()
        self.returned_handles = set()
        self.borrowed_handles = set()
        # boxed:end
        tset(self.sigs, qname, (params, ret))
        mark = len(self.caught)
        try:
            lowered = self._body(list(body))
            # boxed:begin
            # The nested scope owns the island handles it bound (issue #702):
            # they free at its own scope exit, like any other function scope
            # (issue #553). The parent's scope-exit free list never sees them.
            if len(self.caught) == mark:
                lowered = self._scope_exit_frees(lowered, span_of(fn, self.filename))
            # boxed:end
            if len(self.caught) == mark and tacc(ret, "kind") != "none" and not _always_returns(lowered):
                self.fail(fn, "PS1004", f"{name} can fall off the end and return None")
            if len(self.caught) == mark:
                record = {
                    "name": qname,
                    "env": env,
                    "params": params,
                    "returnType": ret,
                    "locals": [{"name": n, "type": t} for n, t in self.locals.items()],
                    "body": lowered,
                    "span": span_of(fn, self.filename),
                }
                if self.boxed_names:
                    tset(record, "boxed", sorted(self.boxed_names))
                self.nested_fns.append(record)
        except Fence as exc:
            self.caught.append(exc)
        finally:
            for field, value in saved.items():
                setattr(self, field, value)
        return (qname, env, ftype) if len(self.caught) == mark else None

    def _nested_name(self, name: str) -> str:
        base = f"{self.function}.{name}"
        qname = base
        while qname in self.sigs:
            self.nested_n += 1
            qname = f"{base}_{self.nested_n}"
        return qname

    def _free_names(self, body: list[ast.stmt]) -> list[str]:
        """Names a nested body's whole subtree needs from enclosing scopes.

        Loads minus names bound inside, plus `nonlocal` declarations and the
        propagated needs of deeper nested defs (which re-export through this
        frame). In first-use order so env layout is stable.
        """
        need: dict[str, None] = {}
        own: set[str] = set()
        globs: set[str] = set()
        nonlocals: set[str] = set()
        subs: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        stack: list[ast.AST] = list(body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                own.add(node.name)
                subs.append(node)
                continue
            if isinstance(node, ast.Global):
                globs.update(node.names)
                continue
            if isinstance(node, ast.Nonlocal):
                nonlocals.update(node.names)
                continue
            if isinstance(node, ast.Lambda):
                args = node.args
                bound = {arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
                bound.update(arg.arg for arg in (args.vararg, args.kwarg) if arg)
                for ref in ast.walk(node.body):
                    if isinstance(ref, ast.Name) and isinstance(ref.ctx, ast.Load) and ref.id not in bound:
                        need.setdefault(ref.id)
                continue
            if isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Load):
                    need.setdefault(node.id)
                else:
                    own.add(node.id)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                own.add(node.name)
            stack.extend(reversed(list(ast.iter_child_nodes(node))))
        # `nonlocal`/`global` stores do not bind here; their names stay free.
        own -= nonlocals | globs
        for name in nonlocals:
            need.setdefault(name)
        for sub in subs:
            for free in self._free_names(sub.body):
                if free not in own and free not in globs:
                    need.setdefault(free)
        return [name for name in need if name not in own and name not in globs]
