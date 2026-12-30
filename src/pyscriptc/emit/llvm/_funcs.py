"""Function and entry-point emission: the function prologue, the locals
frame, the `main` entry and the exception registrations.
"""

from __future__ import annotations

from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.emit._immortal import constant_str_binding_facts
from pyscriptc.emit._ir import (
    _const_bool,
    _const_text,
    _elem_size,
    _entry_span,
    _flag_of,
    _fn_symbol,
    _has,
    _ir_const_value,
    _items,
    _llvm_type,
    _memory_type,
    _name_list,
    _none_type,
    _opt_default,
    _opt_int,
    _opt_record,
    _opt_span,
    _opt_str,
    _opt_str_or_none,
    _prepare_arg,
    _return_type,
    _safe,
    _span_of,
    _str_map,
    _type_of,
)
from pyscriptc.emit.llvm._base import EmitterBase
from pyscriptc.emit.llvm._stmts import dict_to_dict
from pyscriptc.errors import FitError, IRError
from pyscriptc.tacc import tacc, tset
from pyscriptc.tirserde import dict_to_node, dict_to_type, node_to_dict


class FuncsMixin(EmitterBase):
    def _type_kind(self, typ: Any) -> str:
        """The kind tag of a type record, read through the typed `T` record.

        The `T` record is the typed spelling of a type dict: `dict_to_type`
        turns the dict into the record and the record's `kind` field is the
        tag the `_llvm_type` family dispatches on. The parameter is `Any` so
        the record (not the dict) crosses the boundary: the shape lives in
        the record, never in a raw `["kind"]` read here.

        A method, not a module-level function: the subset lowers a method
        call on a lowered class but not a call to a module-level function
        whose signature it cannot prove, so a module-level helper would
        fence every call site.
        """
        record: Any = dict_to_type(typ)
        if isinstance(record, dict):
            kind = record.get("kind", "")
            return kind if isinstance(kind, str) else ""
        kind: str = record.kind
        return kind

    def _type_flags(self, typ: Any) -> int:
        """The marker bits of a type record (the island and handle flags).

        The `T` record carries the extra keys a type dict can spell as bits
        in its `flags` word; the reader returns the word so the caller can
        mask it. A method for the reason `_type_kind` documents.
        """
        record: Any = dict_to_type(typ)
        if isinstance(record, dict):
            return 0
        flags: int = record.flags
        return flags

    def _type_dict(self, typ: Any) -> dict[str, Any]:
        """The type dict a `T` record spells, for the `_llvm_type` family.

        The ABI helpers still read the dict spelling; the shape lives in
        the serializer round trip, never in a raw `["type"]` read here. A
        method for the reason `_type_kind` documents.
        """
        out: Any = dict_to_type(typ)
        return out

    def _kind_of(self, node: Any) -> str:
        """The kind tag of a typed node, or of the plain dict the escape
        hatch kept whole (a call with payload keys the typed record has no
        slot for — print's `sep`/`end`, the island call's slots, sys.exit's
        `exitMessage`).

        The dict form is the documented escape hatch: `tirserde.dict_to_node`
        keeps such a call whole so the round trip stays lossless, so the
        typed record genuinely cannot carry its payload. Its `kind` still
        reads here, because the tag itself is the one shape both spellings
        agree on. A method for the reason `_type_kind` documents.
        """
        if isinstance(node, dict):
            kind: Any = tacc(node, "kind")
            return kind if isinstance(kind, str) else ""
        kind_tag: str = node.kind
        return kind_tag

    def _param_reg(self, name: str) -> str:
        # LLVM values and block labels share the per-function namespace, so
        # a parameter named `entry` collides with the entry block at
        # assembly time (#1901). Parameter registers carry a prefix the
        # block labeler never emits.
        return _safe("pv_" + name)

    def _optional_cell_type(self, typ: dict[str, Any]) -> bool:
        """Whether `typ` is the compiler's tagged optional heap cell."""
        kind_value: Any = typ["kind"]
        if not isinstance(kind_value, str) or kind_value != "class":
            return False
        if "optional" not in typ:
            return False
        optional_value: Any = typ["optional"]
        return isinstance(optional_value, bool) and optional_value

    def _optional_context_allowed(self, parent_kind: str, key: str, parent: Any, targets: set[str]) -> bool:
        """Whether an optional-typed node in this parent position stays local.

        Stores and reads are the safe positions: the slot machinery owns the
        stored reference, while attribute/tag truth and comparisons only
        borrow the cell. Anything else is treated as an escape and leaves the
        whole function in the historical leak-safe uncounted lane.
        """
        if not isinstance(parent, dict):
            return False
        if parent_kind == "assign" and key == "value":
            target: Any = parent["target"]
            if not isinstance(target, str):
                return False
            return target in targets
        if parent_kind == "attr" and key == "value":
            name: Any = parent["name"]
            return isinstance(name, str) and name in {"_tag", "_val"}
        if parent_kind == "compare" and key in {"left", "right"}:
            return True
        if parent_kind == "setattr" and key == "object":
            return True
        return False

    def _optional_call_borrow_mode(self, node: Any) -> str:
        """How a call treats its arguments: terminal borrow, transparent borrow, or neither."""
        if not isinstance(node, dict):
            return ""
        callee: Any = node["callee"]
        if not isinstance(callee, dict):
            return ""
        callee_kind: Any = callee["kind"]
        if not isinstance(callee_kind, str):
            return ""
        if callee_kind != "builtin" and callee_kind != "module":
            return ""
        callee_name: Any = callee["name"]
        if not isinstance(callee_name, str):
            return ""
        if callee_kind == "builtin" and callee_name == "print":
            return "terminal"
        if callee_kind != "module":
            return ""
        if callee_name == "dyn.str":
            return "transparent"
        if callee_name == "dyn.eq" or callee_name == "dyn.bool":
            return "terminal"
        return ""

    def _optional_escape_node(
        self, node: Any, parent_kind: str, key: str, parent: Any, targets: set[str], borrow_context: str
    ) -> bool:
        """Whether one node keeps every optional cell in the local-slot lane."""
        if isinstance(node, list):
            for child in node:
                if not self._optional_escape_node(child, parent_kind, key, parent, targets, borrow_context):
                    return False
            return True
        if not isinstance(node, dict):
            return True
        kind: str = ""
        if "kind" in node:
            kind_value: Any = node["kind"]
            if isinstance(kind_value, str):
                kind = kind_value
        if kind == "return" and "suspend" in node:
            suspend_value: Any = node["suspend"]
            if isinstance(suspend_value, bool) and suspend_value:
                return False
        if "type" in node:
            typ: Any = node["type"]
            if isinstance(typ, dict) and self._optional_cell_type(typ):
                if kind == "call":
                    if "callee" not in node:
                        return False
                    callee: Any = node["callee"]
                    callee_kind: str = ""
                    if isinstance(callee, dict) and "kind" in callee:
                        callee_kind_value: Any = callee["kind"]
                        if isinstance(callee_kind_value, str):
                            callee_kind = callee_kind_value
                    if callee_kind != "class":
                        return False
                if not self._optional_context_allowed(parent_kind, key, parent, targets):
                    return False
        if kind == "attr" and "name" in node:
            attr_name_value: Any = node["name"]
            if isinstance(attr_name_value, str) and attr_name_value == "_val" and "value" in node:
                object_node: Any = node["value"]
                if isinstance(object_node, dict) and "type" in object_node:
                    object_type: Any = object_node["type"]
                    if isinstance(object_type, dict) and self._optional_cell_type(object_type):
                        # The payload borrow is sound only while the shell is
                        # provably alive. The sqlite narrowing shape subscripts it
                        # inside the same expression; an assignment, call boundary
                        # or container store would let the payload outlive the
                        # shell without its own reference.
                        if not (parent_kind == "subscript" and key == "value"):
                            return False
                        if not isinstance(parent, dict):
                            return False
                        if "type" not in parent:
                            return False
                        parent_type: Any = parent["type"]
                        parent_kind_name: str = ""
                        if isinstance(parent_type, dict) and "kind" in parent_type:
                            parent_kind_value: Any = parent_type["kind"]
                            if isinstance(parent_kind_value, str):
                                parent_kind_name = parent_kind_value
                        if parent_kind_name in {"bool", "int", "float"}:
                            pass
                        elif parent_kind_name != "dynval" or borrow_context != "borrowed":
                            return False
        for child_key, child in node.items():
            if child_key == "type":
                continue
            child_borrow_context: str = ""
            if kind == "call" and child_key == "args":
                borrow_mode: str = self._optional_call_borrow_mode(node)
                if borrow_mode == "terminal":
                    child_borrow_context = "borrowed"
                elif borrow_mode == "transparent" and borrow_context == "borrowed":
                    child_borrow_context = "borrowed"
            elif kind == "subscript" and child_key == "value" and borrow_context == "borrowed":
                child_borrow_context = "borrowed"
            elif kind == "assign" and child_key == "value":
                target_value: Any = node["target"] if "target" in node else ""
                if isinstance(target_value, str) and (
                    target_value.startswith(".ps_printarg") or target_value.startswith(".ps_printkw")
                ):
                    # The print evaluation pin is a transient borrow: print
                    # consumes it in the next call and the pin never retains
                    # or releases the payload. Treating it as an assignment
                    # escape would disable the optional-cell counting lane.
                    child_borrow_context = "borrowed"
            if isinstance(child, (dict, list)):
                if not self._optional_escape_node(child, kind, child_key, node, targets, child_borrow_context):
                    return False
        return True

    def _optional_escape_scan(self, body: Any, targets: set[str]) -> bool:
        """True when no optional cell in `body` escapes the local-slot lane."""
        plain_body: Any = node_to_dict(body)
        return self._optional_escape_node(plain_body, "", "", {}, targets, "")

    def _counted_optional_shells(self, fn: dict[str, Any]) -> set[str]:
        """The optional-cell slots admitted to direct-emitter ownership.

        The admission is deliberately conservative: optional parameters,
        returns, closure captures and module-entry bindings stay uncounted,
        and one escaping use anywhere in the body disables the whole
        function. Inside the admitted lane every value is produced by a
        constructor temporary or copied between slots, so construction
        transfer plus retain-at-store is balanced by rebind and scope-exit
        releases.
        """
        name: str = _opt_str(fn, "name")
        if name == "__entry__" or name.endswith(".__entry__"):
            return set()
        if self._optional_cell_type(_return_type(fn)):
            return set()
        optional_names: set[str] = set()
        for param in _items(fn, "params"):
            if self._optional_cell_type(_type_of(param)):
                return set()
        for item in _items(fn, "env"):
            if self._optional_cell_type(_type_of(item)):
                return set()
        boxed: set[str] = set(_name_list(fn, "boxed"))
        for local in _items(fn, "locals"):
            local_type: dict[str, Any] = _type_of(local)
            if not self._optional_cell_type(local_type):
                continue
            local_name: str = _opt_str(local, "name")
            if local_name in boxed:
                return set()
            optional_names.add(local_name)
        if not optional_names:
            return set()
        if "body" in fn:
            body_value: Any = fn["body"]
            if not self._optional_escape_scan(body_value, optional_names):
                return set()
        return optional_names

    def _constant_str_binding_facts(
        self, fn: dict[str, Any], boxed: set[str]
    ) -> dict[str, tuple[int, int] | None]:
        return constant_str_binding_facts(fn, boxed)

    def emit_function(self, fn: dict[str, Any]) -> None:
        return_type: dict[str, Any] = _return_type(fn)
        ret_kind: str = self._type_kind(return_type)
        ret: str = _llvm_type(return_type)
        # Env-first functions (nested defs and lambdas) take the caller's env
        # cell array as a leading `ptr %env` and bind those slots by pointer.
        params: list[dict[str, Any]] = _items(fn, "params")
        plist: list[str] = []
        for p in params:
            ptype: dict[str, Any] = _type_of(p)
            pname: str = _opt_str(p, "name")
            plist.append(f"{_llvm_type(ptype)} %{self._param_reg(pname)}")
        if _has(fn, "env"):
            plist.insert(0, "ptr %env")
        fn_name: str = _opt_str(fn, "name")
        symbol: str = _fn_symbol(fn_name)
        # In library mode only pyscriptc_main is exported; every other
        # definition is hidden, so an app link does not inherit the whole
        # module namespace. In binding mode, definition symbols remain visible.
        visibility: str = "hidden " if (self.library and not self.binding) else ""
        define: str = f"define {visibility}{ret} @{symbol}({', '.join(plist)})"
        dwarf = self.dwarf
        if dwarf is not None:
            fn_span: dict[str, Any] = _span_of(fn)
            dwarf.enter_function(fn_name, symbol, fn_span, params, return_type, env=_has(fn, "env"))
            define += f" !dbg !{dwarf.current_subprogram}"
        self.out.append(f"{define} {{")
        self._reset_function()
        self.block("entry")
        self.optional_shell_slots = self._counted_optional_shells(fn)
        self._declare_params(fn)
        self.slot_order = []
        self.slot_types = {}
        boxed: set[str] = set(_name_list(fn, "boxed"))
        self.constant_str_slots = self._constant_str_binding_facts(fn, boxed)
        for local in _items(fn, "locals"):
            local_name: str = _opt_str(local, "name")
            local_type: dict[str, Any] = _type_of(local)
            if self._type_kind(local_type) == "none":
                # None is not a runtime value. The local is the singleton, so it has no slot.
                tset(self.slots, local_name, ("", local_type))
                continue
            if local_name in boxed:
                # Captured by a nested callable: the env stores a pointer to
                # this storage, so it must outlive the frame.
                self.needed.add("alloc")
                ptr: str = self._call_ret("ptr", "ps_alloc", [f"i64 {_elem_size(local_type)}"])
            else:
                ptr = self.tmp()
                self.line(f"{ptr} = alloca {_memory_type(local_type)}")
                # boxed:begin
                if self._type_flags(local_type) & (_ir.F_TMARK_ISLAND | _ir.F_TMARK_HANDLE):
                    self.line(f"store ptr null, ptr {ptr}")
                # boxed:end
                if self._type_kind(local_type) in {"str", "bytes"}:
                    # The rc-word discipline (stage 2 of #2337) decrefs the
                    # previous backing on rebind; the first store must find a
                    # null pair so the release is a no-op rather than a free
                    # of uninitialised memory.
                    len_z = self.tmp()
                    data_z = self.tmp()
                    self.line(f"{len_z} = getelementptr %ps.buf, ptr {ptr}, i32 0, i32 0")
                    self.line(f"store i64 0, ptr {len_z}")
                    self.line(f"{data_z} = getelementptr %ps.buf, ptr {ptr}, i32 0, i32 1")
                    self.line(f"store ptr null, ptr {data_z}")
                if local_name in self.optional_shell_slots:
                    self.line(f"store ptr null, ptr {ptr}")
            tset(self.slots, local_name, (ptr, local_type))
            self.slot_order.append(local_name)
            tset(self.slot_types, local_name, local_type)
        env_items: list[dict[str, Any]] = _items(fn, "env")
        for index in range(len(env_items)):
            item: dict[str, Any] = env_items[index]
            ptr = self._load_env_ptr("%env", index)
            item_name: str = _opt_str(item, "name")
            item_type: dict[str, Any] = _type_of(item)
            tset(self.slots, item_name, (ptr, item_type))
            self.slot_order.append(item_name)
            tset(self.slot_types, item_name, item_type)
        self.ret_llvm = None if ret_kind == "none" else _llvm_type(return_type)
        self.ret_ptr = None if self.ret_llvm is None else self._alloca(self.ret_llvm)
        self.flow_ptr = self._alloca("i32")
        for param in params:
            param_name: str = _opt_str(param, "name")
            self.store(param_name, f"%{self._param_reg(param_name)}")
        self.emit_body(_items(fn, "body"))
        if not self.terminated:
            if ret_kind == "none":
                self._emit_scope_exit_decrefs(optional_only=True)
                self.line("ret void")
            else:
                self.line("unreachable")
        self._flush_allocas()
        self.out.append("}")
        self.out.append("")
        if dwarf is not None:
            dwarf.exit_function()

    def emit_main(self, name: str, args: list[Any], library: bool = False, module_inits: bool = False) -> None:
        fn: dict[str, Any] | None = _opt_record(self.functions, name)
        if fn is None:
            # The units-merge path prefixes a unit's functions with the unit
            # name (`__main__.python_heavy`), while `--call` spells the
            # function the way the source does. Resolve through the entry
            # unit's prefix first, then a single unambiguous suffix match:
            # the operator means the function their script defines, in the
            # spelling their source uses (issue #2013).
            fn = _opt_record(self.functions, f"__main__.{name}")
        if fn is None:
            matches = [key for key in self.functions if key.endswith(f".{name}")]
            if len(matches) == 1:
                fn = self.functions[matches[0]]
        if fn is None:
            raise IRError(f"no function {name} to call")
        params: list[dict[str, Any]] = _items(fn, "params")
        if len(args) > len(params):
            raise FitError(f"{name} expects {len(params)} argument(s), got {len(args)}")
        filled: list[Any] = list(args)
        for param in params[len(args) :]:
            default: dict[str, Any] | None = _opt_default(param)
            if default is None or self._kind_of(dict_to_node(default)) != "const":
                raise FitError(f"{name} expects {len(params)} argument(s), got {len(args)}")
            default_type: dict[str, Any] = _type_of(default)
            if self._type_kind(default_type) == "bool":
                filled.append(_ir_const_value(_type_of(param), _const_bool(default)))
            else:
                filled.append(_ir_const_value(_type_of(param), _const_text(default)))
        prepared: list[Any] = []
        for index in range(len(params)):
            param: dict[str, Any] = params[index]
            value: Any = filled[index]
            prepared.append(_prepare_arg(param, value))
        dwarf = self.dwarf
        module: dict[str, Any] = self.module
        if library:
            # The library entry: no argv, an explicit runtime init call, the
            # exception table, the module globals, then the entry function.
            # The return value is not printed: a library has no console.
            define: str = "define i32 @pyscriptc_main()"
            if dwarf is not None:
                entry_span: dict[str, Any] = _entry_span(module)
                dwarf.enter_function("pyscriptc_main", "pyscriptc_main", entry_span, [], _none_type())
                define += f" !dbg !{dwarf.current_subprogram}"
            self.out.append(f"{define} {{")
            self._reset_function()
            self.block("entry")
            fn_span: dict[str, Any] | None = _opt_span(fn)
            self.span = fn_span if dwarf is not None else None
            self._abi_decl("pyscriptc_init", "i32", [])
            self._call_void("pyscriptc_init", [])
            self._emit_exc_registrations()
            self._emit_layout_registrations()
            # boxed:begin
            self._emit_island_seed_global()
            # boxed:end
            for init in _items(module, "globals"):
                self.emit_expr(init)
            if module_inits:
                self._emit_module_inits()
            values: list[str] = []
            for index in range(len(params)):
                param = params[index]
                value = prepared[index]
                values.append(self.materialize_arg(_type_of(param), value))
            self.call_function(fn, values)
            # CPython blocks interpreter shutdown until non-daemon threads
            # finish (#2061): the entry returning is an exit path, so join
            # them here. Daemon threads still die with the process.
            self._abi_decl("ps_thread_join_nondaemon", "void", [])
            self._call_void("ps_thread_join_nondaemon", [])
            self.line("ret i32 0")
            self.out.append("}")
            self.out.append("")
            self.span = None
            if dwarf is not None:
                dwarf.exit_function()
            return
        define = f"define i32 @{self.entry_symbol}(i32 %argc, ptr %argv)"
        if dwarf is not None:
            # The process entry point is not a Python function, so it gets a
            # synthetic subprogram named `main` at the source file's line 1.
            entry_span = _entry_span(module)
            dwarf.enter_function("main", "main", entry_span, [], _none_type())
            define += f" !dbg !{dwarf.current_subprogram}"
        self.out.append(f"{define} {{")
        self._reset_function()
        self.block("entry")
        # The entry point's own instructions point at the entry function's
        # definition, so a frame in `main` names the Python line that started
        # the program rather than nothing at all.
        fn_span = _opt_span(fn)
        self.span = fn_span if dwarf is not None else None
        self._abi_decl("ps_argv_init", "void", ["i32", "ptr"])
        self._call_void("ps_argv_init", ["i32 %argc", "ptr %argv"])
        self._emit_exc_registrations()
        # The user-layout descriptor rows land before any global
        # initializer can construct a counted class instance (slice (c)
        # of the step-3 layout program).
        self._emit_layout_registrations()
        # boxed:begin
        self._emit_island_seed_global()
        # boxed:end
        for init in _items(module, "globals"):
            self.emit_expr(init)
        if module_inits:
            self._emit_module_inits()
        values = []
        for index in range(len(params)):
            param = params[index]
            value = prepared[index]
            values.append(self.materialize_arg(_type_of(param), value))
        result: str = self.call_function(fn, values)
        return_type: dict[str, Any] = _return_type(fn)
        if self._type_kind(return_type) != "none":
            self.print_value(return_type, result)
        # The normal-return exit path waits for non-daemon threads like
        # CPython does (#2061); daemon threads still die at exit.
        self._abi_decl("ps_thread_join_nondaemon", "void", [])
        self._call_void("ps_thread_join_nondaemon", [])
        self.line("ret i32 0")
        self._flush_allocas()
        self.out.append("}")
        self.out.append("")
        self.span = None
        if dwarf is not None:
            dwarf.exit_function()

    def _emit_module_inits(self) -> None:
        """The module init calls a `--call` entry skips.

        The program entry carries its own injected init calls at the import
        sites. A called function bypasses the entry, so the module bodies
        that bind global slots run here first, in the import order the
        merge recorded.
        """

        for name in _name_list(self.module, "moduleInits"):
            fn: dict[str, Any] | None = _opt_record(self.functions, name)
            if fn is None:
                continue
            self.call_function(fn, [])

    def emit_noop_library_main(self) -> None:
        """The `pyscriptc_main` of a definition-only module.

        The host still gets its entry: runtime init, the exception table and
        the globals run, then it returns 0. Keeping the symbol unconditional
        means the ABI does not depend on the script having a body.
        """
        define = "define i32 @pyscriptc_main()"
        dwarf = self.dwarf
        module: dict[str, Any] = self.module
        if dwarf is not None:
            entry_span: dict[str, Any] = _entry_span(module)
            dwarf.enter_function("pyscriptc_main", "pyscriptc_main", entry_span, [], _none_type())
            define += f" !dbg !{dwarf.current_subprogram}"
        self.out.append(f"{define} {{")
        self._reset_function()
        self.block("entry")
        self._abi_decl("pyscriptc_init", "i32", [])
        self._call_void("pyscriptc_init", [])
        self._emit_exc_registrations()
        for init in _items(module, "globals"):
            self.emit_expr(init)
        self.line("ret i32 0")
        self.out.append("}")
        self.out.append("")
        if dwarf is not None:
            dwarf.exit_function()

    # boxed:begin
    def emit_top_island(self) -> str:
        """The whole-program main of an island top level (issue #613).

        The binary carries no native user code: `main` initializes the
        runtime and the exception table, unboxes the annotated scalar
        globals after the seed, and hands the process to the island. The
        seed runs the whole module body with `__name__ = "__main__"`, so the
        script's own main guard fires island-side and `raise SystemExit(...)`
        delivers the process status through `ps_island_fail`. On `--run` the
        program directory joins `sys.path` before the seed, which
        `ps_island_init` already does from `ps_argv_get`.
        """
        dwarf = self.dwarf
        module: dict[str, Any] = self.module
        if dwarf is not None:
            entry_span: dict[str, Any] = _entry_span(module)
            dwarf.enter_function("main", "main", entry_span, [], _none_type())
        self.out.append(f"define i32 @{self.entry_symbol}(i32 %argc, ptr %argv) {{")
        self._reset_function()
        self.block("entry")
        self._abi_decl("ps_argv_init", "void", ["i32", "ptr"])
        # `pyscriptc_init` seeds an empty argv (the library-mode default);
        # the process argv overwrites it after, so the island top level sees
        # the real one (`len(sys.argv) != 2` and friends behave as under
        # CPython).
        self._abi_decl("pyscriptc_init", "i32", [])
        self._call_void("pyscriptc_init", [])
        self._call_void("ps_argv_init", ["i32 %argc", "ptr %argv"])
        self._emit_exc_registrations()
        self._emit_island_top_seed()
        self._emit_island_top_globals()
        self.line("ret i32 0")
        self._flush_allocas()
        self.out.append("}")
        self.out.append("")
        if self.dwarf is not None:
            self.dwarf.exit_function()
        return self._render()

    def _emit_island_top_seed(self) -> None:
        """The once-per-binary top-level seed: the module's own source text.

        Issue #665: the bootstrap rebases the origins and the entry
        `__file__` onto the staged data tree at run time.

        Issue #712: a program-wide island carries its module bodies as
        marshalled bytecode in two blobs beside the bootstrap. The runtime
        hands them to the bootstrap as the `__pyscriptc_seed__` module, and
        the bootstrap's finder inflates one module body per import.
        """

        source: str = _opt_str(self.module, "islandSource")
        if not source:
            raise IRError("an island top level carries no islandSource")
        # Issue #782: the precompiled code cache registers before the seed,
        # so the bootstrap's loader unmarshals instead of compiling. A blob
        # the running interpreter refuses (a different magic) is dropped by
        # the loader and the seed compiles source - slower, never wrong.
        cache_hex: str = _opt_str(self.module, "islandCodeCache")
        if cache_hex:
            cache_data: bytes = bytes.fromhex(cache_hex)
            cache_symbol: str = self.format_global("island.codecache", cache_data)
            self._abi_decl("ps_island_codecache", "void", ["i64", "ptr"])
            self._call_void("ps_island_codecache", [f"i64 {len(cache_data)}", f"ptr {cache_symbol}"])
        data: bytes = source.encode("utf-8")
        size: int = len(data)
        symbol: str = self.format_global("island.seed", data)
        path: str = _opt_str(self.module, "sourceFile")
        path_data: bytes = path.encode("utf-8")
        path_symbol: str | None = self.format_global("island.seed.path", path_data) if path_data else None
        # The `python -m pkg` shape (issue #765): the runtime keeps the
        # mirrored argv[0] (the binary path) instead of overriding it with
        # the source path, because the program bootstrap's exec'd entry
        # already sets `__file__` to the entry file path - the value CPython
        # records for `-m`. The override exists for the single-file script
        # shape, where CPython's argv[0] is the script path itself.
        program_mode: bool = _flag_of(self.module, "islandProgram")
        index_b64: str | None = _opt_str_or_none(self.module, "islandSeedIndex")
        body_b64: str | None = _opt_str_or_none(self.module, "islandSeedBody")
        if index_b64 is None or body_b64 is None:
            self._abi_decl("ps_island_top_seed", "void", ["i64", "ptr", "i64", "ptr", "i32"])
            self._call_void(
                "ps_island_top_seed",
                [
                    f"i64 {size}",
                    f"ptr {symbol}",
                    f"i64 {len(path_data)}",
                    f"ptr {path_symbol}" if path_symbol else "ptr null",
                    f"i32 {'1' if program_mode else '0'}",
                ],
            )
            return
        from base64 import b64decode

        index_blob: bytes = b64decode(index_b64)
        body_blob: bytes = b64decode(body_b64)
        index_symbol: str = self.format_global("island.seed.index", index_blob)
        body_symbol: str = self.format_global("island.seed.body", body_blob)
        self._abi_decl(
            "ps_island_top_seed_payload",
            "void",
            ["i64", "ptr", "i64", "ptr", "i64", "ptr", "i64", "ptr", "i32"],
        )
        self._call_void(
            "ps_island_top_seed_payload",
            [
                f"i64 {size}",
                f"ptr {symbol}",
                f"i64 {len(path_data)}",
                f"ptr {path_symbol}" if path_symbol else "ptr null",
                f"i64 {len(index_blob)}",
                f"ptr {index_symbol}",
                f"i64 {len(body_blob)}",
                f"ptr {body_symbol}",
                f"i32 {'1' if program_mode else '0'}",
            ],
        )

    def _emit_island_top_globals(self) -> None:
        """One unbox call per annotated scalar global, in IR order."""

        globals_map: dict[str, str] = _str_map(self.module, "islandGlobals")
        if not globals_map:
            return
        self._ensure_arg_type()
        for name, spec in globals_map.items():
            want, _, pad = str(spec).partition(":")
            data: bytes = name.encode("utf-8")
            symbol: str = self.format_global(f"island.global.{name}", data)
            self._abi_decl("ps_island_top_global", "void", ["i64", "ptr", "i32", "i32"])
            self._call_void(
                "ps_island_top_global",
                [f"i64 {len(data)}", f"ptr {symbol}", f"i32 {want}", f"i32 {pad or 0}"],
            )

    # boxed:end

    def _emit_exc_registrations(self) -> None:
        """Register the module's user exception classes with the runtime.

        The runtime keeps the parent chain, so a user class matches
        `except Exception` and `except <its builtin base>` the same way a
        builtin does. One call per class, before any user code runs.
        """

        classes: list[dict[str, Any]] = []
        for cls in _items(self.module, "classes"):
            if _flag_of(cls, "exception"):
                classes.append(cls)
        if not classes:
            return
        self.needed.add("exc")
        self._abi_decl("ps_exc_register", "void", ["i32", "i32", "ptr"])
        for cls in classes:
            value: str = self.string_value(_opt_str(cls, "name"))
            _, ptr = self._buf_parts(value)
            self._call_void(
                "ps_exc_register",
                [
                    f"i32 {_opt_int(cls, 'exc_code', 0)}",
                    f"i32 {_opt_int(cls, 'exc_parent', 0)}",
                    f"ptr {ptr}",
                ],
            )

    def _declare_params(self, fn: dict[str, Any]) -> None:
        """`llvm.dbg.value` for each parameter, at its IR name.

        Parameters are SSA values, not stack slots, so a parameter needs
        `dbg.value` rather than `dbg.declare` (and a formal-parameter DIE with
        its 1-based `arg:` index).
        """
        if self.dwarf is None:
            return
        self.needed.add("dbg")
        dwarf = self.dwarf
        fn_span: dict[str, Any] = _span_of(fn)
        params: list[dict[str, Any]] = _items(fn, "params")
        for index in range(len(params)):
            param: dict[str, Any] = params[index]
            param_type: dict[str, Any] = _type_of(param)
            param_kind: str = self._type_kind(param_type)
            if param_kind == "none":
                continue
            param_name: str = _opt_str(param, "name")
            var: int = dwarf.variable(param_name, fn_span, param_kind, index + 1)
            loc: int = dwarf.location(fn_span)
            value: str = f"{_llvm_type(param_type)} %{self._param_reg(param_name)}"
            self.out.append(
                f"  call void @llvm.dbg.value(metadata {value}, metadata !{var}, metadata !DIExpression()), !dbg !{loc}"
            )

    def emit_body(self, body: list[Any]) -> None:
        dwarf = self.dwarf
        poll = self.signal_handlers
        for stmt in body:
            if self.terminated:
                break
            # The signal safepoint (issue #1347): a handler installed through
            # `signal.signal` only records the signal in the signal context;
            # the compiled handler runs here, between statements, outside the
            # signal context. The poll is free when nothing is pending (one
            # volatile load), so a poll per statement bounds the delivery
            # delay at one statement.
            if poll:
                self._abi_decl("ps_signal_poll", "void", [])
                self._call_void("ps_signal_poll", [])
            saved: dict[str, Any] | None = self.span
            stmt_dict: dict[str, Any] = dict_to_dict(stmt)
            stmt_span: dict[str, Any] | None = _opt_span(stmt_dict)
            self.span = stmt_span if dwarf is not None else None
            self.emit_stmt(stmt_dict)
            self.span = saved

    def _emit_scope_release(self, ptr: str, object_release: bool) -> None:
        """Emit one scope-exit release for a string backing or an object shell."""
        if object_release:
            old_obj = self.tmp()
            self.line(f"{old_obj} = load ptr, ptr {ptr}")
            self._abi_decl("ps_obj_release", "void", ["ptr"])
            self.line(f"call void @ps_obj_release(ptr {old_obj})")
            return
        data_ptr = self.tmp()
        old = self.tmp()
        self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {ptr}, i32 0, i32 1")
        self.line(f"{old} = load ptr, ptr {data_ptr}")
        self.line(f"call void @ps_rt_str_release(ptr {old})")

    def _emit_scope_exit_decrefs(self, optional_only: bool = False) -> None:
        """Release the owned locals this scope is responsible for, newest first.

        Optional cells are counted only in the scanner-admitted lane; str and
        bytes backing keeps its existing direct-emitter discipline. Boxed and
        env slots stay excluded because their ownership lives in the closure
        environment. Null releases are runtime no-ops, so bindings never
        assigned cost nothing when a release is emitted."""
        if not self.slot_order:
            return
        if not optional_only:
            # Keep the direct emitter's historical ABI surface stable: a full
            # scope exit always referenced the string release helper, even in
            # a function whose slots turned out to hold no str or bytes
            # backing. The optional-only fallthrough is the new narrow path
            # and carries no such legacy declaration.
            self._abi_decl("ps_rt_str_release", "void", ["ptr"])
        for name in reversed(self.slot_order):
            if name not in self.slots:
                continue
            ptr, typ = self.slots[name]
            # Slot order carries storage-bearing slots; an outlined None slot
            # reaches this loop as a null pointer value rather than "".
            type_kind: str = self._type_kind(typ)
            release_object: bool = False
            if name in self.optional_shell_slots:
                if type_kind == "class":
                    release_object = True
            release: bool = release_object
            if not release and not optional_only:
                if type_kind == "str":
                    release = True
                if type_kind == "bytes":
                    release = True
                if name in self.constant_str_slots:
                    release = False
            if not release:
                continue
            self._emit_scope_release(ptr, release_object)

    def _emit_return(self, stmt: dict[str, Any]) -> None:
        node: Any = dict_to_node(stmt)
        expr_node: Any = node.value
        expr_type: dict[str, Any]
        if isinstance(expr_node, dict):
            # A node the typed record has no slot for keeps its dict whole
            # (the escape hatch): a suspension return carries the dict-only
            # `suspend` marker coro.py stamps after the node is built, and
            # the record round trip drops it, so its child reads as a dict.
            expr_type = tacc(expr_node, "type")
        else:
            expr_type = self._type_dict(expr_node.type)
        kind: str = self._type_kind(expr_type)
        if self.outline_depth:
            if kind != "none":
                value: str = self.emit_expr(dict_to_dict(expr_node))
                if self.ret_ptr is None or self.ret_llvm is None:
                    raise IRError("return inside try has no slot")
                self.line(f"store {self.ret_llvm} {value}, ptr {self.ret_ptr}")
            elif self._kind_of(expr_node) != "const":
                self.emit_expr(dict_to_dict(expr_node))
            if self.terminated:
                return
            # Flow 1 is a return out of the try body; flow 2 is a suspension
            # (a yield inside the try). The try callsite tells them apart: a
            # suspension skips the finally, a return runs it.
            #
            # The `suspend` marker reads from the original dict, not the
            # typed record: coro.py stamps it onto the node after the node is
            # built, and the record round trip drops it (see
            # `emit/_ir._items`).
            self.line(f"ret i32 {2 if _flag_of(stmt, 'suspend') else 1}")
        elif kind == "none":
            if self._kind_of(expr_node) != "const":
                self.emit_expr(dict_to_dict(expr_node))
            if self.terminated:
                return
            self._emit_scope_exit_decrefs()
            self.line("ret void")
        else:
            value = self.emit_expr(dict_to_dict(expr_node))
            if self.terminated:
                return
            self._emit_scope_exit_decrefs()
            self.line(f"ret {_llvm_type(expr_type)} {value}")
        self.terminated = True

    def _emit_propagated_return(self) -> None:
        if self.outline_depth:
            self.line("ret i32 1")
        elif self.ret_llvm is None:
            self._emit_scope_exit_decrefs(optional_only=True)
            self.line("ret void")
        else:
            if self.ret_ptr is None:
                raise IRError("return has no slot")
            self._emit_scope_exit_decrefs(optional_only=True)
            value = self._load(self.ret_llvm, self.ret_ptr)
            self.line(f"ret {self.ret_llvm} {value}")
        self.terminated = True

    def _emit_propagated_suspend(self) -> None:
        """Propagate a suspension out of a try body.

        Inside an outline the flow code says what happened: 1 is a return, 2 a
        suspension. The value travels in the return slot either way, so the
        two differ only in the flow code the try callsite reads.
        """
        if self.outline_depth:
            self.line("ret i32 2")
        elif self.ret_llvm is None:
            self.line("ret void")
        else:
            if self.ret_ptr is None:
                raise IRError("suspend inside try has no slot")
            value = self._load(self.ret_llvm, self.ret_ptr)
            self.line(f"ret {self.ret_llvm} {value}")
        self.terminated = True
