"""Stdlib import binding, split verbatim from `lower._stdlib`.

`StdlibBindMixin` holds the `_bind_*` import-binding family (`_bind_import`,
`_bind_from`, `_bind_package_import`, `_bind_pkg_module`, `_bind_own_import`,
`_bind_own_from`), the fence message builders (`_import_fence_message`, the
module-level `_dep_lane_hint`) and the synthetic-class notebook
(`_note_module`). `StdlibDispatchMixin` composes it the way `CallsMixin`
composes `CallAttrMixin`, so every method stays reachable as
`self._bind_import(...)` and friends. Every body below is the code that lived
in `lower._stdlib`, unchanged: the IR and diagnostics are byte-identical.
"""

from __future__ import annotations

import ast

from pyscriptc._rows_math import ROW_BINDABLE as MATH_ROW_BINDABLE
from pyscriptc._rows_math import ROW_RETURNS as MATH_ROW_RETURNS
from pyscriptc.errors import span_of
from pyscriptc.ffitypes import handle_type, type_ir
from pyscriptc.lower._core import _FUTURE_OK, Binding, Fence, _package_base
from pyscriptc.lower._stdlib_shared import _ERASED_MODULES
from pyscriptc.sigrec import type_to_dict
from pyscriptc.stdlib_queue import (
    MATH_CONSTANTS,
    PACK_MODULES,
    SPECIAL_FUNCTIONS,
    canonical_module,
    dep_lanes,
    island_lane,
    math_function,
    module_status,
    wave_function,
)
from pyscriptc.stdmore import MODULE_CLASSES, class_constant, member_callable, module_constant
from pyscriptc.tacc import tacc, tget, thas, tset


class StdlibBindMixin:
    def _import_fence_message(self, name: str) -> str:
        head = name.split(".", 1)[0]
        if self.config is not None:
            lane, _key = self.config.lane_for(head)
            if lane == "refuse":
                return f"import `{head}` is refused by the `imports` policy"
        return _dep_lane_hint(name, f"{name} is not in the closed import table")

    # boxed:begin
    def _island_route(self, name: str) -> str:
        """The route of one import root outside the closed table.

        N2 (issue #1308): the island lane is the default. An explicit
        `[imports]` policy entry wins over the default: `island` routes
        there, `refuse` fences naming the policy, and a pinned `compile`,
        `replace` or `extern` keeps the old closed-table fence. The answer
        is one of `island`, `refuse` or `fence`.

        A `refuse` policy keyed by the distribution name (`dateutil_ish`)
        reaches the import name (`dateutil`) through the dependency lane
        report, which is the map from an import name to its distribution
        (issue #408).
        """

        head = name.split(".", 1)[0]
        if self.config is not None:
            lane, key = self.config.lane_for(head)
            if key != "default":
                return "island" if lane == "island" else ("refuse" if lane == "refuse" else "fence")
        entry = dep_lanes().get(head)
        if entry is not None and tget(entry, "lane") == "refuse":
            return "refuse"
        return "island" if island_lane(name) else "fence"

    def _note_island_import(self, name: str) -> None:
        """The advisory note for an import routed to the island lane.

        N2 (issue #1308): an import outside the closed table is a fact about
        a library, not a language wall, so it routes to the island instead of
        failing the build. The note records that routing; it never gates the
        compile.
        """

        body = _dep_lane_hint(
            name,
            f"{name} is not in the closed import table; it routes to the island lane (requires libpython)",
        )
        note = f"note: PS2002 ({name}): {body}"
        if note not in self.module_notes:
            self.module_notes.append(note)

    # boxed:end

    def _bind_import(self, stmt: ast.Import, fences: list[Fence]) -> None:
        for alias in stmt.names:
            root = alias.name.split(".", 1)[0]
            if alias.name == "collections.abc":
                # Issue #412: `collections.abc` is annotation-only like
                # `typing`. `import collections.abc as abc` binds the erased
                # module itself; the plain spelling binds `collections` the
                # way `import collections` does, and `_resolve_module` reads
                # `collections.abc.X` through it as an erased member.
                if alias.asname:
                    self.bindings[alias.asname] = Binding("erased", alias.name, "", False)
                    continue
                if root in self.bindings:
                    continue
                alias = ast.alias(name=root)
            if alias.name in _ERASED_MODULES:
                # A dotted annotation-only module (`pyscriptc._annotations`,
                # issue #1306): the whole name is the erased module, so both
                # the plain and the aliased spelling bind it under the name
                # the source spells, and member reads resolve as erased.
                self.bindings[alias.asname or root] = Binding("erased", alias.name, "", False)
                continue
            if root in _ERASED_MODULES:
                self.bindings[alias.asname or root] = Binding("erased", root, "", False)
                continue
            if self._bind_ffi(alias.name, alias.asname or root):
                continue
            if self._is_own_package(alias.name) or self._is_program_module(alias.name):
                self._bind_own_import(alias, stmt, fences)
                continue
            if alias.name.split(".", 1)[0] in PACK_MODULES:
                bound_name = alias.name
                self.bindings[alias.asname or alias.name] = Binding("module", bound_name, "", False)
                self._note_module(bound_name)
                continue
            status = module_status(alias.name)
            if status is None:
                # boxed:begin
                route = self._island_route(alias.name)
                if route == "refuse":
                    fences.append(
                        Fence(
                            "PS2002",
                            _dep_lane_hint(
                                alias.name,
                                f"import `{alias.name.split('.', 1)[0]}` is refused by the `imports` policy",
                            ),
                            span_of(stmt, self.filename),
                            None,
                        )
                    )
                    continue
                if route == "island":
                    parts = alias.name.split(".")
                    if alias.asname or len(parts) == 1:
                        bound = alias.asname or parts[0]
                        module = alias.name
                        rooted = False
                    else:
                        bound = parts[0]
                        module = parts[0]
                        rooted = True
                    tset(self.bindings, bound, Binding("island", module, "", False, rooted=rooted))
                    self._note_island_import(alias.name)
                    continue
                # boxed:end
                fences.append(
                    Fence(
                        "PS2002",
                        self._import_fence_message(alias.name),
                        span_of(stmt, self.filename),
                        None,
                    )
                )
                continue
            parts = alias.name.split(".")
            if alias.asname or len(parts) == 1:
                bound = alias.asname or parts[0]
                rooted = False
            else:
                bound = parts[0]
                rooted = True
            tset(self.bindings, bound, Binding("module", alias.name, "", status == "queued", rooted=rooted))
            self._note_module(alias.name)

    def _bind_from(self, stmt: ast.ImportFrom, fences: list[Fence]) -> None:
        if stmt.module in _ERASED_MODULES and not stmt.level:
            for alias in stmt.names:
                if alias.name == "*":
                    fences.append(Fence("PS2002", "star import is not lowered", span_of(stmt, self.filename), None))
                    continue
                self.type_aliases[alias.asname or alias.name] = alias.name
            return
        if stmt.module == "__future__" and not stmt.level:
            for alias in stmt.names:
                if alias.name not in _FUTURE_OK:
                    fences.append(
                        Fence(
                            "PS2002",
                            f"__future__ import {alias.name} is not a type import",
                            span_of(stmt, self.filename),
                            None,
                        )
                    )
            return
        if stmt.level or not stmt.module:
            if self.package is None:
                fences.append(
                    Fence(
                        "PS2002",
                        "relative import needs project mode; use pyscriptc build",
                        span_of(stmt, self.filename),
                        None,
                    )
                )
                return
            self._bind_package_import(stmt, fences)
            return
        if self._is_own_package(stmt.module) or self._is_program_module(stmt.module):
            self._bind_own_from(stmt, fences)
            return
        if canonical_module(stmt.module) in PACK_MODULES:
            for alias in stmt.names:
                local = alias.asname or alias.name
                if member_callable(stmt.module, alias.name):
                    tset(self.bindings, local, Binding("func", stmt.module, alias.name, False))
                    self._note_module(stmt.module)
                    continue
                fences.append(
                    Fence(
                        "PS2001",
                        f"{stmt.module}.{alias.name} is not in the lowered subset of {stmt.module}",
                        span_of(stmt, self.filename),
                        None,
                    )
                )
            return
        status = module_status(stmt.module)
        if status is None:
            # boxed:begin
            route = self._island_route(stmt.module)
            if route == "refuse":
                fences.append(
                    Fence(
                        "PS2002",
                        _dep_lane_hint(
                            stmt.module,
                            f"import `{stmt.module.split('.', 1)[0]}` is refused by the `imports` policy",
                        ),
                        span_of(stmt, self.filename),
                        None,
                    )
                )
                return
            if route == "island":
                for alias in stmt.names:
                    if alias.name == "*":
                        fences.append(Fence("PS2002", "star import is not lowered", span_of(stmt, self.filename), None))
                        continue
                    local = alias.asname or alias.name
                    tset(self.bindings, local, Binding("island_member", stmt.module, alias.name, False))
                self._note_island_import(stmt.module)
                return
            # boxed:end
            for alias in stmt.names:
                if alias.name == "*":
                    continue
                # The refused import still says where the name came from, so
                # the class-base census can name the library a refused base
                # belongs to (issue #1313).
                self.refused_imports[alias.asname or alias.name] = stmt.module
            fences.append(
                Fence(
                    "PS2002",
                    self._import_fence_message(stmt.module),
                    span_of(stmt, self.filename),
                    None,
                )
            )
            return
        # Aliased spellings (os.path -> posixpath) bind against the canonical
        # table so later calls reach the lowered rows under the real module.
        module = canonical_module(stmt.module)
        manifest = self._ffi_module(module)
        for alias in stmt.names:
            if alias.name == "*":
                fences.append(Fence("PS2002", "star import is not lowered", span_of(stmt, self.filename), None))
                continue
            if manifest is not None:
                if manifest.function(alias.name) is not None:
                    self.bindings[alias.asname or alias.name] = Binding("func", module, alias.name, False)
                    continue
                if manifest.handle(alias.name) is not None:
                    # A handle binds as a type name: annotations on it lower
                    # to the opaque ptr path (`from demo import Conn` then
                    # `c: Conn`). It is not a value (issue #224).
                    self.bindings[alias.asname or alias.name] = Binding(
                        "handle", module, alias.name, False, handle_type(alias.name)
                    )
                    continue
                if manifest.const(alias.name) is not None:
                    typ = type_ir(manifest.const(alias.name).type, manifest.handle_names)
                    self.bindings[alias.asname or alias.name] = Binding("const", module, alias.name, False, typ)
                    continue
                fences.append(
                    Fence(
                        "PS2001",
                        f"{module}.{alias.name} is not in the FFI manifest of {module}",
                        span_of(stmt, self.filename),
                        None,
                    )
                )
                continue
            local = alias.asname or alias.name
            if status == "queued":
                tset(self.bindings, local, Binding("func", module, alias.name, True))
                continue
            if module == "math" and (math_function(alias.name) is not None or alias.name in MATH_ROW_BINDABLE):
                row = math_function(alias.name)
                returns = tacc(row, "return") if row is not None else MATH_ROW_RETURNS[alias.name]
                tset(self.bindings, local, Binding("func", module, alias.name, False, returns))
                continue
            if module == "math" and alias.name in MATH_CONSTANTS:
                tset(self.bindings, local, Binding("const", module, alias.name, False, {"kind": "float"}))
                continue
            if wave_function(module, alias.name) is not None or alias.name in SPECIAL_FUNCTIONS.get(
                module, frozenset()
            ):
                tset(self.bindings, local, Binding("func", module, alias.name, False))
                self._note_module(module)
                continue
            constant = module_constant(module, alias.name)
            if constant is not None:
                tset(self.bindings, local, Binding("const", module, alias.name, False, constant[1]))
                continue
            class_const = class_constant(module, alias.name)
            if class_const is not None:
                # A class-typed constant value (`from datetime import UTC`):
                # the read is the runtime record accessor, exactly the
                # attribute spelling `datetime.UTC` lowers to.
                tset(self.bindings, local, Binding("const", module, alias.name, False, type_to_dict(class_const[0])))
                continue
            if member_callable(module, alias.name):
                tset(self.bindings, local, Binding("func", module, alias.name, False))
                self._note_module(module)
                continue
            child = f"{module}.{alias.name}"
            child_status = module_status(child)
            if child_status is not None:
                tset(self.bindings, local, Binding("module", child, "", child_status == "queued"))
                self._note_module(child)
                continue
            # The member is outside the lowered subset. Record where the name
            # came from so a later use (a decorator) still names the stdlib
            # member (issue #732): the behavior-synthesizing guard reads this
            # table for a `from functools import lru_cache` spelling.
            tset(self.stdlib_imports, local, (module, alias.name))
            fences.append(
                Fence(
                    "PS2001",
                    f"{module}.{alias.name} is not in the lowered subset of {module}",
                    span_of(stmt, self.filename),
                    None,
                )
            )

    def _bind_package_import(self, stmt: ast.ImportFrom, fences: list[Fence]) -> None:
        if self.program and not self.is_package and not thas(self.module_name, "."):
            # A program's plain sibling module is not a package: CPython
            # refuses a relative import there ("attempted relative import
            # with no known parent package"). Import the sibling by name.
            fences.append(
                Fence(
                    "PS2002",
                    f"relative import in {self.module_name} has no parent package; import the module by name",
                    span_of(stmt, self.filename),
                    None,
                )
            )
            return
        base = _package_base(self.module_name, self.is_package, stmt.level)
        if base is None:
            fences.append(Fence("PS2002", "relative import is not lowered", span_of(stmt, self.filename), None))
            return
        if stmt.module:
            module = ".".join([*base, *stmt.module.split(".")]) if base else stmt.module
            if self.program and module != self.module_name and self._export_lookup(module, None) is not None:
                # CPython runs the imported module's body before the first
                # member binds, and the injected init call is spelled with
                # the leaf name (`data.__init__()` for `from .data import x`).
                # The leaf binds here so the call resolves - the same
                # compiler-internal addition `_bind_own_from` makes for the
                # absolute spelling (issue #1890).
                self._bind_pkg_module(module.split(".")[-1], module, stmt, fences)
            for alias in stmt.names:
                if alias.name == "*":
                    self._bind_star(module, stmt, fences)
                    continue
                self._bind_one_export(module, alias.name, alias.asname or alias.name, stmt, fences)
            return
        for alias in stmt.names:
            if alias.name == "*":
                fences.append(Fence("PS2002", "star import is not lowered", span_of(stmt, self.filename), None))
                continue
            local = alias.asname or alias.name
            child = ".".join([*base, alias.name]) if base else alias.name
            if self._export_lookup(child, None) is not None:
                self._bind_pkg_module(local, child, stmt, fences)
                continue
            owner = ".".join(base)
            if owner and self._export_lookup(owner, alias.name) is not None:
                if owner != self.module_name and self.program and self._export_lookup(owner, None) is not None:
                    # CPython runs the owner package's body before this
                    # import completes; the init call needs the name bound.
                    self._bind_pkg_module(owner.split(".")[-1], owner, stmt, fences)
                self._bind_one_export(owner, alias.name, local, stmt, fences)
                continue
            fences.append(
                Fence(
                    "PS2002",
                    f"{child} is not a module in this package",
                    span_of(stmt, self.filename),
                    None,
                )
            )

    def _bind_pkg_module(self, local: str, module: str, stmt: ast.AST, fences: list[Fence]) -> None:
        existing = self.bindings.get(local)
        if existing is not None and existing.kind == "pkg" and existing.module == module:
            # The same module imported twice under the same name: CPython
            # keeps one binding, and so does this.
            return
        if local in self.bindings or local in self.constants or local in self.declared:
            fences.append(Fence("PS2002", f"{local} is already bound", span_of(stmt, self.filename), None))
            return
        tset(self.bindings, local, Binding("pkg", module, "", False))
        self.declared.add(local)

    def _bind_own_import(self, alias: ast.alias, stmt: ast.Import, fences: list[Fence]) -> None:
        root = alias.name.split(".", 1)[0]
        if alias.asname:
            if self._export_lookup(alias.name, None) is None:
                fences.append(
                    Fence(
                        "PS2002",
                        f"{alias.name} is not a module in this package",
                        span_of(stmt, self.filename),
                        None,
                    )
                )
                return
            self._bind_pkg_module(alias.asname, alias.name, stmt, fences)
            return
        if self._export_lookup(root, None) is None or (
            alias.name != root and self._export_lookup(alias.name, None) is None
        ):
            missing = alias.name if alias.name != root else root
            fences.append(
                Fence(
                    "PS2002",
                    f"{missing} is not a module in this package",
                    span_of(stmt, self.filename),
                    None,
                )
            )
            return
        self._bind_pkg_module(root, root, stmt, fences)

    def _bind_own_from(self, stmt: ast.ImportFrom, fences: list[Fence]) -> None:
        module = stmt.module or ""
        if self.program and module and module != "__main__":
            # A program's `from pkg import x` runs pkg's body before it binds
            # x, and that body's call is spelled `pkg.__init__()`: the module
            # name is bound here (CPython keeps the module object reachable
            # the same way; the name itself is this compiler's one addition).
            head = module.split(".")[0]
            self._bind_pkg_module(head, head, stmt, fences)
        for alias in stmt.names:
            if alias.name == "*":
                # `from pkg.mod import *` binds the module's public names,
                # the same set the export table records.
                self._bind_star(module, stmt, fences)
                continue
            local = alias.asname or alias.name
            child = f"{module}.{alias.name}"
            if self._export_lookup(child, None) is not None:
                self._bind_pkg_module(local, child, stmt, fences)
                continue
            if self._export_lookup(module, None) is not None:
                if (
                    module != self.module_name
                    and self._export_lookup(child, None) is not None
                    and self._export_lookup(module, alias.name) is None
                ):
                    # CPython's submodule fallback: `from pkg.sub import blob`
                    # with no `blob` export in `pkg.sub` imports the module
                    # `pkg.sub.blob` and binds it. The import runs the
                    # submodule's body, so the unit must be kept too.
                    self._bind_pkg_module(local, child, stmt, fences)
                    continue
                self._bind_one_export(module, alias.name, local, stmt, fences)
                continue
            fences.append(
                Fence(
                    "PS2002",
                    f"{module} is not a module in this package",
                    span_of(stmt, self.filename),
                    None,
                )
            )

    def _note_module(self, module: str) -> None:
        if module == "re" or module.startswith("re."):
            if module_status("re") == "lowered":
                self.synthetics.add("Pattern")
                self.synthetics.add("Match")
        if module == "urllib" or module == "urllib.parse" or module.startswith("urllib."):
            if module_status("urllib.parse") == "lowered":
                self.synthetics.add("SplitResult")
                self.synthetics.add("ParseResult")
        if module == "urllib.request" and module_status("urllib.request") == "lowered":
            self.synthetics.add("HttpRequest")
            self.synthetics.add("HttpResponse")
        if module == "urllib.error" and module_status("urllib.error") == "lowered":
            self.synthetics.add("HTTPError")
            self.synthetics.add("URLError")
        if module == "json" and module_status("json") == "lowered":
            # `except json.JSONDecodeError` names the class the json runtime
            # raises; the runtime looks the code up by name (issue #1246).
            self.synthetics.add("JSONDecodeError")
        if module == "http.server" and module_status("http.server") == "lowered":
            # The handler base class (issue #1270): the user's handler
            # extends it, so it is a lowered class and not a synthetic one
            # (a synthetic class cannot be a base). It carries the
            # request-backed fields the handler reads.
            self._install_http_handler_base()
        for name, classes in MODULE_CLASSES.items():
            if module == name or module.startswith(name + "."):
                if module_status(name) == "lowered":
                    self.synthetics.update(classes)

    def _install_http_handler_base(self) -> None:
        """The http.server handler base class (issue #1270).

        `BaseHTTPRequestHandler` is a base class, not a value: the user's
        handler extends it, so it is a lowered class and not a synthetic
        one (the lowering fences "subclassing a stdlib type"). It carries
        the request-backed fields the handler reads (`path`, `headers`,
        `rfile`, `wfile`) and the request context they read through, plus
        the three response methods the surface answers (`send_response`,
        `send_header`, `end_headers`). The methods' bodies are emitted by
        the class lowering itself: each one is a runtime call over the
        instance's `_request` / `_response` records, so `install_http_
        handler_methods` spells them after the base and the subclass both
        exist.
        """
        if tget(self.classes, "BaseHTTPRequestHandler") is not None:
            return
        fields = [
            {"name": "path", "type": {"kind": "str"}},
            {"name": "headers", "type": {"kind": "class", "name": "HttpServerHeaders"}},
            {"name": "rfile", "type": {"kind": "class", "name": "HttpServerReader"}},
            {"name": "wfile", "type": {"kind": "class", "name": "HttpServerWriter"}},
            {"name": "_request", "type": {"kind": "class", "name": "HttpServerRequest"}},
            {"name": "_response", "type": {"kind": "class", "name": "HttpServerResponse"}},
        ]
        tset(
            self.classes,
            "BaseHTTPRequestHandler",
            {
                "fields": fields,
                "own_fields": list(fields),
                "methods": {},
                "method_kind": {},
                "method_owner": {},
                "base": None,
            },
        )
        self.declared.add("BaseHTTPRequestHandler")


def _dep_lane_hint(module: str, message: str) -> str:
    """The fence message for an import that names a locked dependency.

    A dependency on a lane the compiler cannot take (issue #398) is refused
    with the distribution and the lane hint, so the user knows which
    dependency refused and what would unblock it. With the #408 map, the
    key is the recorded import name, not the distribution name read as a
    module: `import yaml` names PyYAML. An unknown distribution is named as
    `unknown` rather than guessed; any other import keeps today's message.
    """

    lanes = dep_lanes()
    if not lanes:
        return message
    head = module.split(".", 1)[0]
    entry = lanes.get(head)
    if entry is None:
        return message
    if tget(entry, "importNames") == "unknown":
        return (
            f"{message} ({tacc(entry, 'distribution')} is locked,"
            f" on the {tacc(entry, 'lane')} lane: {tacc(entry, 'hint')})"
        )
    if tget(entry, "ambiguous"):
        return f"{message} ({tacc(entry, 'ambiguous')} both provide {head}; lock only one)"
    return (
        f"{message} ({tacc(entry, 'distribution')} provides {head},"
        f" on the {tacc(entry, 'lane')} lane: {tacc(entry, 'hint')})"
    )
