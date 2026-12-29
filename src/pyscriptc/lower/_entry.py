"""Entry-point construction, split verbatim from `lower.__init__`.

`EntryMixin` holds the entry split: the module scan that separates script
statements from definitions, the synthesized entry function, and the static
branch folds (`__name__` guard, `sys.version_info` compares,
`typing.TYPE_CHECKING`). `Lowerer` composes it, so every method stays
reachable as `self._split_entry(...)` and friends. Every body below is the
code that lived in `lower.__init__`, unchanged.
"""

from __future__ import annotations

import ast
import sys
from typing import Any

from pyscriptc.lower._core import _CMP, Fence
from pyscriptc.lower._stdlib_shared import _ERASED_MODULES, _module_assigned, _release_erased_import
from pyscriptc.lower._stmt import _is_docstring, _is_main_guard
from pyscriptc.stdlib_queue import PACK_MODULES, canonical_module, module_status
from pyscriptc.tacc import tget, thas
from pyscriptc.target import TARGET_VERSION_INFO


def _closed_literal_ast(node: ast.expr) -> bool:
    """An effect-free literal tree: constants and containers of the same.

    The diversion scan counts a first binding as an entry store unless the
    initializer is a literal — a scalar constant qualifies, and so does a
    container whose leaves are all constant: evaluating it reorders no
    observable effect, so the first binding may stay a module slot even in
    a script (issue #1939: the merged-units pass injects init calls that
    make every importing module scriptish, and a bare dict or list table
    fell out of the slot path into the entry, where function bodies cannot
    read it).
    """

    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(isinstance(e, ast.expr) and _closed_literal_ast(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        for index in range(len(node.keys)):
            key = node.keys[index]
            if key is None or not _closed_literal_ast(key) or not _closed_literal_ast(node.values[index]):
                return False
        return True
    return False


class EntryMixin:
    def _split_entry(
        self,
        live: list[ast.stmt],
        functions: list[ast.FunctionDef],
        class_nodes: list[ast.ClassDef],
        fences: list[Fence],
    ) -> list[ast.stmt]:
        """Walk the live statements: definitions stay where they are, script
        statements collect into the entry body, in source order.

        A module assignment tries the constant binding first. When the module
        also carries live script statements the failed binding rolls back and
        the assignment lowers inside the entry instead; a definition-only
        module keeps the constant fence it always raised. `pass` is inert
        (C3) and never makes a script.
        """
        entry_stmts: list[ast.stmt] = []
        failed_assigns: list[tuple[ast.stmt, int]] = []
        bare_decls: list[ast.AnnAssign] = []
        # The module's own classes (issue #1270): the http.server handler
        # check resolves the handler class from the AST when the class
        # table does not carry it yet. A module-scope assignment lowers
        # before the class pass collects the class table, so the AST is
        # the only source of the handler's methods at that point.
        self.module_class_nodes = class_nodes
        definitions = (ast.Import, ast.ImportFrom, ast.Pass, ast.FunctionDef, ast.ClassDef, ast.AnnAssign, ast.Assign)
        live = self._execute_module_statements(live)
        self._script_line = min(
            (stmt.lineno for stmt in live if not isinstance(stmt, definitions) and not _is_docstring(stmt)),
            default=None,
        )
        scriptish = self._script_line is not None
        divert = self._diverted_literals(live) if scriptish else set()
        # The call-assign scan must precede the assign binds: its `call`
        # slot markers are the deferral gate in `_bind_module_assign`, and
        # `_script_line` here is the input the scan needs. The slot itself
        # still binds in the deferred pass; this only names it.
        self._scan_module_call_assigns(live)
        for stmt in live:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                self._module_assign_exprs.setdefault(stmt.targets[0].id, stmt.value)
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                self._module_assign_exprs.setdefault(stmt.target.id, stmt.value)
        for stmt in live:
            if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Pass)):
                continue
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not self._accept_module_function(stmt, fences):
                    continue
                functions.append(stmt)
                if isinstance(stmt, ast.FunctionDef):
                    # The scan-time defs table (issue #1818): the module
                    # constant scan binds assignments in source order inside
                    # this same loop, so a `TABLE = _build()` below a def
                    # can already prove the callee exists - the signature
                    # pass that fills module_fns runs after the scan, the
                    # same ordering the return-type table answers for the
                    # class scan (#1983).
                    self.scan_fn_defs.setdefault(stmt.name, stmt)
            elif isinstance(stmt, ast.ClassDef):
                class_nodes.append(stmt)
            elif isinstance(stmt, (ast.AnnAssign, ast.Assign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                if any(isinstance(t, ast.Name) and t.id in divert for t in targets):
                    entry_stmts.append(stmt)
                    continue
                snapshot = (dict(self.constants), set(self.declared), len(fences))
                self.caught = []
                self._bind_module_assign(stmt)
                # A failed binding rolls back at once, so later assignments
                # bind against the pre-statement state. Its fences stay for
                # now; when the module turns out to be a script they are
                # retracted and the statement lowers inside the entry.
                if self.caught:
                    self.constants = snapshot[0]
                    self.declared = snapshot[1]
                    fences.extend(self.caught)
                    failed_assigns.append((stmt, snapshot[2]))
                elif isinstance(stmt, ast.AnnAssign) and stmt.value is None:
                    # Bound nothing, but a script may still need the
                    # declaration: the name's real assignment lowers inside
                    # the entry and reads `locals` for its annotation.
                    bare_decls.append(stmt)
                self.caught = []
            elif _is_docstring(stmt):
                continue
            else:
                entry_stmts.append(stmt)
        if entry_stmts:
            # This module is a script: retract the fences the failed constant
            # bindings raised; those assignments lower inside the entry
            # instead, in source order. Bindings that did not fence stay
            # bound - a script may still carry true constants.
            retract = min((at for _, at in failed_assigns), default=len(fences))
            if retract < len(fences):
                del fences[retract:]
            entry_stmts.extend(stmt for stmt, _ in failed_assigns)
            # A bare declaration follows its name into the entry unless already bound.
            for stmt in bare_decls:
                if isinstance(stmt.target, ast.Name) and stmt.target.id not in self.declared:
                    entry_stmts.append(stmt)
            entry_stmts.sort(key=lambda stmt: stmt.lineno)
            # The binding-site fence for the shapes the slot machinery cannot
            # carry (issue #1866): a name the script binds inside the entry
            # is invisible to function bodies and to the deferred pass. When
            # either reads it, the use site fences "not a local or parameter"
            # steps removed from the cause, and the cascade has no root to
            # attach the symptom to — the honest fence belongs at the
            # binding. Call-shaped assigns the slot table carries are the
            # scan's transitivity case and never reach here.
            for stmt in entry_stmts:
                if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                    continue
                target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
                if not isinstance(target, ast.Name):
                    continue
                name = target.id
                if name in self.constants:
                    continue
                slot = self.global_slots.get(name)
                if slot is not None and tget(slot, "call"):
                    continue
                if self._entry_invisible_read(name, live):
                    try:
                        self.fail(
                            stmt,
                            "PS2002",
                            f"{name} binds inside the script body, where function bodies and module slots "
                            "cannot read it: restructure the read into the script body or a function, "
                            "or bind the name through a compile-time constant",
                        )
                    except Fence as exc:
                        fences.append(exc)
        return entry_stmts

    def _entry_invisible_read(self, name: str, live: list[ast.stmt]) -> bool:
        """True when a function body or a slot-bound assign reads `name` —
        the two evaluation contexts where an entry-local binding does not
        exist. Body reads respect shadowing the way the slot scan does."""
        if self._call_assign_has_body_read(name, live):
            return True
        for stmt in live:
            if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                continue
            target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
            if not isinstance(target, ast.Name) or stmt.value is None:
                continue
            slot = self.global_slots.get(target.id)
            if slot is None or not tget(slot, "call"):
                continue
            for node in ast.walk(stmt.value):
                if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load):
                    return True
        return False

    def _diverted_literals(self, live: list[ast.stmt]) -> set[str]:
        """Names bound at module scope whose entry reassigns or mutates them.

        Module constants re-emit their literal on every read, so a script's
        `counts[k] = v` would write into a throwaway dict; the binding lowers
        inside the entry instead unless the name hides inside a def/class.
        Similarly, any module variable reassigned in the script must lower
        inside the entry so its updates take effect.
        """
        bound: set[str] = set()
        for stmt in live:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                bound.update(t.id for t in targets if isinstance(t, ast.Name))
        if not bound:
            return set()
        hidden: set[str] = set()
        for stmt in live:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                # Only a Store inside the def/class hides the module name -
                # a mere read (issue #1892: `print(LAT1)` in main) must not
                # exile the binding from the entry diversion, or the first
                # literal stays a reified constant while the entry writes
                # through a slot that never initializes, and the lowered
                # loop reads uninitialized memory.
                hidden.update(
                    n.id
                    for n in ast.walk(stmt)
                    if isinstance(n, ast.Name) and n.id in bound and isinstance(n.ctx, (ast.Store, ast.Del))
                )
        mutated: set[str] = set()
        prebound: set[str] = set()
        if self._script_line is not None:
            for stmt in live:
                if stmt.lineno >= self._script_line:
                    break
                if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                    prebound.update(t.id for t in targets if isinstance(t, ast.Name))
        constant_initial: set[str] = set()
        for stmt in live:
            if isinstance(stmt, ast.AnnAssign):
                value = stmt.value
                targets = [stmt.target]
            elif isinstance(stmt, ast.Assign):
                value = stmt.value
                targets = list(stmt.targets)
            else:
                continue
            if value is not None and _closed_literal_ast(value):
                constant_initial.update(t.id for t in targets if isinstance(t, ast.Name))
        entry_stores: dict[str, int] = {}
        for stmt in live:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if self._script_line is not None and stmt.lineno >= self._script_line:
                for n in ast.walk(stmt):
                    if isinstance(n, ast.Name) and n.id in bound and isinstance(n.ctx, (ast.Store, ast.Del)):
                        entry_stores[n.id] = entry_stores.get(n.id, 0) + 1
            for n in ast.walk(stmt):
                if (
                    isinstance(n, ast.Subscript)
                    and isinstance(n.value, ast.Name)
                    and n.value.id in bound
                    and isinstance(n.ctx, (ast.Store, ast.Del))
                ):
                    mutated.add(n.value.id)
        for name, count in entry_stores.items():
            # A non-literal initializer must execute inside the entry even
            # when this is its first binding, so only a literal first binding
            # may stay a module constant; a later store still diverts it.
            if count > (0 if name in prebound or name not in constant_initial else 1):
                mutated.add(name)
        # Erased typing constructs never divert: a TypeVar or type-alias
        # assignment has no runtime meaning, so there is nothing for the
        # entry to execute - the erasure binds the name in the typing
        # namespace and the statement vanishes. Diverting one double-binds
        # it (iniconfig's `_D`/`_T`, read by method annotations, which the
        # store-only hidden scan no longer exiles: the diversion was wrong
        # even when reads hid it, just unreachable).
        for stmt in live:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                target = stmt.targets[0].id
                if target in mutated and self._typevar_call(stmt.value) is not None:
                    mutated.discard(target)
        return mutated - hidden

    def _entry_function(self, stmts: list[ast.stmt], functions: list[ast.FunctionDef]) -> list[ast.FunctionDef]:
        """The synthesized entry for module-level statements.

        A definition-only module (imports, constants, functions, classes,
        docstrings) synthesizes nothing: the IR is exactly what it was before
        entry lowering existed. Scripts get one function named `main`, or
        `__entry__` when the module defines its own `main` - the user's name
        always wins - carrying the live statements in source order.

        Package units never synthesize one: a package is a library, its
        modules are namespaced, and `sigs` feeds the export table.

        A program's `__main__` module does synthesize one: it is the script
        the whole program runs, so its top-level statements are the entry.
        A program's other modules synthesize `__init__`: their body runs when
        the program first imports them, before the importing module's body.
        """
        if self.module_name and not self._is_program_main():
            if not self.module_init:
                return []
            # A module whose top level only binds global slots has no script
            # statements, but the slot initializers still run at import: an
            # empty `__init__` carries them (the IR pass prepends the
            # `ps_global_set_*` calls to this entry's body).
            if not stmts and not self.global_inits:
                return []
            taken = {fn.name for fn in functions} | self.declared
            name = "__init__" if not thas(taken, "__init__") else "__init_entry__"
            return [self._make_entry(stmts, name)]
        if not stmts:
            return []
        if self.cataloguing:
            # The cataloguing pass only needs the signatures. The program's
            # entry is not an export, so it is not synthesized here.
            return []
        taken = {fn.name for fn in functions} | self.declared
        name = "main" if not thas(taken, "main") else "__entry__"
        return [self._make_entry(stmts, name)]

    def _module_init_entry(self, inits: list[dict[str, Any]]) -> dict[str, Any]:
        """The `__init__` entry a program module runs at import.

        The body carries the module's global slot initializers: in CPython
        the assignment runs when the module is imported, so the entry runs
        them at that point. A module whose body has no statements of its
        own still needs one when it binds a slot.
        """
        name = self._ir_name("__init__")
        body = [{"kind": "expr", "expr": init, "span": tget(init, "span", {})} for init in inits]
        return {
            "name": name,
            "params": [],
            "returnType": {"kind": "none"},
            "locals": [],
            "body": body,
            "span": {"file": self.filename, "line": 1, "col": 0, "endLine": 1, "endCol": 0},
        }

    def _make_entry(self, stmts: list[ast.stmt], name: str) -> ast.FunctionDef:
        """A synthetic no-argument function carrying `stmts` in source order."""

        if not stmts:
            # An empty entry carries only the module's global slot
            # initializers, which the IR pass prepends to its body.
            placeholder = ast.Pass()
            placeholder.lineno = 1
            placeholder.col_offset = 0
            placeholder.end_lineno = 1
            placeholder.end_col_offset = 0
            stmts = [placeholder]

        fn = ast.FunctionDef(
            name=name,
            args=ast.arguments(
                posonlyargs=[],
                args=[],
                vararg=None,
                kwonlyargs=[],
                kw_defaults=[],
                kwarg=None,
                defaults=[],
            ),
            body=stmts,
            decorator_list=[],
            returns=ast.Constant(value=None),
            type_comment=None,
            type_params=[],
        )
        for stmt in stmts:
            ast.copy_location(fn, stmt)
        fn.lineno = stmts[0].lineno
        fn.col_offset = 0
        fn.end_lineno = stmts[-1].end_lineno
        fn.end_col_offset = 0
        return fn

    def _is_program_main(self) -> bool:
        """True for the `__main__` module of a program directory.

        Project mode: the named entry module plays the same role under its
        own dotted name.
        """

        return self.program and (self.module_name == "__main__" or self.entry_module)

    def _is_main_module(self) -> bool:
        """True when this module runs as `__main__` (a script or program entry)."""

        return not self.module_name or self._is_program_main()

    def _is_program_module(self, module: str | None) -> bool:
        """A program tree's own module: a sibling, or a package inside it.

        In a program the export table is keyed by plain names (`util`,
        `pkg.x`), so any exact key match, or a dotted name whose head is a
        program package, is the program's own module. `__main__` is the
        entry module and never importable.

        A dependency source root's package (issue #398) is the program's own
        module too: it is exported under its plain name, so `import certifi`
        binds the package the way a sibling module does.
        """

        if not self.program or not module or self.package is None:
            return False
        if module == "__main__":
            return True
        if self._export_lookup(module, None) is not None:
            return True
        head = module.split(".", 1)[0]
        if head in self.program_roots:
            return True
        return self._export_lookup(head, None) is not None

    def _live_statements(
        self,
        statements: list[ast.stmt],
        fences: list[Fence],
        rebound: set[str] | None = None,
    ) -> list[ast.stmt]:
        # Names assigned by user code. A later `if TYPE_CHECKING` is the typing
        # constant only while that name is still the erased import.
        if rebound is None:
            rebound = set()
        live: list[ast.stmt] = []
        for stmt in statements:
            if isinstance(stmt, ast.Import):
                self._bind_import(stmt, fences)
                live.append(stmt)
                _release_erased_import(stmt, rebound)
                continue
            if isinstance(stmt, ast.ImportFrom):
                self._bind_from(stmt, fences)
                live.append(stmt)
                _release_erased_import(stmt, rebound)
                continue
            if isinstance(stmt, ast.Try):
                probe_rest = self._bind_optional_import_try(stmt, fences)
                if probe_rest is not None:
                    # An optional-dependency try is compile-time binding
                    # information, not script text: the branch choice is fixed
                    # by the closed import table, so the Try itself leaves no
                    # runtime statement behind. Its capability-flag constant
                    # assignments are ordinary module constants and join the
                    # live stream in source order.
                    live.extend(probe_rest)
                    for part in probe_rest:
                        rebound.update(_module_assigned(part))
                    continue
            if _is_main_guard(stmt):
                if self._is_main_module():
                    # C3: the canonical guard's body is live script text. It joins
                    # the entry in source order; an `else` under a `__name__` test
                    # never runs as `__main__`, so it stays dropped.
                    guard_live = self._live_statements(list(stmt.body), fences, rebound)
                    # The guard body's own statements carry the flag: the
                    # call-assign scan runs after `_split_entry`, whose
                    # `_script_line` heuristic cannot see a guard whose
                    # body is the module's only non-definition text.
                    self._guard_stmts.update(id(s) for s in guard_live)
                    live.extend(guard_live)
                    continue
                # An imported module is not `__main__`: the guard body never
                # runs there, and the `else` branch does.
                live.extend(self._live_statements(list(stmt.orelse), fences, rebound))
                continue
            if _is_docstring(stmt):
                continue
            if isinstance(stmt, ast.If):
                taken = self._static_branch(stmt, rebound)
                if taken is None:
                    live.append(stmt)
                    rebound.update(_module_assigned(stmt))
                    continue
                # The other branch is not lowered. Its imports and annotations stay unread.
                live.extend(self._live_statements(taken, fences, rebound))
                continue
            live.append(stmt)
            rebound.update(_module_assigned(stmt))
        return live

    def _bind_optional_import_try(self, stmt: ast.Try, fences: list[Fence]) -> list[ast.stmt] | None:
        """Bind the static branch of an optional-dependency guard.

        Answers the non-import statements of the statically chosen branch —
        the capability-flag constant assignments — for the caller to join
        into the live stream, or None when the shape is not a compile-time
        foldable guard. The probe answer is compile-time fixed because the
        import table is closed: a static binary's probe cannot change at
        runtime, so the fold is byte-exact by construction (issue #1862).
        """

        if stmt.orelse or stmt.finalbody or len(stmt.handlers) != 1:
            return None
        handler = stmt.handlers[0]
        if not _is_import_error_handler(handler.type):
            return None
        if not stmt.body or not handler.body:
            return None
        if not all(_is_probe_guard_stmt(part) for part in stmt.body):
            return None
        if not all(_is_probe_guard_stmt(part) for part in handler.body):
            return None
        try_modules = _absolute_import_modules(stmt.body)
        if try_modules is None:
            return None
        missing_name: str | None = None
        prefix: list[ast.stmt] = []
        for part in stmt.body:
            part_modules = _absolute_import_modules([part]) or []
            missing = next((name for name in part_modules if not self._closed_import_module(name)), None)
            if missing is not None:
                missing_name = missing
                break
            prefix.append(part)
        chosen = [*prefix, *handler.body] if missing_name is not None else stmt.body
        inner: list[Fence] = []
        rest: list[ast.stmt] = []
        for part in chosen:
            if isinstance(part, ast.Import):
                self._bind_import(part, inner)
            elif isinstance(part, ast.ImportFrom):
                self._bind_from(part, inner)
            elif isinstance(part, ast.Pass):
                continue
            else:
                rest.append(part)
        fences.extend(inner)
        if missing_name is not None:
            name = missing_name
            note = (
                f"note: PS3098 ({name}): optional import fallback uses the except ImportError branch; "
                f"{name} is not probed at runtime (docs/reference/divergences.md #114)"
            )
            if note not in self.module_notes:
                self.module_notes.append(note)
        return rest

    def _closed_import_module(self, name: str) -> bool:
        """True when the compiler binds this module without the island."""

        root = name.split(".", 1)[0]
        if name == "__future__" or name in _ERASED_MODULES or root in _ERASED_MODULES:
            return True
        if self._ffi_module(name) is not None:
            return True
        if self._is_own_package(name) or self._is_program_module(name):
            return True
        return canonical_module(name) in PACK_MODULES or module_status(name) is not None

    def _static_branch(self, stmt: ast.If, rebound: set[str]) -> list[ast.stmt] | None:
        held = self._version_holds(stmt.test)
        if held is None:
            held = self._platform_holds(stmt.test, rebound)
        if held is None:
            held = self._type_checking_value(stmt.test, rebound)
            if held is not None:
                self._note_checking_imports(stmt.orelse if held else stmt.body)
        if held is None:
            return None
        return list(stmt.body if held else stmt.orelse)

    def _note_checking_imports(self, skipped: list[ast.stmt]) -> None:
        """Erased names a skipped `if TYPE_CHECKING:` branch imports (issue #412).

        The branch never runs, so nothing binds, but its `from typing import
        X` / `from collections.abc import X` names still spell annotations.
        They resolve through `_typing_alias` only, after a user class or
        declaration of the same name; a value use keeps its fence.
        """
        for part in skipped:
            if isinstance(part, ast.ImportFrom) and part.module in _ERASED_MODULES and not part.level:
                for alias in part.names:
                    if alias.name != "*":
                        self.checking_aliases[alias.asname or alias.name] = alias.name

    def _type_checking_value(self, node: ast.expr, rebound: set[str]) -> bool | None:
        """typing.TYPE_CHECKING is False. `not TYPE_CHECKING` is True. Anything else is not this fold."""
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            inner = self._type_checking_value(node.operand, rebound)
            if inner is None:
                return None
            return not inner
        if isinstance(node, ast.Name):
            if node.id in rebound:
                return None
            if self.type_aliases.get(node.id) == "TYPE_CHECKING":
                return False
            return None
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "TYPE_CHECKING"
            and isinstance(node.value, ast.Name)
            and node.value.id not in rebound
        ):
            binding = self.bindings.get(node.value.id)
            if binding is not None and binding.kind == "erased" and binding.module in _ERASED_MODULES:
                return False
        return None

    def _platform_holds(self, test: ast.expr, rebound: set[str]) -> bool | None:
        """Fold the compile-time `sys.platform` shapes platform shims use.

        The fold is deliberately narrower than constant evaluation: equality
        and inequality against a constant, `startswith` with a string prefix,
        and the boolean combinations around them. It reads the same host
        platform constant the compiled program would read, and refuses to
        fold after user code rebinds `sys`.
        """

        if isinstance(test, ast.BoolOp) and test.values:
            values = [self._platform_holds(value, rebound) for value in test.values]
            decisive = isinstance(test.op, ast.Or)
            if decisive in values:
                return decisive
            if None in values:
                return None
            return not decisive
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            inner = self._platform_holds(test.operand, rebound)
            return None if inner is None else not inner
        # `sys.platform` is deliberately the compile host's constant in the
        # current target model (docs/reference/divergences.md), so the fold
        # uses the same value the baked constant would have read at runtime.
        platform = sys.platform
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
            if not isinstance(test.ops[0], (ast.Eq, ast.NotEq)):
                return None
            left_platform = self._is_sys_platform(test.left, rebound)
            right_platform = self._is_sys_platform(test.comparators[0], rebound)
            constant_node: ast.expr | None = None
            if left_platform and not right_platform:
                constant_node = test.comparators[0]
            elif right_platform and not left_platform:
                constant_node = test.left
            if constant_node is None or not isinstance(constant_node, ast.Constant):
                return None
            held = platform == constant_node.value
            return held if isinstance(test.ops[0], ast.Eq) else not held
        if isinstance(test, ast.Call) and not test.keywords and len(test.args) == 1:
            func = test.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "startswith"
                and self._is_sys_platform(func.value, rebound)
                and isinstance(test.args[0], ast.Constant)
                and isinstance(test.args[0].value, str)
            ):
                return platform.startswith(test.args[0].value)
        return None

    def _is_sys_platform(self, node: ast.expr, rebound: set[str]) -> bool:
        if not isinstance(node, ast.Attribute) or node.attr != "platform" or not isinstance(node.value, ast.Name):
            return False
        if node.value.id in rebound:
            return False
        binding = self.bindings.get(node.value.id)
        return (
            binding is not None
            and binding.kind == "module"
            and binding.module == "sys"
            and not binding.rooted
            and not binding.queued
        )

    def _version_holds(self, test: ast.expr) -> bool | None:
        if not isinstance(test, ast.Compare) or len(test.ops) != 1 or len(test.comparators) != 1:
            return None
        op = _CMP.get(type(test.ops[0]))
        if op is None:
            return None
        left = self._version_operand(test.left)
        right = self._version_operand(test.comparators[0])
        if left == "version" and isinstance(right, tuple):
            return _cmp_version(op, right)
        if right == "version" and isinstance(left, tuple):
            flipped = {">=": "<=", "<=": ">=", ">": "<", "<": ">", "==": "==", "!=": "!="}[op]
            return _cmp_version(flipped, left)
        return None

    def _version_operand(self, node: ast.expr) -> str | tuple[int, ...] | None:
        if self._is_version_info(node):
            return "version"
        if isinstance(node, ast.Tuple) and node.elts and all(_is_int_const(elt) for elt in node.elts):
            return tuple(int(elt.value) for elt in node.elts if isinstance(elt, ast.Constant))
        return None

    def _is_version_info(self, node: ast.expr) -> bool:
        if not isinstance(node, ast.Attribute) or node.attr != "version_info" or not isinstance(node.value, ast.Name):
            return False
        binding = self.bindings.get(node.value.id)
        return (
            binding is not None
            and binding.kind == "module"
            and binding.module == "sys"
            and not binding.rooted
            and not binding.queued
        )


def _absolute_import_modules(statements: list[ast.stmt]) -> list[str] | None:
    names: list[str] = []
    for stmt in statements:
        if isinstance(stmt, ast.Import):
            names.extend(alias.name for alias in stmt.names)
            continue
        if isinstance(stmt, ast.ImportFrom):
            if stmt.level or not stmt.module:
                return None
            names.append(stmt.module)
    return names


def _is_import_error_handler(node: ast.expr | None) -> bool:
    if isinstance(node, ast.Name):
        return node.id in {"ImportError", "ModuleNotFoundError"}
    if isinstance(node, ast.Tuple):
        return any(_is_import_error_handler(elt) for elt in node.elts)
    return False


def _is_probe_guard_stmt(stmt: ast.stmt) -> bool:
    """True for the statements a compile-time-foldable probe guard may carry.

    Imports are the probe itself; the capability-flag shape assigns a plain
    constant to a bare name (`HAS_X = True`, `x = None`); `pass` is a no-op.
    Anything else — a call, a computed expression, a tuple target — is real
    runtime text and the guard stays an ordinary try.
    """

    if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Pass)):
        return True
    if isinstance(stmt, ast.Assign):
        return len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and isinstance(stmt.value, ast.Constant)
    if isinstance(stmt, ast.AnnAssign):
        return isinstance(stmt.target, ast.Name) and isinstance(stmt.value, ast.Constant)
    return False


def _is_int_const(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool)


def _cmp_version(op: str, parts: tuple[int, ...]) -> bool:
    """Fold a `sys.version_info` compare against the declared target.

    The compare describes the program's world, which is `target.json`'s
    CPython, not the interpreter that happens to run the compiler: a 3.11
    tool host folds `sys.version_info >= (3, 12)` the same way the 3.14
    oracle would.
    """
    current: tuple[int, ...] = TARGET_VERSION_INFO
    if op == ">=":
        return current >= parts
    if op == ">":
        return current > parts
    if op == "<=":
        return current <= parts
    if op == "<":
        return current < parts
    if op == "==":
        return current == parts
    if op == "!=":
        return current != parts
    return False
