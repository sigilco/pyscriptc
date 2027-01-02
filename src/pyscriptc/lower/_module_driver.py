"""The module driver, split verbatim from `lower.__init__`.

`ModuleDriverMixin` holds `Lowerer.module`, the root pass that lowers a whole
module: the depth guard, the entry split, the class and function collection
passes, the boxed plane decision and the module record. `Lowerer` composes it,
so the driver stays reachable as `self.module(tree)`. Every body below is the
code that lived in `lower.__init__`, unchanged.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.errors import span_of
from pyscriptc.ffitypes import is_handle_type
from pyscriptc.ir import IR_VERSION, SUBSET, cpython_version
from pyscriptc.lower._core import Fence, _has_typevar, _type_kind
from pyscriptc.lower._stmt import _always_returns
from pyscriptc.tacc import tacc, tget, thas, tset

# Issue #587: the deepest AST nesting the recursive lowering passes handle.
# Measured against the interpreter's own recursion limit: a chain around 250
# levels already grazes it, so the fence fires well before the crash while
# leaving every realistic program native. CPython 3.14's parser only bounds
# parenthesis nesting, not attribute or operator chains, so a source that
# parses can still be too deep to lower.
MAX_LOWER_DEPTH = 200


def _ast_depth(tree: ast.AST) -> int:
    """The maximum AST depth (edges from the root), iteratively.

    Iterative on purpose: `ast.walk`-style recursion on a pathological tree
    is exactly what this guard exists to fence.
    """
    deepest = 0
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > deepest:
            deepest = depth
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return deepest


def _deepest_node(tree: ast.AST) -> ast.AST:
    """The first node at the maximum depth: the fence span points there."""
    best: ast.AST = tree
    best_depth = 0
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        # `ast.Load()` and its siblings are shared singletons: an earlier
        # lowering can stamp a `lineno` on them, so a span taken from one
        # would depend on test order. Only positioned nodes are candidates.
        if depth > best_depth and not isinstance(node, ast.expr_context):
            best, best_depth = node, depth
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return best


class ModuleDriverMixin:
    def _type_tree_has_typevar(self, typ: dict[str, Any]) -> bool:
        """Whether the type tree mentions a TypeVar anywhere.

        A generic callee's annotated return is the TypeVar itself, not the
        instantiation: `make(5)` answers an int but the annotation says T,
        so a field typed from the annotation carries a type variable no
        value ever has (issue #1925). The monomorphizing instantiation is
        call-site knowledge the scan-time table cannot see, so the honest
        answer is no derivation.
        """
        if tget(typ, "kind") == "typevar":
            return True
        for key in ("elem", "key", "value", "send", "return"):
            inner = tget(typ, key)
            if (
                inner is not None
                and not isinstance(inner, (str, int, bool, list))
                and self._type_tree_has_typevar(inner)
            ):
                return True
        for key in ("params", "args", "fields"):
            inner_list = tget(typ, key)
            if isinstance(inner_list, list):
                for item in inner_list:
                    if item is not None and not isinstance(item, (str, int, bool, list)):
                        nested = tget(item, "type") if thas(item, "type") else item
                        if (
                            nested is not None
                            and not isinstance(nested, (str, int, bool, list))
                            and self._type_tree_has_typevar(nested)
                        ):
                            return True
        return False

    def module(self, tree: ast.Module) -> dict[str, Any]:
        # Issue #587: a deeply nested AST overflows the lowerer's recursive
        # descent with an uncaught RecursionError. CPython's parser still
        # accepts these programs (its own nesting guard only counts
        # parentheses), so the guard lives here: past the depth the
        # recursive passes can handle, the module fences with the fit
        # diagnostic instead of crashing the compiler.
        if (depth := _ast_depth(tree)) > MAX_LOWER_DEPTH:
            fence = Fence(
                "PS3002",
                f"nesting is deeper than the lowerer handles: {depth} AST levels (over {MAX_LOWER_DEPTH})",
                span_of(_deepest_node(tree), self.filename),
                None,
            )
            return {
                "irVersion": IR_VERSION,
                "subset": SUBSET,
                "cpython": cpython_version(),
                "sourceFile": self.filename,
                "entry": None,
                "functions": [],
                "classes": [],
                "fences": [fence.as_dict()],
            }
        # The compat-module names bind before the desugar drops their
        # imports: the scan reads the tree the user wrote.
        from pyscriptc.lower._parse import scan_compat_imports

        self.parse_names, _compat_drops = scan_compat_imports(tree)
        try:
            tree = self._desugar(tree)
        except Fence as exc:
            # Desugar-time fences (the serve() intrinsic's spelling rules)
            # surface through the same record shape as the depth guard.
            return {
                "irVersion": IR_VERSION,
                "subset": SUBSET,
                "cpython": cpython_version(),
                "sourceFile": self.filename,
                "entry": None,
                "functions": [],
                "classes": [],
                "fences": [exc.as_dict()],
            }
        # The G3b owner tags: a nested generator def plans in the enclosing
        # module's scope (`_coro_plan_lifted`) when no class body owns it;
        # the tags ride attributes and every consumer is the coro pass.
        from pyscriptc.coro import _tag_owners

        _tag_owners(tree)
        fences: list[Fence] = []
        functions: list[ast.FunctionDef] = []
        class_nodes: list[ast.ClassDef] = []
        # boxed:begin
        # Issue #1307: the `@island` marker is read once, from the same
        # tree every pass sees, before the desugar's decorator strips: the
        # per-definition route (functions in `_boxed_resolve`, classes in
        # the collect loop below, module functions in the deferred pass)
        # and the `assess` plane map read this one list.
        from pyscriptc.boxed import island_marked_definitions, island_marker_spellings

        self._island_marked = set(island_marked_definitions(tree))
        self._island_marked_spellings = island_marker_spellings(tree)
        # boxed:end
        # Issue #1309: the `@specialize` marker is read from the same tree,
        # beside the `@island` marker. The generic-check pass after the
        # signature pass fences a marked definition the assertion does not
        # hold for, and the report builder reads the marked nodes for the
        # definition lines.
        from pyscriptc.boxed import specialize_marked_definitions, specialize_marked_nodes, specialize_marker_spellings

        self._specialize_marked = set(specialize_marked_definitions(tree))
        self._specialize_marked_spellings = specialize_marker_spellings(tree)
        self._specialize_marked_nodes = specialize_marked_nodes(tree)
        live = self._live_statements(list(tree.body), fences)
        # The module-level accumulated-type scan reads this window: an
        # unannotated `CACHE = {}` at module scope types from the item
        # writes the module's functions make, the same scan a function-local
        # empty display gets from its own body.
        self._module_stmts = list(live)
        # The import pass may have installed slots imported from other
        # modules (a cross-module global read). The scan of the module's own
        # `global` declarations does not know them, so they are kept: the
        # scan replaces the table, and the imported entries survive it.
        imported_slots = {k: v for k, v in self.global_slots.items() if tget(v, "foreign_key")}
        self.global_slots = self._scan_global_slots(live)
        self.global_slots.update(imported_slots)
        # `_split_entry` computes `_script_line` from the same statements
        # and runs the call-assign scan right after, so the `call` slot
        # markers are in place before the assigns bind.
        entry_stmts = self._split_entry(live, functions, class_nodes, fences)
        # boxed:end
        entry_fn = self._entry_function(entry_stmts, functions)
        entry_name = entry_fn[0].name if entry_fn else None
        self.entry_fn_name = entry_name
        functions.extend(entry_fn)
        # boxed:end
        self._install_synthetics(class_nodes, fences)
        imported = {name for name, info in self.classes.items() if tget(info, "imported")}
        imported.update(self.class_aliases)
        self.known_classes = {node.name for node in class_nodes}
        self.known_classes.update(name for name, info in self.classes.items() if tget(info, "synthetic"))
        self.known_classes.update(imported)
        self._scan_global_aliases(functions)
        # The scan-time return-type table (issue #1925): class scanning runs
        # before the signature pass, so a constructor seeding a field from a
        # call (`self.x = make()`) cannot consult `sigs`. The annotation is
        # syntactic, though, and in the compile-native subset the return
        # annotation is checked - so the declared answer is the field's type,
        # visible here ahead of both passes. A return annotation that does
        # not resolve this early (a forward reference, a fenced shape) drops
        # out and the field keeps its deferred typing, the same rule the
        # scan-time constructor derivation follows (#1980).
        for fn in functions:
            if isinstance(fn, ast.FunctionDef) and any(
                isinstance(inner, (ast.Yield, ast.YieldFrom)) for inner in ast.walk(fn)
            ):
                # A module-level generator's value is its frame: the class
                # scan seeds a field written `self.x = make()` with the frame
                # type directly (issue #1925). The frame class itself only
                # exists after the coro transform, but its name is fixed by
                # the transform's spelling, and every consumer of the field
                # type resolves the class after the transform has run.
                self.fn_gen_frames[fn.name] = f"gen.{fn.name}"
        for fn in functions:
            if fn.returns is None or fn.name in self.fn_return_types:
                continue
            if isinstance(fn, ast.AsyncFunctionDef) or any(
                isinstance(inner, (ast.Yield, ast.YieldFrom)) for inner in ast.walk(fn)
            ):
                # A generator or coroutine's runtime answer is the frame,
                # not the annotation's static shape: the annotation of
                # `Generator[T, S, R]` resolves to the synthetic iterator
                # class while the value is the coro frame's own layout, and
                # a field typed from the annotation misreads the value's
                # slots (a write-through segfault in the probe). The frame
                # type only exists after the coro transform, so the honest
                # scan-time answer is no derivation - the field keeps its
                # deferred typing until the frame shape is representable.
                continue
            try:
                ret = self._annotation(fn.returns)
            except Fence:
                continue
            if (
                (ret is not None and not isinstance(ret, (str, int, bool, list)))
                and tget(ret, "kind")
                and not self._type_tree_has_typevar(ret)
            ):
                self.fn_return_types[fn.name] = ret
        for node in class_nodes:
            self.function = node.name
            self.caught = []
            # boxed:begin
            # Issue #628: a class whose definition fences (a decorator, class
            # keywords, a class-body statement) is planned for the island, and
            # its fences drop with it: the island seed defines the class in
            # CPython, exactly like an island function.
            if self.fallback_definitions:
                # Issue #1307: an `@island`-marked class rides the island on
                # purpose, per definition, before any fence check runs.
                if node.name in self._island_marked:
                    self._boxed_island_class(node)
                    self._boxed_demoted_by.setdefault(f"class {node.name}", "marked @island")
                    self._island_marker_note(node.name)
                    continue
                class_fences: list[Fence] = []
                try:
                    self._collect_class(node)
                except Fence as exc:
                    class_fences.append(exc)
                class_fences.extend(self.caught)
                if class_fences:
                    self._boxed_island_class(node)
                else:
                    fences.extend(class_fences)
                continue
            # boxed:end
            try:
                self._collect_class(node)
            except Fence as exc:
                fences.append(exc)
            fences.extend(self.caught)
        # An enum with no member is a base another enum extends (issue
        # #1314); when nothing extends it, the enum has no member and the
        # `an enum needs a member` fence stands.
        for node in class_nodes:
            info = self.classes.get(node.name)
            if info is None or not tget(info, "enum") or tget(info, "members"):
                continue
            if node.name in self.enum_subclasses:
                continue
            fences.append(Fence("PS2002", "an enum needs a member", span_of(node, self.filename), node.name))
        for fn in functions:
            self.function = fn.name
            if fn.name in self.declared:
                fences.append(Fence("PS2002", f"{fn.name} is already bound", span_of(fn, self.filename), fn.name))
                continue
            try:
                kind = "static" if self._is_module_staticmethod(fn) else "method"
                # G3b: the nested generator defs plan in the enclosing
                # module's scope before the body lowers (the plan table is
                # the signature pass's output); a failure here is the
                # nested def's own fence, not the owner's.
                for stmt in fn.body:
                    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        try:
                            self._coro_plan_lifted(stmt)
                        except Fence:
                            pass
                self.sigs[fn.name] = self._coro_signature(fn) or self._signature(fn, None, kind)
            except Fence as exc:
                fences.append(exc)
                # boxed:begin
                # The signature itself fenced (an unannotated parameter or
                # return, issue #612): under the fallback tier this plans
                # the definition for the island, and the planner drops the
                # fence with the definition.
                if self.fallback_definitions:
                    self._boxed_island.add(fn.name)
                # boxed:end
            else:
                params, ret = self.sigs[fn.name]
                if _has_typevar(ret) or any(_has_typevar(tacc(param, "type")) for param in params):
                    self.generic_fns[fn.name] = fn
                self.module_fns[fn.name] = fn
        self._pin_call_site_params(functions, fences)
        if self.deferred_module or any(tget(slot, "entry_init") for slot in self.global_slots.values()):
            self._bind_deferred_module(fences)
        # The class-body assignments with a runtime value (issue #732): the
        # values lower here, after the signature pass, so a value may call a
        # module function. Each class's values land in one synthesized
        # initializer, and the initializer runs at module init: the
        # attribute's value is computed once, before any read.
        class_attr_inits = self._lower_class_attrs(class_nodes, fences)
        if class_attr_inits:
            for record in class_attr_inits:
                init = self._class_attr_init_call(tacc(record, "name"), tget(record, "span") or {})
                self.global_inits.append(init)
        # The `__init_subclass__` calls (issue #1709): the class tables are
        # closed here, so the hook resolution reads the final method owners.
        # The validated calls ride `initsub_inits` and join the module's
        # global initializers after every other init at the final assembly.
        self._lower_initsub_hooks(class_nodes, fences)
        # boxed:begin
        # The boxed plane decision happens here, before any body lowers, so
        # every call site sees the same `island_fns` (issue #612). Names the
        # deferred decorator pass planned early (issue #676) join the probe
        # set, so `_boxed_resolve` sees the same island set the planner
        # would have produced from a body fence.
        self._boxed_functions = list(functions)
        self._boxed_resolve(fences)
        # The island top level (issue #613, Decision A): the synthesized
        # entry is the module body, so it is probed like any definition.
        # A fenced probe means module-level statements fence native - the
        # whole top level runs island-side and the entry's fences drop with
        # it (the entry never lowers native: the body pass skips it).
        # Module-level import fences (PS2001/PS2002, issue #627) route the
        # module top level to the island floor as well. A deferred module
        # assignment fence ("a module assignment must be a constant", Refs
        # #641) carries the `__module__` sentinel instead of None, and
        # routes the top level the same way: the seed execs the real
        # statement, so the value is CPython's own.
        if self.fallback_definitions:
            probe_fences: list[Fence] = []
            if entry_fn:
                saved_function = self.function
                self.function = entry_name
                try:
                    self._boxed_probe(entry_fn[0], probe_fences)
                finally:
                    self.function = saved_function
            has_import_fence = any(
                fence.function in (None, "__module__") and fence.code in ("PS2001", "PS2002") for fence in fences
            )
            # The split's module rule: under the plane split a module-level
            # fence anywhere in the module (a lambda the checker refuses, an
            # empty container literal, an import outside the table) routes
            # that module's top level to its own island floor, exactly like
            # the import fences. Under the whole-program island these fences
            # never mattered, so the rule stays scoped to the split: without
            # a plane split (`_boxed_plane_split` false) the fence list
            # reaches the CLI as before.
            has_module_fence = self._boxed_plane_split and any(
                fence.function in (None, "__module__") for fence in fences
            )
            self._boxed_top_island = bool(probe_fences) or has_import_fence or has_module_fence
            if self._boxed_top_island:
                if probe_fences:
                    fences.extend(probe_fences)
                if entry_name:
                    self._boxed_island.add(entry_name)
            # The island group: a unit the program plan routed to the island
            # floor for the import cycle rides whole-module. Every definition
            # and the top level join the island; the seed is the module's own
            # source, exec'd by CPython, which resolves the cycle natively.
            if self._boxed_island_unit:
                self._boxed_top_island = True
                self._boxed_island_unit_drops_module_fences = True
                for fn in self._boxed_functions:
                    self._boxed_island.add(fn.name)
                for node in class_nodes:
                    if node.name not in self.island_classes:
                        self._boxed_island_class(node)
                self.island_fns = set(self._boxed_island)
        # boxed:end
        if self.cataloguing:
            self.function = None
            return {
                "irVersion": IR_VERSION,
                "subset": SUBSET,
                "cpython": cpython_version(),
                "sourceFile": self.filename,
                "entry": None,
                "functions": [],
                "classes": [],
                "fences": [fence.as_dict() for fence in fences],
            }
        lowered_classes: list[dict[str, Any]] = []
        for node in class_nodes:
            info = self.classes.get(node.name)
            if info is None or tget(info, "synthetic") or tget(info, "typevars"):
                continue
            self.function = node.name
            self.caught = []
            # boxed:begin
            # Issue #628: a class that only fences while its method bodies
            # lower joins the island too. The fence and the class's fences
            # drop, and the function planes are re-planned so a compiled
            # caller of the now-island class demotes with it.
            class_mark = len(fences)
            nested_mark = len(self.nested_fns)
            # boxed:end
            try:
                lowered = self._lower_class(node)
            except Fence as exc:
                fences.append(exc)
                fences.extend(self.caught)
                # boxed:begin
                if self.fallback_definitions:
                    self._boxed_island_class(node)
                    del fences[class_mark:]
                    self.nested_fns = self.nested_fns[:nested_mark]
                    self._boxed_replan(fences)
                # boxed:end
                continue
            fences.extend(self.caught)
            # boxed:begin
            if self.fallback_definitions and self.caught:
                self._boxed_island_class(node)
                del fences[class_mark:]
                self.nested_fns = self.nested_fns[:nested_mark]
                self._boxed_replan(fences)
                continue
            # boxed:end
            if lowered is not None and not self.caught:
                # The island group: the group's bootstrap defines the class
                # in CPython, so a native copy of it would collide with the
                # other modules' class of the same name (the merged class
                # table is program-wide) and would be the wrong class.
                if not (self._boxed_island_unit and node.name in self.island_classes):
                    lowered_classes.append(lowered)
        lowered_classes.extend(self._synthetic_classes({tacc(item, "name") for item in lowered_classes}))
        lowered: list[dict[str, Any]] = []
        for fn in functions:
            if fn.name not in self.sigs or fn.name in self.generic_fns:
                continue
            # boxed:begin
            # A definition planned for the island never lowers (issue
            # #612): its probe already fenced, the fences dropped, and the
            # island runs its real body. The entry joins this list when the
            # top level is island (issue #613).
            if self.fallback_definitions and fn.name in self.island_fns:
                continue
            # boxed:end
            self.function = fn.name
            self.temp_n = 0
            self.prelude = []
            # boxed:begin
            self.island_modules = {}
            self.island_class_handles = {}
            # boxed:end
            self.caught = []
            self.fn_globals = self._globals_for(fn.body)
            self.fn_nonlocals = set()
            self.captures = {}
            saved_plans = dict(self._coro_plans())
            params, ret = self._coro_body_sig(fn.name)
            self.locals = {tacc(param, "name"): tacc(param, "type") for param in params}
            self.frozen_names = set()
            self.opt_unwrap = {}
            self.boxed_names = set()
            self.fn_body = list(fn.body)
            # Manifest handle ownership is per-function scope: a fresh
            # function owns nothing (issue #224). Its handle parameters are
            # borrows: the caller keeps ownership.
            self.handle_locals = {}
            self.consumed_handles = set()
            self.returned_handles = set()
            self.borrowed_handles = {
                name
                for name, typ in self.locals.items()
                if typ is not None and not isinstance(typ, (str, int, bool, list)) and is_handle_type(typ)
            }
            # Function-local imports rebind module names: snapshot the
            # compile-time binding tables so they restore when the body ends.
            saved_bindings = dict(self.bindings)
            saved_aliases = dict(self.type_aliases)
            saved_declared = set(self.declared)
            saved_typevars = dict(self.typevars)
            saved_bounds = dict(self.typevar_bounds)
            saved_zeros = self.entry_zeros
            saved_zero_names = self._loop_zero_names
            saved_zero_skip = self._loop_zero_skip
            self.entry_zeros = []
            self._loop_zero_names = set()
            self._loop_zero_skip = self._unobservable_loop_zeros(list(fn.body))
            try:
                raw_body = self._body(list(fn.body))
                body = self._scope_exit_frees([*self.entry_zeros, *raw_body], span_of(fn, self.filename))
                if self.caught:
                    fences.extend(self.caught)
                    # The entry is not a user function: its fences are already
                    # in the module list and block emission, so the partial
                    # body still carries the flip signal in the IR.
                    if entry_name is None or fn.name != entry_name:
                        continue
                if _type_kind(ret) != "none" and not _always_returns(body):
                    self.fail(fn, "PS1004", f"{fn.name} can fall off the end and return None")
                record = {
                    "name": self._ir_name(fn.name),
                    "params": params,
                    "returnType": ret,
                    "locals": [{"name": name, "type": typ} for name, typ in self.locals.items()],
                    "body": body,
                    "span": span_of(fn, self.filename),
                }
                if self.boxed_names:
                    tset(record, "boxed", sorted(self.boxed_names))
                lowered.append(record)
            except Fence as exc:
                fences.append(exc)
            finally:
                self.bindings = saved_bindings
                self.type_aliases = saved_aliases
                self.declared = saved_declared
                self.typevars = saved_typevars
                self.typevar_bounds = saved_bounds
                self.entry_zeros = saved_zeros
                self._loop_zero_names = saved_zero_names
                self._loop_zero_skip = saved_zero_skip
                # A nested body's plan is its own scope (G3b): the parent's
                # walk never sees the nested def's plan, and a plan that
                # stayed set here would rewrite the parent's own body. Only
                # the lifted plans drop: a plan the body registered for
                # itself (the `asyncio.to_thread` coroutine frame, issue
                # #400) belongs to the module, not to the body.
                plans = self._coro_plans()
                for key, plan in list(plans.items()):
                    if key not in saved_plans and plan.lifted:
                        del plans[key]
        self._drain_instances(lowered, lowered_classes, fences)
        self._drain_frames(lowered, fences)
        # The frame-specialized method copies queue from the call sites of
        # the bodies that just lowered, so the drain comes after them.
        self._drain_frame_methods(lowered_classes, fences)
        # Issue #1309: the `@specialize` marker asserts the monomorphization
        # the compiler already performs. The check runs after the drains, so
        # the instantiation tables hold every copy the module emitted, and
        # the report reads those same tables.
        self._specialize_check(fences)
        self._specialize_report(lowered, lowered_classes)
        lowered.extend(self.nested_fns)
        # The class-attribute initializers (issue #732) join the module's
        # lowered functions: their bodies are already the IR statements, so
        # no body pass runs over them.
        lowered.extend(class_attr_inits)
        # The synthetic container initializers join the same way: a module
        # container whose nested tuples need temporary statements constructs
        # inside a zero-argument function the module initializer list calls.
        lowered.extend(self.synth_container_inits)
        # The `__init_subclass__` calls run after every other module init
        # (issue #1709): a module global the hook reads - the registration
        # list - is initialized before the hook fires, the order CPython's
        # statement execution gives the dominant spelling.
        self.global_inits.extend(self.initsub_inits)
        self.initsub_inits = []
        # A program module's global slot initializers belong to its module
        # body: in CPython the assignment runs when the module is imported,
        # so the synthesized `__init__` carries them. The single-file shape
        # keeps them in `module["globals"]`, which the binary main emits
        # before it calls the entry.
        if self.module_init and self.global_inits:
            for record in lowered:
                if tacc(record, "name") == self._ir_name("__init__"):
                    tset(
                        record,
                        "body",
                        [{"kind": "expr", "expr": init, "span": tget(init, "span", {})} for init in self.global_inits]
                        + tacc(record, "body"),
                    )
                    self.global_inits = []
                    break
            else:
                # A program module whose body has no statements of its own
                # (only the class-attribute initializers) still runs its
                # body at import: the synthesized `__init__` carries them.
                lowered.append(self._module_init_entry(self.global_inits))
                self.global_inits = []
        lowered_classes.extend(self._synthetic_classes({tacc(item, "name") for item in lowered_classes}))
        # The deferred classes (the argparse namespace) grew their fields
        # while the statements lowered, so they close here.
        lowered_classes.extend(
            self._synthetic_classes({tacc(item, "name") for item in lowered_classes}, deferred_only=True)
        )
        # boxed:begin
        # The boxed per-definition planner (issue #612): the fence list of a
        # definition planned for the island leaves the module fence list and
        # the definition leaves the lowered list (its body never lowered).
        # Stage 3 (issue #613): a fenced entry probe plans the whole top
        # level for the island (Decision A is all-or-nothing in both
        # directions), and the annotated scalar globals the top level binds
        # unbox once into native readers.
        fallback_map: dict[str, Any] | None = None
        if self.fallback_definitions:
            from pyscriptc import boxed as _boxed

            # Issue #2231: the fences the island lane consumes leave the
            # module fence list below, but the audit stream still names
            # them - they are the why of every island plane. Snapshot the
            # pre-filter list so the difference survives on the module.
            pre_route_fences = list(fences)
            island = set(self.island_fns)
            # The island top level (issue #613): the entry name is the
            # island's own entry (the seed runs the whole module body), so
            # it stays out of the native lowered list and its fences drop
            # with the top level. A native top level keeps the Stage 2
            # shape: the entry lowers native, an island function is a
            # trampoline call from it.
            if self._boxed_top_island:
                if entry_name:
                    island.add(entry_name)
                    lowered = [record for record in lowered if tacc(record, "name") != entry_name]
                fences = [
                    fence
                    for fence in fences
                    if (fence.function != entry_name if entry_name is not None else True)
                    and not (
                        fence.function in (None, "__module__")
                        and (
                            fence.code in ("PS2001", "PS2002")
                            # The island group: the group's bootstrap execs the
                            # real body, so its module-level fences are the
                            # island's, not the compile's.
                            or self._boxed_island_unit_drops_module_fences
                            # The split's module rule: the top level this
                            # fence routed island-side owns the statement.
                            or has_module_fence
                        )
                    )
                ]
            else:
                island.discard(entry_name)
            self.island_fns = island
            lowered = [record for record in lowered if tacc(record, "name") not in island]
            siblings = set(map(id, self._boxed_sibling_fences))
            fences = [fence for fence in fences if fence.function not in island or id(fence) in siblings]
            # The island seed is the whole module body island-side (issue
            # #613, the original source, `__name__ = "__main__"`) or the
            # Stage 2 shape (only the pieces island functions need resolve
            # their names).
            top_level_island = self._boxed_top_island
            all_names = [tacc(record, "name") for record in lowered] + [fn.name for fn in functions]
            fallback_map = _boxed.plane_map(
                [fence.as_dict() for fence in fences],
                [{"name": n} for n in dict.fromkeys(all_names)],
                entry_name,
                top_level_island,
                demoted_by=self._boxed_demoted_by,
                # Issue #1307: the definitions the source marks `@island`
                # plan island on purpose, per definition.
                island_marked=self._island_marked,
                # Issue #628: the class planes the collect and lowering passes
                # decided, so the summary reports what the binary does.
                classes=[{"name": node.name, "island": node.name in self.island_classes} for node in class_nodes],
            )
            for name in island:
                if name == entry_name or (name.startswith("__") and name.endswith("__")):
                    continue
                tset(tacc(fallback_map, "functions"), name, _boxed.ISLAND)
            for name in self.island_classes:
                tset(tacc(fallback_map, "classes"), name, _boxed.ISLAND)
            island_globals: dict[str, str] = {}
            module_plane = ""
            # An island class needs the seed even when no function rides it:
            # a native class method reaches the class through its handle.
            if island or top_level_island or self.island_classes:
                module_plane = self._boxed_island_source(tree, island, top_level_island, island_globals)
        # boxed:end
        if self.module_init:
            # CPython runs every imported module's body, even an empty one:
            # the synthesized init exists for every program module, so the
            # export table can promise it and an injected init call always
            # resolves (issue #1890). A module with real statements already
            # carries its init in `lowered`; only the empty shape is added.
            init_name = self._ir_name("__init__")
            if not any(tacc(record, "name") == init_name for record in lowered):
                lowered.append(self._module_init_entry([]))
        self.function = None
        names = [tacc(item, "name") for item in lowered]
        module = {
            "irVersion": IR_VERSION,
            "subset": SUBSET,
            "cpython": cpython_version(),
            "sourceFile": self.filename,
            # A definition-only module keeps the old shape: entry is the first
            # function. Only a synthesized entry overrides that.
            "entry": entry_name if entry_name in names else tacc(lowered[0], "name") if lowered else None,
            "functions": lowered,
            "classes": lowered_classes,
            "fences": [fence.as_dict() for fence in fences],
        }
        # boxed:begin
        if fallback_map is not None:
            tset(module, "fallback", fallback_map)
            if module_plane:
                tset(module, "islandSource", module_plane)
            if island_globals:
                tset(module, "islandGlobals", island_globals)
            # Issue #2901: the writeback set. An island function that mutates
            # a module global writes the island namespace, and the native
            # slot the native readers use never sees it - the silent stale
            # read the one-directional seam documented. Scan the island
            # definitions for `global` mutations of scalar module slots and
            # record them; the emitter re-syncs each one after every island
            # trampoline invocation. Names resolve against the source tree
            # rather than the ordinary function list because a def whose
            # decoration fences the signature pass never joins that list
            # (issue #2915) yet rides the island either way.
            writeback: dict[str, str] = {}
            mutated: set[str] = set()
            for stmt in tree.body:
                if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if stmt.name not in island:
                    continue
                for child in ast.walk(stmt):
                    if isinstance(child, ast.Global):
                        mutated.update(child.names)
            for gname in sorted(mutated):
                slot = self.global_slots.get(gname)
                if slot is None:
                    continue
                gtyp = tget(slot, "type")
                if not isinstance(gtyp, dict) or tget(gtyp, "island") or tget(gtyp, "optional"):
                    continue
                kind = _type_kind(gtyp)
                if kind == "list":
                    try:
                        pad = self._boxed_island_pad_code(tacc(gtyp, "elem") if tget(gtyp, "elem") is not None else {})
                    except Exception:
                        continue
                    writeback[gname] = f"5:{pad}"
                elif kind in {"int", "float", "str", "bool", "bytes"}:
                    writeback[gname] = str({"int": 1, "float": 2, "str": 3, "bool": 4, "bytes": 6}[kind])
            if writeback and not top_level_island:
                tset(module, "islandWriteback", writeback)
            kept_ids = {id(fence) for fence in fences}
            routed = [fence.as_dict() for fence in pre_route_fences if id(fence) not in kept_ids]
            if routed:
                tset(module, "islandFences", routed)
        # boxed:end
        if self.global_inits:
            tset(module, "globals", self.global_inits)
        if self.module_notes:
            tset(module, "_notes", [*tget(module, "_notes", []), *self.module_notes])
        # Issue #1309: the specialization report rows ride the module
        # record, so the CLI, `assess` and the package merge read the same
        # rows the lowering built. The section is absent when the source
        # marks nothing.
        if self.specialization_rows:
            tset(module, "specializations", self.specialization_rows)
        return self._coro_finish(module)
