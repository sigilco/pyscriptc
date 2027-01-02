"""Runtime ABI emission: the `ps_*` call shapes, the class layout, the thread
and exit paths, and the `functools.partial` shims.
"""

from __future__ import annotations

from typing import Any

from pyscriptc._irnode import F_TMARK_HANDLE, F_TMARK_ISLAND
from pyscriptc.builtins import EXCEPTIONS
from pyscriptc.emit._ir import (
    _arg_type,
    _callee_name,
    _class_fields,
    _const_text,
    _counted_class_fields,
    _elem_of,
    _elem_size,
    _field_type,
    _flag_of,
    _fn_symbol,
    _island_key,
    _island_mod_def,
    _island_text,
    _island_want,
    _items,
    _key_of,
    _kind_or_none,
    _llvm_type,
    _memory_type,
    _node_args,
    _node_fn_name,
    _node_island,
    _node_island_fn,
    _node_left,
    _node_op,
    _node_right,
    _node_symbol,
    _node_thread,
    _opt_int,
    _opt_record,
    _opt_str,
    _opt_str_or_none,
    _return_type,
    _spec_bound,
    _spec_params,
    _spec_return,
    _thread_closure,
    _thread_size,
    _type_of,
    _value_of,
)
from pyscriptc.emit.llvm._base import EmitterBase
from pyscriptc.emit.llvm._runtime import _prebaked_declarations
from pyscriptc.emit.llvm._stmts import dict_to_dict
from pyscriptc.errors import IRError
from pyscriptc.stdmore import COMPARE_CLASSES
from pyscriptc.tacc import tacc, thas, tset
from pyscriptc.tirserde import dict_to_type

# The symbols `_declarations` already emits when their `needed` group is
# active. A second declaration would be an invalid LLVM redefinition.
_PREBAKED_DECLS = list(_prebaked_declarations())


class AbiMixin(EmitterBase):
    def _t_kind(self, typ: Any) -> str:
        """The kind tag of a type record, read through the typed `T` record.

        The `T` record is the typed spelling of a type dict: `dict_to_type`
        turns the dict into the record and the record's `kind` field is the
        tag the marshalling dispatches on. The parameter is `Any` so the
        record (not the dict) crosses the boundary: the shape lives in the
        record, never in a raw `["kind"]` read here (#829).

        A dict with no kind tag falls back to `"any"`: the shape is the
        kind-less wrapper (the FFI `T | None` type dict, which carries only
        `optional` and `elem`), and the dispatches that read it answer the
        catch-all the `_kind` accessor raised on. A method, not a
        module-level function, for the reason `_funcs`'s `_type_kind`
        documents: the self-host subset lowers a method call on a lowered
        class but not a call to a module-level function whose signature it
        cannot prove, so a module-level helper fences every call site.
        """
        if isinstance(typ, dict) and not thas(typ, "kind"):
            return "any"
        record: Any = dict_to_type(typ)
        kind: str = record.kind
        return kind

    def _t_name(self, typ: Any) -> str:
        """The class name of a class-typed type record, off the `T` record.

        A method for the reason `_t_kind` documents.
        """
        record: Any = dict_to_type(typ)
        name: str = record.name
        return name

    def _ensure_arg_type(self) -> None:
        line = "%ps.arg = type { i32, i32, i64, double, %ps.buf }"
        globals_lines = self.globals
        if line not in globals_lines:
            globals_lines.append(line)

    def _store_ps_arg(self, base: str, value: str, typ: dict[str, Any]) -> None:
        kind: str = self._t_kind(typ)
        code: int = {"int": 1, "float": 2}.get(kind, 0)
        fmt: bool = _flag_of(typ, "fmt")
        if code == 0:
            code = {"str": 3, "bool": 4, "bytes": 6, "dict": 7, "list": 8}.get(kind, 3) if fmt else 3
        kind_ptr = self.tmp()
        self.line(f"{kind_ptr} = getelementptr %ps.arg, ptr {base}, i32 0, i32 0")
        self.line(f"store i32 {code}, ptr {kind_ptr}")
        if kind == "int":
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 2")
            self.line(f"store i64 {value}, ptr {slot}")
            return
        if kind == "float":
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 3")
            self.line(f"store double {value}, ptr {slot}")
            return
        if kind == "bool":
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 2")
            wide = self.tmp()
            self.line(f"{wide} = zext i1 {value} to i64")
            self.line(f"store i64 {wide}, ptr {slot}")
            return
        if kind == "list":
            elem_type: dict[str, Any] = _elem_of(typ)
            elem_kind: str = self._t_kind(elem_type)
            ekind: int = {"int": 1, "float": 2, "str": 3, "bytes": 6}.get(elem_kind, 3)
            if _flag_of(typ, "vartuple"):
                # The variable-length homogeneous tuple mark rides the bit
                # above the element kind, the way the dict marks ride theirs:
                # `repr_seq_into` spells the tuple parens for it (ps_fmt.c
                # masks the bit back off for the element reads).
                ekind |= 0x100
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 2")
            self.line(f"store i64 {ekind}, ptr {slot}")
            b_ptr = self.tmp()
            self.line(f"{b_ptr} = getelementptr %ps.arg, ptr {base}, i32 0, i32 4")
            data = self.tmp()
            self.line(f"{data} = getelementptr %ps.buf, ptr {b_ptr}, i32 0, i32 1")
            self.line(f"store ptr {value}, ptr {data}")
            return
        if kind == "dict":
            value_type: dict[str, Any] = _value_of(typ)
            value_kind: str = self._t_kind(value_type)
            vkind: int = {"int": 1, "float": 2, "str": 3, "bytes": 6}[value_kind]
            # The `ordered` and `defaultdict` marks ride the two bits above
            # the value kind so `repr_map_into` spells `OrderedDict({...})`
            # and `defaultdict(<class 'int'>, {...})` (ps_fmt.c masks them
            # back off for the `%(key)s` value reads).
            if _flag_of(typ, "ordered"):
                vkind |= 0x100
            if _flag_of(typ, "defaultdict"):
                vkind |= 0x200
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 2")
            self.line(f"store i64 {vkind}, ptr {slot}")
            b_ptr = self.tmp()
            self.line(f"{b_ptr} = getelementptr %ps.arg, ptr {base}, i32 0, i32 4")
            data = self.tmp()
            self.line(f"{data} = getelementptr %ps.buf, ptr {b_ptr}, i32 0, i32 1")
            self.line(f"store ptr {value}, ptr {data}")
            return
        slot = self.tmp()
        self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 4")
        if kind in {"str", "bytes"}:
            length = self.tmp()
            ptr = self.tmp()
            self.line(f"{length} = extractvalue %ps.str {value}, 0")
            self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
            len_ptr = self.tmp()
            data_ptr = self.tmp()
            self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 0")
            self.line(f"store i64 {length}, ptr {len_ptr}")
            self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
            self.line(f"store ptr {ptr}, ptr {data_ptr}")
            return
        self.line(f"store {_llvm_type(typ)} {value}, ptr {slot}")

    # boxed:begin
    # Island trampoline marshalling (issue #553). The kind codes are
    # machine-checked against `island-boundary.json`; `pad` carries the
    # element kind for a list. They stay literal here because the one-file
    # selfpack carries Python modules, not sibling data files.
    _ISLAND_ARG_CODES = {"none": 0, "int": 1, "float": 2, "str": 3, "bool": 4, "list": 5, "bytes": 6, "dict": 8}

    def _island_code(self, typ: dict[str, Any]) -> int:
        island: bool = _flag_of(typ, "island")
        if island:
            return 7
        codes: dict[str, int] = self._ISLAND_ARG_CODES
        kind: str = self._t_kind(typ)
        return codes[kind]

    def _island_pad(self, want: dict[str, Any]) -> int:
        kind: str | None = _kind_or_none(want)
        # The optional-shape read stays on the accessor: the `want` record
        # is absent on an island call with no unmarshal type, and `_t_kind`
        # requires a record (#829 keeps `_kind_or_none` for exactly this).
        if kind == "list":
            return self._island_list_pad(want)
        if kind == "dict":
            return (self._island_code(_key_of(want)) << 16) | self._island_code(_value_of(want))
        return 0

    def _island_list_pad(self, typ: dict[str, Any]) -> int:
        # The pad lane encoding of a list element shape: the element kind in
        # the low byte, and - for a nested list - the inner pad one lane up,
        # so list[list[int]] reads 5 | (1 << 8). Nested containers are the
        # numpy 2-D construction and the 2-D tolist answer (issue #93).
        elem: dict[str, Any] = _elem_of(typ)
        code: int = self._island_code(elem)
        if not _flag_of(elem, "island") and _kind_or_none(elem) == "list":
            return code | (self._island_list_pad(elem) << 8)
        return code

    def _store_island_arg(self, base: str, value: str, typ: dict[str, Any], starred: bool = False) -> None:
        code = self._island_code(typ) | (0x100 if starred else 0)
        kind_ptr = self.tmp()
        self.line(f"{kind_ptr} = getelementptr %ps.arg, ptr {base}, i32 0, i32 0")
        self.line(f"store i32 {code}, ptr {kind_ptr}")
        kind: str = self._t_kind(typ)
        if kind == "int":
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 2")
            self.line(f"store i64 {value}, ptr {slot}")
            return
        if kind == "float":
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 3")
            self.line(f"store double {value}, ptr {slot}")
            return
        if kind == "bool":
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 2")
            wide = self.tmp()
            self.line(f"{wide} = zext i1 {value} to i64")
            self.line(f"store i64 {wide}, ptr {slot}")
            return
        if kind == "list":
            pad_ptr = self.tmp()
            self.line(f"{pad_ptr} = getelementptr %ps.arg, ptr {base}, i32 0, i32 1")
            self.line(f"store i32 {self._island_list_pad(typ)}, ptr {pad_ptr}")
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 2")
            raw = self.tmp()
            self.line(f"{raw} = ptrtoint ptr {value} to i64")
            self.line(f"store i64 {raw}, ptr {slot}")
            return
        if kind == "dict":
            pad_ptr = self.tmp()
            self.line(f"{pad_ptr} = getelementptr %ps.arg, ptr {base}, i32 0, i32 1")
            pad_val = (self._island_code(_key_of(typ)) << 16) | self._island_code(_value_of(typ))
            self.line(f"store i32 {pad_val}, ptr {pad_ptr}")
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 2")
            raw = self.tmp()
            self.line(f"{raw} = ptrtoint ptr {value} to i64")
            self.line(f"store i64 {raw}, ptr {slot}")
            return
        island: bool = _flag_of(typ, "island")
        if island:
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 2")
            raw = self.tmp()
            self.line(f"{raw} = ptrtoint ptr {value} to i64")
            self.line(f"store i64 {raw}, ptr {slot}")
            return
        if kind in {"str", "bytes"}:
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {base}, i32 0, i32 4")
            length = self.tmp()
            ptr = self.tmp()
            self.line(f"{length} = extractvalue %ps.str {value}, 0")
            self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
            len_ptr = self.tmp()
            data_ptr = self.tmp()
            self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 0")
            self.line(f"store i64 {length}, ptr {len_ptr}")
            self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
            self.line(f"store ptr {ptr}, ptr {data_ptr}")
            return
        if kind == "none":
            # Kind code 0 is None; the kind store above is the whole payload.
            return
        raise IRError(f"cannot marshal {kind} to the island")

    def _island_name(self, expr: dict[str, Any]) -> tuple[int, str]:
        island: dict[str, Any] = _node_island(expr)
        name: str = _island_text(island)
        data = name.encode("utf-8")
        return len(data), self.format_global(f"island.{name}", data)

    def _prepare_island_call_args(
        self,
        pos_values: list[str],
        pos_args: list[dict[str, Any]],
        kw_values: list[str],
        kw_args: list[dict[str, Any]],
    ) -> tuple[str, str]:
        self._ensure_arg_type()
        npos = len(pos_values)
        if npos:
            slot = self.tmp()
            self.line(f"{slot} = alloca [{npos} x %ps.arg]")
            for index in range(npos):
                base = self.tmp()
                self.line(f"{base} = getelementptr [{npos} x %ps.arg], ptr {slot}, i64 0, i64 {index}")
                starred: bool = _flag_of(pos_args[index], "island_starred")
                self._store_island_arg(base, pos_values[index], _arg_type(pos_args[index]), starred=starred)
            pos_ptr = self.tmp()
            self.line(f"{pos_ptr} = getelementptr [{npos} x %ps.arg], ptr {slot}, i64 0, i64 0")
        else:
            pos_ptr = "null"

        nkw_items = len(kw_values) // 2
        if nkw_items:
            total_kw = nkw_items * 2
            slot = self.tmp()
            self.line(f"{slot} = alloca [{total_kw} x %ps.arg]")
            for index in range(nkw_items):
                base_k = self.tmp()
                base_v = self.tmp()
                self.line(f"{base_k} = getelementptr [{total_kw} x %ps.arg], ptr {slot}, i64 0, i64 {2 * index}")
                self.line(f"{base_v} = getelementptr [{total_kw} x %ps.arg], ptr {slot}, i64 0, i64 {2 * index + 1}")
                k_arg = kw_args[2 * index]
                v_arg = kw_args[2 * index + 1]
                if _flag_of(k_arg, "island_kwargs"):
                    kind_ptr = self.tmp()
                    self.line(f"{kind_ptr} = getelementptr %ps.arg, ptr {base_k}, i32 0, i32 0")
                    self.line(f"store i32 0, ptr {kind_ptr}")
                else:
                    self._store_island_arg(base_k, kw_values[2 * index], _arg_type(k_arg))
                self._store_island_arg(base_v, kw_values[2 * index + 1], _arg_type(v_arg))
            kw_ptr = self.tmp()
            self.line(f"{kw_ptr} = getelementptr [{total_kw} x %ps.arg], ptr {slot}, i64 0, i64 0")
        else:
            kw_ptr = "null"
        return pos_ptr, kw_ptr

    def _emit_island_call(self, expr: dict[str, Any], values: list[str]) -> str:
        """One trampoline call: `island_call(handle, name, args...) -> handle or value`."""
        target = values[0]
        npos: int = _opt_int(expr, "island_npos", len(values) - 1) or 0
        nkw: int = _opt_int(expr, "island_nkw", 0)
        pos_values: list[str] = values[1 : 1 + npos]
        all_args: list[dict[str, Any]] = _node_args(expr)
        pos_args: list[dict[str, Any]] = all_args[1 : 1 + npos]
        kw_values: list[str] = values[1 + npos :]
        kw_args: list[dict[str, Any]] = all_args[1 + npos :]
        pos_ptr, kw_ptr = self._prepare_island_call_args(pos_values, pos_args, kw_values, kw_args)
        size, symbol = self._island_name(expr)
        type_island: bool = _flag_of(_type_of(expr), "island")
        if type_island:
            self._abi_decl("ps_island_call", "ptr", ["ptr", "i64", "ptr", "i64", "ptr", "i64", "ptr"])
            return self._call_ret(
                "ptr",
                "ps_island_call",
                [
                    f"ptr {target}",
                    f"i64 {size}",
                    f"ptr {symbol}",
                    f"i64 {npos}",
                    f"ptr {pos_ptr}",
                    f"i64 {nkw}",
                    f"ptr {kw_ptr}",
                ],
            )
        island: dict[str, Any] = _node_island(expr)
        want: dict[str, Any] = _island_want(island)
        code: int = self._island_code(want)
        pad = self._island_pad(want)
        out = self._alloca("%ps.arg")
        self._abi_decl(
            "ps_island_call_value",
            "void",
            ["ptr", "i64", "ptr", "i64", "ptr", "i64", "ptr", "i32", "i32", "ptr"],
        )
        self._call_void(
            "ps_island_call_value",
            [
                f"ptr {target}",
                f"i64 {size}",
                f"ptr {symbol}",
                f"i64 {npos}",
                f"ptr {pos_ptr}",
                f"i64 {nkw}",
                f"ptr {kw_ptr}",
                f"i32 {code}",
                f"i32 {pad}",
                f"ptr {out}",
            ],
        )
        return self._load_island_result(out, want)

    # boxed:begin
    def _emit_island_fn_call(self, expr: dict[str, Any], values: list[str]) -> str:
        """One call into the boxed island namespace (issue #612).

        `ps_island_fn_invoke(name, nargs, args, nkw, kws)` returns the boxed
        result as a handle; `ps_island_fn_invoke_value(name, nargs, args,
        nkw, kws, want, pad, &out)` unboxes through the same `want`
        mechanism as `ps_island_call_value`. The namespace is seeded once
        with the module's own source before `main` runs.

        The per-module plane split: a definition that rides another
        module's island floor is called through
        `ps_island_mod_fn_invoke(module, name, ...)`, the same seam with
        the defining module's name in front of the callee key.
        """
        npos: int = _opt_int(expr, "island_npos", len(values)) or 0
        nkw: int = _opt_int(expr, "island_nkw", 0)
        pos_values: list[str] = values[:npos]
        all_args: list[dict[str, Any]] = _node_args(expr)
        pos_args: list[dict[str, Any]] = all_args[:npos]
        kw_values: list[str] = values[npos:]
        kw_args: list[dict[str, Any]] = all_args[npos:]
        pos_ptr, kw_ptr = self._prepare_island_call_args(pos_values, pos_args, kw_values, kw_args)
        fn: dict[str, Any] = _node_island_fn(expr)
        name: str = _callee_name(fn)
        data = name.encode("utf-8")
        size = len(data)
        symbol = self.format_global(f"island.fn.{name}", data)
        module: str | None = _opt_str_or_none(fn, "module")
        if module is not None:
            mod_data = module.encode("utf-8")
            mod_size = len(mod_data)
            mod_symbol = self.format_global(f"island.mod.{module}", mod_data)
            want: dict[str, Any] | None = _opt_record(fn, "want")
            if want is not None:
                code = self._island_code(want)
                pad = self._island_pad(want)
                out = self._alloca("%ps.arg")
                self._abi_decl(
                    "ps_island_mod_fn_invoke_value",
                    "void",
                    ["i64", "ptr", "i64", "ptr", "i64", "ptr", "i64", "ptr", "i32", "i32", "ptr"],
                )
                self._call_void(
                    "ps_island_mod_fn_invoke_value",
                    [
                        f"i64 {mod_size}",
                        f"ptr {mod_symbol}",
                        f"i64 {size}",
                        f"ptr {symbol}",
                        f"i64 {npos}",
                        f"ptr {pos_ptr}",
                        f"i64 {nkw}",
                        f"ptr {kw_ptr}",
                        f"i32 {code}",
                        f"i32 {pad}",
                        f"ptr {out}",
                    ],
                )
                return self._load_island_result(out, want)
            self._abi_decl(
                "ps_island_mod_fn_invoke",
                "ptr",
                ["i64", "ptr", "i64", "ptr", "i64", "ptr", "i64", "ptr"],
            )
            return self._call_ret(
                "ptr",
                "ps_island_mod_fn_invoke",
                [
                    f"i64 {mod_size}",
                    f"ptr {mod_symbol}",
                    f"i64 {size}",
                    f"ptr {symbol}",
                    f"i64 {npos}",
                    f"ptr {pos_ptr}",
                    f"i64 {nkw}",
                    f"ptr {kw_ptr}",
                ],
            )
        want = _opt_record(fn, "want")
        if want is not None:
            code = self._island_code(want)
            pad = self._island_pad(want)
            out = self._alloca("%ps.arg")
            self._abi_decl(
                "ps_island_fn_invoke_value",
                "void",
                ["i64", "ptr", "i64", "ptr", "i64", "ptr", "i32", "i32", "ptr"],
            )
            self._call_void(
                "ps_island_fn_invoke_value",
                [
                    f"i64 {size}",
                    f"ptr {symbol}",
                    f"i64 {npos}",
                    f"ptr {pos_ptr}",
                    f"i64 {nkw}",
                    f"ptr {kw_ptr}",
                    f"i32 {code}",
                    f"i32 {pad}",
                    f"ptr {out}",
                ],
            )
            return self._load_island_result(out, want)
        self._abi_decl("ps_island_fn_invoke", "ptr", ["i64", "ptr", "i64", "ptr", "i64", "ptr"])
        return self._call_ret(
            "ptr",
            "ps_island_fn_invoke",
            [f"i64 {size}", f"ptr {symbol}", f"i64 {npos}", f"ptr {pos_ptr}", f"i64 {nkw}", f"ptr {kw_ptr}"],
        )

    def _emit_island_getitem(self, expr: dict[str, Any], values: list[str]) -> str:
        """One subscript into an island handle: `island_getitem(handle, key, want, &out)`."""
        self._ensure_arg_type()
        island: dict[str, Any] = _node_island(expr)
        want: dict[str, Any] = _island_want(island)
        code: int = self._island_code(want)
        pad = self._island_pad(want)
        key: str = _island_key(island)
        data = key.encode("utf-8")
        size = len(data)
        symbol = self.format_global(f"island.key.{data.hex()}", data)
        out = self._alloca("%ps.arg")
        self._abi_decl("ps_island_getitem", "void", ["ptr", "i64", "ptr", "i32", "i32", "ptr"])
        self._call_void(
            "ps_island_getitem",
            [f"ptr {values[0]}", f"i64 {size}", f"ptr {symbol}", f"i32 {code}", f"i32 {pad}", f"ptr {out}"],
        )
        return self._load_island_result(out, want)

    def _emit_island_seed(self, source: str) -> None:
        """The once-per-binary namespace seed: the module's own source text.

        Emitted at the top of `main` when the module carries an island
        plane; the trampoline execs the text with `__name__` closed so the
        script's main guard does not fire inside the island.
        """
        data = source.encode("utf-8")
        size = len(data)
        symbol = self.format_global("island.seed", data)
        self._abi_decl("ps_island_fn_seed", "void", ["i64", "ptr"])
        self._call_void("ps_island_fn_seed", [f"i64 {size}", f"ptr {symbol}"])

    def _emit_island_def_handle(self, expr: dict[str, Any]) -> str:
        """A handle to one object the island namespace defines (issue #628).

        `ps_island_def_handle(name)` returns a new reference to the object
        under that name, which is a class when a class definition was planned
        island-side. The class object crosses as an opaque handle: attribute
        reads go through `ps_island_getattr` and instantiations through
        `ps_island_fn_invoke`, the same path an island function result takes.
        """
        size, symbol = self._island_name(expr)
        self._abi_decl("ps_island_def_handle", "ptr", ["i64", "ptr"])
        return self._call_ret("ptr", "ps_island_def_handle", [f"i64 {size}", f"ptr {symbol}"])

    # boxed:begin
    def _emit_island_mod_def_handle(self, expr: dict[str, Any]) -> str:
        """The same handle, fetched from another module's island namespace.

        The per-module plane split: the defining module's name fronts the
        key (`ps_island_mod_def_handle(mod, name)`), the namespaced shape of
        the single-namespace seam. The seed order guarantees the defining
        module's namespace exists by the time the consumer's init reads it.
        """
        mod, name = _island_mod_def(expr)
        mod_data = mod.encode("utf-8")
        name_data = name.encode("utf-8")
        mod_sym = self.format_global(f"island.mod.{mod}", mod_data)
        name_sym = self.format_global(f"island.cls.{name}", name_data)
        self._abi_decl("ps_island_mod_def_handle", "ptr", ["i64", "ptr", "i64", "ptr"])
        return self._call_ret(
            "ptr",
            "ps_island_mod_def_handle",
            [f"i64 {len(mod_data)}", f"ptr {mod_sym}", f"i64 {len(name_data)}", f"ptr {name_sym}"],
        )

    # boxed:end

    # boxed:begin
    def _emit_island_veneers(self) -> None:
        """The compat veneer carry (issue #2754): one registration call per
        veneer module, in the dependency order the lowering recorded, so an
        islanded module's own `from pyscriptc import ...` resolves against
        the carried facade instead of failing at startup. Every seed path
        emits these before its seed."""
        veneers = _opt_record(self.module, "islandVeneers") or {}
        if not veneers:
            return
        # The carry costs the island runtime: a program whose fallback plan
        # never islands anything must not link libpython for the veneers
        # alone (the wasm and host-floor lanes compile exactly those). Emit
        # only when a seed path will actually run.
        has_seed = bool(_opt_str_or_none(self.module, "islandSource"))
        has_seed = has_seed or bool(_opt_str_or_none(self.module, "islandGroup"))
        has_seed = has_seed or bool(_opt_record(self.module, "islandModules"))
        has_seed = has_seed or bool(_opt_str_or_none(self.module, "islandSeedIndex"))
        if not has_seed:
            return
        self._abi_decl("ps_island_veneer", "void", ["i64", "ptr", "i64", "ptr"])
        for veneer_name, veneer_source in veneers.items():
            ndata = veneer_name.encode("utf-8")
            nsymbol = self.format_global(f"island.veneer.name.{veneer_name}", ndata)
            sdata = veneer_source.encode("utf-8")
            ssymbol = self.format_global(f"island.veneer.src.{veneer_name}", sdata)
            self._call_void(
                "ps_island_veneer",
                [f"i64 {len(ndata)}", f"ptr {nsymbol}", f"i64 {len(sdata)}", f"ptr {ssymbol}"],
            )

    # boxed:end
    def _emit_island_seed_global(self) -> None:
        """The main-prologue seed, when the module plans island definitions."""
        # boxed:begin
        self._emit_island_veneers()
        # boxed:end
        source: str | None = _opt_str_or_none(self.module, "islandSource")
        if source:
            self._emit_island_seed(source)
        # The island group: one bootstrap execs the cycle group's module
        # bodies under CPython, with a finder over the group's sources, so
        # the cycle resolves. It runs before the per-module seeds: a seed
        # that imports a group module resolves against the group's
        # `sys.modules` entries.
        group: str | None = _opt_str_or_none(self.module, "islandGroup")
        if group:
            data = group.encode("utf-8")
            size = len(data)
            symbol = self.format_global("island.seed.group", data)
            self._abi_decl("ps_island_fn_seed", "void", ["i64", "ptr"])
            self._call_void("ps_island_fn_seed", [f"i64 {size}", f"ptr {symbol}"])
        # The per-module plane split: every program module's island floor
        # seed runs beside the single-namespace seed, in the merge's module
        # order (the import order the merge recorded).
        modules = _opt_record(self.module, "islandModules") or {}
        mod_paths = _opt_record(self.module, "islandModulePaths") or {}
        rebase = _opt_record(self.module, "dataRebase") or {}
        rebase_root = rebase.get("root", "") if isinstance(rebase, dict) else ""
        rebase_prog = rebase.get("prog", "") if isinstance(rebase, dict) else ""
        for mod_name, mod_source in modules.items():
            data = mod_name.encode("utf-8")
            mod_size = len(data)
            mod_symbol = self.format_global(f"island.mod.{mod_name}", data)
            src = mod_source.encode("utf-8")
            src_size = len(src)
            src_symbol = self.format_global(f"island.seed.{mod_name}", src)
            # The seed's `__file__`: the module's absolute source path, with
            # the staged-data rebase pair when the program carries one - the
            # runtime answers the staged tree after a relocation and the
            # frozen path otherwise, the native lane's exact semantics.
            mod_path = mod_paths.get(mod_name, "")
            path_data = mod_path.encode("utf-8")
            path_symbol = self.format_global(f"island.seedpath.{mod_name}", path_data) if path_data else None
            root_data = rebase_root.encode("utf-8")
            root_symbol = self.format_global(f"island.rebaseroot.{mod_name}", root_data) if root_data else None
            prog_data = rebase_prog.encode("utf-8")
            prog_symbol = self.format_global(f"island.rebaseprog.{mod_name}", prog_data) if prog_data else None
            self._abi_decl(
                "ps_island_mod_seed", "void", ["i64", "ptr", "i64", "ptr", "i64", "ptr", "i64", "ptr", "i64", "ptr"]
            )
            self._call_void(
                "ps_island_mod_seed",
                [
                    f"i64 {mod_size}",
                    f"ptr {mod_symbol}",
                    f"i64 {src_size}",
                    f"ptr {src_symbol}",
                    f"i64 {len(path_data)}",
                    f"ptr {path_symbol}" if path_symbol else "ptr null",
                    f"i64 {len(root_data)}",
                    f"ptr {root_symbol}" if root_symbol else "ptr null",
                    f"i64 {len(prog_data)}",
                    f"ptr {prog_symbol}" if prog_symbol else "ptr null",
                ],
            )

    # boxed:end

    def _emit_island_getattr(self, expr: dict[str, Any], values: list[str]) -> str:
        """One attribute read: `island_getattr(handle, name, want, &out)`."""
        self._ensure_arg_type()
        island: dict[str, Any] = _node_island(expr)
        want: dict[str, Any] = _island_want(island)
        code: int = self._island_code(want)
        pad = self._island_pad(want)
        size, symbol = self._island_name(expr)
        out = self._alloca("%ps.arg")
        self._abi_decl("ps_island_getattr", "void", ["ptr", "i64", "ptr", "i32", "i32", "ptr"])
        self._call_void(
            "ps_island_getattr",
            [f"ptr {values[0]}", f"i64 {size}", f"ptr {symbol}", f"i32 {code}", f"i32 {pad}", f"ptr {out}"],
        )
        return self._load_island_result(out, want)

    def _emit_island_unmarshal(self, expr: dict[str, Any], values: list[str]) -> str:
        """One unmarshal: `island_unmarshal(handle, want, pad, &out)`."""
        self._ensure_arg_type()
        island: dict[str, Any] = _node_island(expr)
        want: dict[str, Any] = _island_want(island)
        code: int = self._island_code(want)
        pad = self._island_pad(want)
        out = self._alloca("%ps.arg")
        self._abi_decl("ps_island_unmarshal", "void", ["ptr", "i32", "i32", "ptr"])
        self._call_void(
            "ps_island_unmarshal",
            [f"ptr {values[0]}", f"i32 {code}", f"i32 {pad}", f"ptr {out}"],
        )
        return self._load_island_result(out, want)

    def _load_island_result(self, out: str, want: dict[str, Any]) -> str:
        kind: str = self._t_kind(want)
        if _flag_of(want, "island"):
            # want 7: the answer is the object pointer itself, no unmarshal.
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {out}, i32 0, i32 2")
            return self._load("ptr", slot)
        if kind == "int":
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {out}, i32 0, i32 2")
            return self._load("i64", slot)
        if kind == "float":
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {out}, i32 0, i32 3")
            return self._load("double", slot)
        if kind == "bool":
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {out}, i32 0, i32 2")
            wide = self._load("i64", slot)
            reg = self.tmp()
            self.line(f"{reg} = trunc i64 {wide} to i1")
            return reg
        needed = self.needed
        if kind == "list":
            needed.add("seq")
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {out}, i32 0, i32 2")
            return self._load("ptr", slot)
        if kind == "dict":
            needed.add("map")
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %ps.arg, ptr {out}, i32 0, i32 2")
            return self._load("ptr", slot)
        if kind in {"str", "bytes"}:
            buf = self.tmp()
            self.line(f"{buf} = getelementptr %ps.arg, ptr {out}, i32 0, i32 4")
            len_ptr = self.tmp()
            data_ptr = self.tmp()
            self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {buf}, i32 0, i32 0")
            self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {buf}, i32 0, i32 1")
            length = self._load("i64", len_ptr)
            data = self._load("ptr", data_ptr)
            str_slot = self._alloca("%ps.str")
            self.line(f"store i64 {length}, ptr {str_slot}")
            data_slot = self.tmp()
            self.line(f"{data_slot} = getelementptr %ps.str, ptr {str_slot}, i32 0, i32 1")
            self.line(f"store ptr {data}, ptr {data_slot}")
            count_ptr = self.tmp()
            flags_ptr = self.tmp()
            self.line(f"{count_ptr} = getelementptr %ps.str, ptr {str_slot}, i32 0, i32 2")
            self.line(f"{flags_ptr} = getelementptr %ps.str, ptr {str_slot}, i32 0, i32 3")
            self._abi_decl("ps_str_counts", "void", ["i64", "ptr", "ptr", "ptr"])
            self.line(f"call void @ps_str_counts(i64 {length}, ptr {data}, ptr {count_ptr}, ptr {flags_ptr})")
            return self._load("%ps.str", str_slot)
        raise IRError(f"cannot read an island value of kind {kind}")

    # boxed:end

    def _buf_out(self, symbol: str, args: list[str]) -> str:
        out = self._alloca("%ps.str")
        # The runtime writes the 16-byte PsBuf prefix (len, data). S2 fills
        # fields 2 and 3 after the call: a `ps_str_counts` scan derives the
        # code-point count and the ASCII flag from the bytes the call
        # produced. The scan is the price of not threading the header
        # through every runtime constructor; the constant path (_print.py)
        # computes both fields at emit time instead.
        call_args: list[str] = list(args)
        call_args.append(f"ptr {out}")
        self.line(f"call void @{symbol}({', '.join(call_args)})")
        count_ptr = self.tmp()
        flags_ptr = self.tmp()
        length = self.tmp()
        raw_ptr = self.tmp()
        data_ptr = self.tmp()
        self.line(f"{length} = load i64, ptr {out}")
        self.line(f"{raw_ptr} = getelementptr %ps.str, ptr {out}, i32 0, i32 1")
        self.line(f"{data_ptr} = load ptr, ptr {raw_ptr}")
        self.line(f"{count_ptr} = getelementptr %ps.str, ptr {out}, i32 0, i32 2")
        self.line(f"{flags_ptr} = getelementptr %ps.str, ptr {out}, i32 0, i32 3")
        self._abi_decl("ps_str_counts", "void", ["i64", "ptr", "ptr", "ptr"])
        self.line(f"call void @ps_str_counts(i64 {length}, ptr {data_ptr}, ptr {count_ptr}, ptr {flags_ptr})")
        return self._load("%ps.str", out)

    def _abi_decl(self, symbol: str, ret: str, params: list[str]) -> None:
        # A symbol already pre-baked in the `_declarations` table keeps that
        # spelling; re-declaring it here would be an invalid redefinition.
        if symbol in _PREBAKED_DECLS:
            return
        tset(self.abi_decls, symbol, (ret, params))

    def _abi_lines(self) -> list[str]:
        lines: list[str] = []
        for item in self.abi_decls.items():
            symbol = item[0]
            ret = item[1][0]
            params = item[1][1]
            if symbol == "exit":
                lines.append("declare void @exit(i32) noreturn")
                continue
            rendered = ", ".join(params)
            lines.append(f"declare {ret} @{symbol}({rendered})")
        return lines

    def _call_void(self, name: str, args: list[str]) -> None:
        self.line(f"call void @{name}({', '.join(args)})")

    def _flag(self, raw: str, width: str = "i32") -> str:
        reg = self.tmp()
        self.line(f"{reg} = icmp ne {width} {raw}, 0")
        return reg

    def _alloc_class(self, name: str) -> str:
        needed = self.needed
        needed.add("alloc")
        size_ptr = self.tmp()
        size = self.tmp()
        self.line(f"{size_ptr} = getelementptr %cls.{name}, ptr null, i64 1")
        self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
        mem = self._call_ret("ptr", "ps_alloc", [f"i64 {size}"])
        # The construction store (slice (a) of the step-3 layout program):
        # count 1 and the class's layout id, the ps_rc_new word. Nothing
        # reads the word back yet - the release side arrives slice (b).
        word = self._class_rc_word(name)
        self.line(f"store i64 {word}, ptr {mem}")
        return mem

    def _layout_ids(self) -> dict[str, int]:
        """The class-to-layout-id table: declaration order assigns from
        PS_LAYOUT_USER_BASE (16), the one numbering every consumer shares."""
        if not hasattr(self, "_class_layout_ids"):
            ids: dict[str, int] = {}
            next_id = 16
            for cls in _items(self.module, "classes"):
                cls_name = _opt_str(cls, "name")
                if cls_name and cls_name not in ids:
                    # The rc word carries thirty layout bits. The runtime's
                    # first 64 rows are its fast table; larger user layouts
                    # register in its exact overflow rows, so class identity
                    # must never collapse onto zero.
                    ids[cls_name] = next_id if next_id < (1 << 30) else 0
                    next_id += 1
            self._class_layout_ids = ids
        ids: dict[str, int] = self._class_layout_ids
        return ids

    def _class_rc_word(self, name: str) -> int:
        """The ps_rc_new word of one class: count 1, no bits, the layout id
        the class declaration order assigns from PS_LAYOUT_USER_BASE (16).
        Classes past the table's reach carry NONE - slice (b) sorts the
        admission."""
        layout = self._layout_ids().get(name, 0)
        return 1 | (layout << 32)

    def _emit_layout_registrations(self) -> None:
        """The user-layout descriptor registrations of slice (c): one
        `ps_layout_register` call per admitted class carrying str/bytes
        fields, emitted at the entry head so the table rows land before
        any instance exists. The offsets are the LLVM struct's own field
        addresses, constant-folded through the null-gep spelling the size
        computation already uses, so the descriptor can never disagree
        with the layout the record type itself implies. Classes without
        backing fields need no row: the scalar fallback is exact for
        them."""
        if getattr(self, "_layout_regs_done", False):
            return
        self._layout_regs_done = True
        ids = self._layout_ids()
        self._abi_decl("ps_layout_register", "void", ["i32", "i32", "ptr", "ptr"])
        for cls in _items(self.module, "classes"):
            name = _opt_str(cls, "name")
            if not name:
                continue
            backing = _counted_class_fields(cls)
            if not backing:
                continue
            layout = ids.get(name, 0)
            if layout < 16:
                continue
            fields = _class_fields(cls)
            positions: dict[int, int] = {}
            for position in range(len(fields)):
                positions[id(fields[position])] = position
            offs: list[str] = []
            kinds: list[str] = []
            for field in backing:
                position = positions.get(id(field), 0)
                offs.append(f"ptrtoint (ptr getelementptr (%cls.{name}, ptr null, i32 0, i32 {position + 1}) to i64)")
                walk_kind = "1" if tacc(_field_type(field), "kind") in ("str", "bytes") else "2"
                kinds.append(walk_kind)
            count = len(offs)
            safe = name.replace(".", "_")
            offs_global = f"@ps.lobj.{safe}.offs"
            kinds_global = f"@ps.lobj.{safe}.kinds"
            self.globals.append(
                f"{offs_global} = private unnamed_addr constant [{count} x i64] [i64 {', i64 '.join(offs)}], align 8"
            )
            joined_kinds = ", i32 ".join(kinds)
            self.globals.append(
                f"{kinds_global} = private unnamed_addr constant [{count} x i32] [i32 {joined_kinds}], align 4"
            )
            self.line(
                f"call void @ps_layout_register(i32 {layout}, i32 {count}, ptr {offs_global}, ptr {kinds_global})"
            )

    def _c_pieces(self, value: str, typ: dict[str, Any]) -> list[tuple[str, str]]:
        kind: str = self._t_kind(typ)
        if kind == "int":
            return [(f"i64 {value}", "i64")]
        if kind == "bool":
            # A bool rides an i64 widened from its i1 (the dynamic value's
            # bool arm takes it, issue #1226).
            wide = self.tmp()
            self.line(f"{wide} = zext i1 {value} to i64")
            return [(f"i64 {wide}", "i64")]
        if kind == "float":
            return [(f"double {value}", "double")]
        if kind in {"str", "bytes"}:
            length, ptr = self._buf_parts(value)
            return [(f"i64 {length}", "i64"), (f"ptr {ptr}", "ptr")]
        if kind in {"list", "dict", "class", "exc", "func", "dynval", "union", "iter", "bytearray"}:
            return [(f"ptr {value}", "ptr")]
        raise IRError(f"cannot pass {kind} to a runtime call")

    def _emit_abi(self, expr: dict[str, Any], values: list[str]) -> str:
        symbol: str = _node_symbol(expr)
        # Two runtime calls carry one IR symbol for str and bytes, so the
        # type-IR hashes do not depend on the split: the first argument's kind
        # picks the byte form here (#1424).
        if symbol == "ps_int_from_bytes" or symbol == "ps_str_find_from":
            operands: list[dict[str, Any]] = _node_args(expr)
            if self._t_kind(_arg_type(operands[0])) == "bytes":
                symbol = "ps_int_from_buf" if symbol == "ps_int_from_bytes" else "ps_buf_find_from"
        if symbol.startswith("ps_str_") or symbol.startswith("ps_buf_"):
            # The str and bytes primitives live in the "str" declaration
            # block (`ps_buf_slice` rides beside `ps_buf_at`, #1416).
            needed = self.needed
            needed.add("str")
        if symbol.startswith("ps_hash_"):
            # The hash runtime group carries the declarations (the one-shot
            # calls and the streaming context rows, issue #1248).
            needed = self.needed
            needed.add("hash")
        rendered: list[str] = []
        types: list[str] = []
        consumable: list[str] = []
        arg_index = 0
        for value in values:
            all_args: list[dict[str, Any]] = _node_args(expr)
            arg: dict[str, Any] = all_args[arg_index]
            arg_index = arg_index + 1
            if self._t_kind(_arg_type(arg)) in {"str", "bytes"}:
                consumable.append(value)
            for piece, typ in self._c_pieces(value, _arg_type(arg)):
                rendered.append(piece)
                types.append(typ)

        def finish(result: str) -> str:
            # Every evaluated str/bytes argument owns one reference for the
            # duration of the runtime call. The callee copies or retains what
            # it keeps; the evaluation reference ends after the return.
            for consumed in consumable:
                self._release_str_value(consumed)
            return result

        ret: dict[str, Any] = _type_of(expr)
        kind: str = self._t_kind(ret)
        if kind in {"str", "bytes"}:
            abi_params: list[str] = list(types)
            abi_params.append("ptr")
            self._abi_decl(symbol, "void", abi_params)
            return finish(self._buf_out(symbol, rendered))
        if kind == "int":
            self._abi_decl(symbol, "i64", types)
            return finish(self._call_ret("i64", symbol, rendered))
        if kind == "float":
            self._abi_decl(symbol, "double", types)
            return finish(self._call_ret("double", symbol, rendered))
        if kind == "bool":
            width: str = (
                "i64"
                if symbol
                in {
                    "ps_server_is_serving",
                    "ps_task_done",
                    "ps_task_cancel",
                    "ps_task_cancelled",
                    "ps_loop_is_closed",
                    "ps_cfuture_exception_wait",
                    "ps_cfuture_exception_wait_all",
                    "ps_cfuture_done",
                    "ps_cfuture_cancel",
                    "ps_cfuture_cancelled",
                }
                else "i32"
            )
            self._abi_decl(symbol, width, types)
            return finish(self._flag(self._call_ret(width, symbol, rendered), width))
        if kind == "none":
            self._abi_decl(symbol, "void", types)
            self._call_void(symbol, rendered)
            return finish("")
        if symbol == "ps_union_ptr":
            # Unlike a class constructor helper, the union projection returns
            # the payload pointer itself; the class-allocation/out-parameter
            # ABI would fabricate a fresh shell and destroy object identity.
            self._abi_decl(symbol, "ptr", types)
            return finish(self._call_ret("ptr", symbol, rendered))
        if kind in {"list", "dict", "func", "exc", "dynval", "union", "iter", "bytearray"} or (
            kind == "class"
            and (
                _opt_str_or_none(ret, "name")
                in {
                    "Deque",
                    "TextIO",
                    "BytesIO",
                    "CsvWriter",
                    "CsvDictWriter",
                    "Lock",
                    "Queue",
                    "HttpResponse",
                    "HttpRequest",
                    "AsyncLock",
                    "AsyncEvent",
                    "AsyncSemaphore",
                    "AsyncQueue",
                    "AsyncTaskGroup",
                    "AsyncEventLoop",
                    "ConcurrentFuture",
                    "ThreadCall",
                    # The ndarray carrier (issue #496): the value is the
                    # pointer to the runtime's record, not a class layout.
                    "ndarray",
                    # The selectors records (#485): the runtime owns the
                    # selector and its keys, so the value is the record pointer.
                    "DefaultSelector",
                    "SelectorKey",
                    # The socket handle (#1270): the runtime owns the fd, the
                    # value is the record pointer.
                    "Socket",
                    # The http.server records (issue #1270, slice 2): the
                    # server, the request, the response and the two body
                    # streams are runtime records, so the value is the
                    # record pointer.
                    "HTTPServer",
                    "HttpServerRequest",
                    "HttpServerResponse",
                    "HttpServerHeaders",
                    "HttpServerReader",
                    "HttpServerWriter",
                    # The asyncio stream handles (#1281): the reader and the
                    # writer share one runtime record, the value is its pointer.
                    "StreamReader",
                    "StreamWriter",
                    # The asyncio server handle (#1281, slice 2): the
                    # listening socket and the callback pair live in the
                    # runtime record, the value is its pointer.
                    "Server",
                    # The archive handles (#1241): the runtime record is the
                    # member list, the handle is the pointer.
                    "TarFile",
                    "ZipFile",
                    # The parsed message (issue #1228): the runtime record
                    # owns the header map and the part tree, the handle is
                    # the pointer.
                    "EmailMessage",
                    # The sync child handle and its pipe handles (issue
                    # #1345): the runtime owns the child record and the
                    # pipe ends, so the values are the record pointers.
                    "Popen",
                    "PopenPipe",
                    "PopenText",
                    "PopenPipeText",
                    # The logger record (issue #1334): the runtime owns the
                    # name, so the value is the record pointer.
                    "Logger",
                }
                or symbol.startswith("ps_ffi_")
                # boxed:begin
                or symbol.startswith("ps_island_")
                # boxed:end
                # Issue #2085: the prefix was the only signal, so a
                # handle-returning thunk named anything else (the spike's
                # ps_polars_*) fell through to the class-allocation path
                # and died at the link. The type itself carries the mark:
                # the marshalling follows the type, not the symbol name.
                or (self._type_flags(ret) & (F_TMARK_HANDLE | F_TMARK_ISLAND)) != 0
            )
        ):
            self._abi_decl(symbol, "ptr", types)
            return finish(self._call_ret("ptr", symbol, rendered))
        if kind == "class":
            if symbol == "ps_os_pipe":
                # The (read, write) fd pair (issue #1245): the runtime fills
                # two int slots through out pointers; the tuple record is the
                # class allocation that stores them (field 0 the read fd,
                # field 1 the write fd, CPython's order).
                needed = self.needed
                needed.add("alloc")
                read_slot = self._alloca("i64")
                write_slot = self._alloca("i64")
                self._abi_decl("ps_os_pipe", "void", ["ptr", "ptr"])
                self._call_void("ps_os_pipe", [f"ptr {read_slot}", f"ptr {write_slot}"])
                read_fd = self.tmp()
                write_fd = self.tmp()
                self.line(f"{read_fd} = load i64, ptr {read_slot}")
                self.line(f"{write_fd} = load i64, ptr {write_slot}")
                mem = self._alloc_class(self._t_name(ret))
                read_field = self.tmp()
                self.line(f"{read_field} = getelementptr %cls.{self._t_name(ret)}, ptr {mem}, i32 0, i32 1")
                self.line(f"store i64 {read_fd}, ptr {read_field}")
                write_field = self.tmp()
                self.line(f"{write_field} = getelementptr %cls.{self._t_name(ret)}, ptr {mem}, i32 0, i32 2")
                self.line(f"store i64 {write_fd}, ptr {write_field}")
                return finish(mem)
            if symbol == "ps_temp_mkstemp":
                # The (fd, path) tuple: the runtime fills the fd slot and
                # the path's 16-byte PsBuf prefix; the tuple record is the
                # class allocation that stores them (field 0 the fd, field 1
                # the path bytes).
                needed = self.needed
                needed.add("alloc")
                fd_slot = self._alloca("i64")
                path_slot = self._alloca("%ps.buf")
                self._abi_decl("ps_temp_mkstemp", "void", ["ptr", "ptr"])
                self._call_void("ps_temp_mkstemp", [f"ptr {fd_slot}", f"ptr {path_slot}"])
                fd = self.tmp()
                self.line(f"{fd} = load i64, ptr {fd_slot}")
                path_len = self.tmp()
                path_dat = self.tmp()
                raw_ptr = self.tmp()
                self.line(f"{path_len} = load i64, ptr {path_slot}")
                self.line(f"{raw_ptr} = getelementptr %ps.buf, ptr {path_slot}, i32 0, i32 1")
                self.line(f"{path_dat} = load ptr, ptr {raw_ptr}")
                mem = self._alloc_class(self._t_name(ret))
                fd_field = self.tmp()
                self.line(f"{fd_field} = getelementptr %cls.{self._t_name(ret)}, ptr {mem}, i32 0, i32 1")
                self.line(f"store i64 {fd}, ptr {fd_field}")
                buf_field = self.tmp()
                len_field = self.tmp()
                dat_field = self.tmp()
                self.line(f"{buf_field} = getelementptr %cls.{self._t_name(ret)}, ptr {mem}, i32 0, i32 2")
                self.line(f"{len_field} = getelementptr %ps.buf, ptr {buf_field}, i32 0, i32 0")
                self.line(f"{dat_field} = getelementptr %ps.buf, ptr {buf_field}, i32 0, i32 1")
                self.line(f"store i64 {path_len}, ptr {len_field}")
                self.line(f"store ptr {path_dat}, ptr {dat_field}")
                return finish(mem)
            if symbol == "ps_global_get_path":
                # A Path module slot stores its bytes in the slot buffer
                # (`ps_global_set_path`); the read copies them out through the
                # (i64, ptr, ptr) shape every buf producer uses, not a record
                # pointer: the runtime writes into the caller's PsPath and
                # returns void, so a ptr-returning call reads a stale register
                # and str() of the slot dereferenced it (certifi.where()).
                out = self._alloca("%ps.buf")
                get_path_params: list[str] = list(types)
                get_path_params.append("ptr")
                self._abi_decl("ps_global_get_path", "void", get_path_params)
                get_path_args: list[str] = list(rendered)
                get_path_args.append(f"ptr {out}")
                self._call_void("ps_global_get_path", get_path_args)
                length = self.tmp()
                data = self.tmp()
                self.line(f"{length} = load i64, ptr {out}")
                self.line(f"{data} = getelementptr %ps.buf, ptr {out}, i32 0, i32 1")
                data_ptr = self.tmp()
                self.line(f"{data_ptr} = load ptr, ptr {data}")
                mem = self._alloc_class(self._t_name(ret))
                self._abi_decl("ps_path_new", "void", ["i64", "ptr", "ptr"])
                self._call_void("ps_path_new", [f"i64 {length}", f"ptr {data_ptr}", f"ptr {mem}"])
                return finish(mem)
            if symbol in {"ps_global_get_ptr"} or symbol in {
                "ps_event_new",
                "ps_sem_new",
                "ps_task_new",
                # The task group's accessor hands back a task record pointer
                # the runtime owns, same ownership as the constructor.
                "ps_tg_task",
                "ps_alock_new",
                "ps_aevent_new",
                "ps_asem_new",
                "ps_aqueue_new",
                "ps_to_thread_new",
                # The async subprocess record (issue #1224): the runtime owns
                # the child, the value is the record pointer.
                "ps_aproc_new",
                # The streaming hash context (issue #1248): the runtime owns
                # the record and the value is its pointer.
                "ps_hash_new",
                # The socket handle (issue #1270): the runtime owns the fd,
                # the value is the record pointer.
                "ps_sock_new",
                # The asyncio stream record (issue #1281): the runtime owns
                # the socket and both buffers, the value is its pointer.
                "ps_stream_open",
                # The timeout object (issue #1813): the boxed deadline the
                # runtime owns, the value is its pointer.
                "ps_timeout_new",
                "ps_timeout_new_at",
            }:
                # The runtime owns the record: the value is the record pointer.
                self._abi_decl(symbol, "ptr", types)
                return finish(self._call_ret("ptr", symbol, rendered))
            tail_params: list[str] = list(types)
            tail_params.append("ptr")
            self._abi_decl(symbol, "void", tail_params)
            mem = self._alloc_class(self._t_name(ret))
            tail_args: list[str] = list(rendered)
            tail_args.append(f"ptr {mem}")
            self._call_void(symbol, tail_args)
            return finish(mem)
        raise IRError(f"cannot emit {symbol}")

    def _emit_thread_new(self, expr: dict[str, Any]) -> str:
        """`Thread(...)`: build the target's callable pair (bound args inside
        the env), then hand it to the runtime with the name and daemon bits."""
        meta: dict[str, Any] = _node_thread(expr)
        pair = self.emit_closure(_thread_closure(meta))
        self._abi_decl("ps_thread_new", "ptr", ["ptr", "i64", "ptr"])
        thread_name: str | None = _opt_str_or_none(meta, "name")
        name = self.string_value(thread_name if thread_name is not None else "")
        name_len, name_ptr = self._buf_parts(name)
        daemon: int = _opt_int(meta, "daemon", 0)
        return self._call_ret("ptr", "ps_thread_new", [f"ptr {pair}", f"i64 {daemon}", f"ptr {name_ptr}"])

    def _emit_loop_call_threadsafe(self, expr: dict[str, Any], values: list[str]) -> str:
        """`loop.call_soon_threadsafe(fn, ...)`: build the bound callback pair
        in the producer thread and push it through the loop's synchronized
        handoff queue. The pair is void env-first because the lowering only
        accepts None-returning callbacks with every argument bound."""
        meta: dict[str, Any] = _node_thread(expr)
        closure = _thread_closure(meta)
        pair = self.emit_closure(closure)
        env_slot = self.tmp()
        env = self.tmp()
        self.line(f"{env_slot} = getelementptr ptr, ptr {pair}, i64 1")
        self.line(f"{env} = load ptr, ptr {env_slot}")
        # The producer may end its own reference before the loop drains the
        # row. Explicit str/bytes arguments therefore acquire one bridge-owned
        # backing reference in addition to the closure cell.
        for index, item in enumerate(closure.get("env") or []):
            if item.get("init") is None or self._t_kind(item.get("type")) not in {"str", "bytes"}:
                continue
            entry = env if index == 0 else self.tmp()
            if index != 0:
                self.line(f"{entry} = getelementptr ptr, ptr {env}, i64 {index}")
            cell = self.tmp()
            data_slot = self.tmp()
            data = self.tmp()
            self.line(f"{cell} = load ptr, ptr {entry}")
            self.line(f"{data_slot} = getelementptr %ps.buf, ptr {cell}, i32 0, i32 1")
            self.line(f"{data} = load ptr, ptr {data_slot}")
            self._abi_decl("ps_rt_str_retain", "void", ["ptr"])
            self.line(f"call void @ps_rt_str_retain(ptr {data})")
        self._abi_decl("ps_loop_call_threadsafe", "void", ["ptr", "ptr"])
        self._call_void("ps_loop_call_threadsafe", [f"ptr {values[0]}", f"ptr {pair}"])
        return ""

    def _emit_timer_new(self, expr: dict[str, Any], values: list[str]) -> str:
        """`threading.Timer(interval, fn, args)`: the thread record with the
        delay armed. The interval rides as the one runtime argument - float
        seconds straight, int seconds widened with sitofp."""
        meta: dict[str, Any] = _node_thread(expr)
        pair = self.emit_closure(_thread_closure(meta))
        all_args: list[dict[str, Any]] = _node_args(expr)
        secs = values[0]
        if self._t_kind(_arg_type(all_args[0])) == "int":
            widened = self.tmp()
            self.line(f"{widened} = sitofp i64 {secs} to double")
            secs = widened
        self._abi_decl("ps_timer_new", "ptr", ["ptr", "double", "i64", "ptr"])
        name = self.string_value("Timer")
        _name_len, name_ptr = self._buf_parts(name)
        return self._call_ret("ptr", "ps_timer_new", [f"ptr {pair}", f"double {secs}", "i64 0", f"ptr {name_ptr}"])

    def _emit_to_thread_new(self, expr: dict[str, Any], values: list[str]) -> str:
        """`asyncio.to_thread(fn, ...)`: the record that owns the result.

        The size is the result slot's size, so the runtime copies exactly
        the value's bytes. The callable pair and the worker start ride on
        the `ps_to_thread_start` call that follows.
        """
        meta: dict[str, Any] = _node_thread(expr)
        size: int = _thread_size(meta)
        self._abi_decl("ps_to_thread_new", "ptr", ["i64"])
        return self._call_ret("ptr", "ps_to_thread_new", [f"i64 {size}"])

    def _emit_to_thread_start(self, expr: dict[str, Any], values: list[str]) -> str:
        """`ps_to_thread_start(record, pair)`: build the pair and start the
        worker.

        The pair carries the bound arguments, the inner callable and the
        record, so the worker stub finds the record and stores the result
        into it.
        """
        record = values[0]
        all_args: list[dict[str, Any]] = _node_args(expr)
        arg1: dict[str, Any] = all_args[1]
        pair = self.emit_closure(arg1)
        self._abi_decl("ps_to_thread_start", "void", ["ptr", "ptr"])
        self._call_void("ps_to_thread_start", [f"ptr {record}", f"ptr {pair}"])
        return ""

    def _seq_scalar_fast_push(self, seq: str, value: str, slot: str, elem: dict[str, Any], value_kind: str) -> bool:
        """An inline scalar list append when spare capacity is already there.

        Growth stays in `ps_seq_push`: its overflow, allocation and index
        reserve discipline is not duplicated here. A live membership index
        also stays in the runtime call because push updates that index
        incrementally. The inline lane is only the ordinary numeric-list
        case: no growth and no membership index.
        """
        if elem is None or not thas(elem, "kind"):
            return False
        kind: str = tacc(elem, "kind")
        if kind not in {"int", "float", "bool"} or kind != value_kind:
            return False
        mem = _memory_type(elem)
        len_ptr = self.tmp()
        self.line(f"{len_ptr} = getelementptr i8, ptr {seq}, i64 8")
        length = self.tmp()
        self.line(f"{length} = load i64, ptr {len_ptr}")
        cap_ptr = self.tmp()
        self.line(f"{cap_ptr} = getelementptr i8, ptr {seq}, i64 32")
        cap = self.tmp()
        self.line(f"{cap} = load i64, ptr {cap_ptr}")
        idx_slot = self.tmp()
        self.line(f"{idx_slot} = getelementptr i8, ptr {seq}, i64 40")
        idx = self.tmp()
        self.line(f"{idx} = load ptr, ptr {idx_slot}")
        room = self.tmp()
        self.line(f"{room} = icmp ult i64 {length}, {cap}")
        no_idx = self.tmp()
        self.line(f"{no_idx} = icmp eq ptr {idx}, null")
        can_inline = self.tmp()
        self.line(f"{can_inline} = and i1 {room}, {no_idx}")
        fast = self.fresh("seq.push.fast")
        fallback = self.fresh("seq.push.call")
        done = self.fresh("seq.push.done")
        self.line(f"br i1 {can_inline}, label %{fast}, label %{fallback}")
        self.terminated = 1
        self.block(fast)
        data_slot = self.tmp()
        self.line(f"{data_slot} = getelementptr i8, ptr {seq}, i64 24")
        data = self.tmp()
        self.line(f"{data} = load ptr, ptr {data_slot}")
        cell = self.tmp()
        self.line(f"{cell} = getelementptr {mem}, ptr {data}, i64 {length}")
        self.line(f"store {mem} {value}, ptr {cell}")
        next_len = self.tmp()
        self.line(f"{next_len} = add i64 {length}, 1")
        self.line(f"store i64 {next_len}, ptr {len_ptr}")
        self.line(f"br label %{done}")
        self.terminated = 1
        self.block(fallback)
        self._abi_decl("ps_seq_push", "void", ["ptr", "ptr"])
        self.line(f"call void @ps_seq_push(ptr {seq}, ptr {slot})")
        self.line(f"br label %{done}")
        self.terminated = 1
        self.block(done)
        return True

    def _emit_list_push(self, expr: dict[str, Any], values: list[str]) -> str:
        seq, elem = values
        all_args: list[dict[str, Any]] = _node_args(expr)
        arg0: dict[str, Any] = all_args[0]
        arg1: dict[str, Any] = all_args[1]
        seq_t = _arg_type(arg0)
        elem_t = _arg_type(arg1)
        slot = self._own_stash_cell(elem_t, elem)
        seq_elem = tacc(seq_t, "elem") if self._type_kind(seq_t) == "list" and thas(seq_t, "elem") else {}
        if not self._seq_scalar_fast_push(seq, elem, slot, seq_elem, self._type_kind(elem_t)):
            self._abi_decl("ps_seq_push", "void", ["ptr", "ptr"])
            self._call_void("ps_seq_push", [f"ptr {seq}", f"ptr {slot}"])
        if self._type_kind(elem_t) in {"str", "bytes"}:
            self._release_str_value(elem)
        return ""

    def _emit_seq_fill_splice(self, expr: dict[str, Any], values: list[str]) -> str:
        """`xs[a:b] = [v] * k` without the materialized multiply: the element
        crosses by pointer like the push path, the runtime fills it into each
        slot of the spliced window (issue #2059)."""
        seq, start, stop, has_start, has_stop, _elt_val, count = values
        all_args: list[dict[str, Any]] = _node_args(expr)
        elt_arg: dict[str, Any] = all_args[5]
        elt_t = _arg_type(elt_arg)
        slot = self._own_stash_cell(elt_t, values[5])
        self._abi_decl("ps_seq_fill_splice", "void", ["ptr", "i64", "i64", "i64", "i64", "ptr", "i64"])
        self._call_void(
            "ps_seq_fill_splice",
            [
                f"ptr {seq}",
                f"i64 {start}",
                f"i64 {stop}",
                f"i64 {has_start}",
                f"i64 {has_stop}",
                f"ptr {slot}",
                f"i64 {count}",
            ],
        )
        if self._type_kind(elt_t) in {"str", "bytes"}:
            self._release_str_value(values[5])
        return ""

    def _emit_atexit(self, expr: dict[str, Any]) -> str:
        all_args: list[dict[str, Any]] = _node_args(expr)
        name: str = _const_text(all_args[0])
        fn = self.functions.get(name)
        if fn is None:
            raise IRError(f"atexit.register target {name} was not lowered")
        symbol = _fn_symbol(name)
        wrap = f"ps.atexit.{self.atexit_n}"
        self.atexit_n = self.atexit_n + 1
        ret: dict[str, Any] = _return_type(fn)
        ret_kind: str = self._t_kind(ret)
        if ret_kind == "none":
            body = f"  call void @{symbol}()\n  ret void\n"
        else:
            body = f"  call {_llvm_type(ret)} @{symbol}()\n  ret void\n"
        outline_lines = self.outline_lines
        outline_lines.append(f"define internal void @{wrap}() {{\nentry:\n{body}}}")
        self._abi_decl("atexit", "i32", ["ptr"])
        reg = self.tmp()
        self.line(f"{reg} = call i32 @atexit(ptr @{wrap})")
        return ""

    def _emit_signal(self, expr: dict[str, Any], values: list[str], symbol: str) -> str:
        """`signal.signal(signum, handler)` and the two dispositions (issue #1347).

        The install form carries the handler as a closure node: `emit_closure`
        builds the `{impl, env}` pair for the handler, and the runtime stores
        the wrapper and that pair so `ps_signal_poll` can call
        `wrapper(env, signum)` at a safepoint, outside the signal context.
        The wrapper has the fixed `(env, signum)` shape the runtime calls, and
        it calls the handler with the signal number only (a native binary has
        no frame to pass).
        """
        self.signal_handlers = True
        if symbol == "ps_signal_install":
            all_args: list[dict[str, Any]] = _node_args(expr)
            handler = dict_to_dict(all_args[1])
            pair = self.emit_closure(handler)
            wrap = f"ps.signal.{self.signal_n}"
            self.signal_n = self.signal_n + 1
            self._emit_signal_wrapper(wrap)
            self._abi_decl("ps_signal_install", "void", ["i64", "ptr", "ptr"])
            self._call_void("ps_signal_install", [f"i64 {values[0]}", f"ptr @{wrap}", f"ptr {pair}"])
            return ""
        decl = "ps_signal_ignore" if symbol == "ps_signal_ignore" else "ps_signal_default"
        self._abi_decl(decl, "void", ["i64"])
        self._call_void(decl, [f"i64 {values[0]}"])
        return ""

    def _emit_signal_wrapper(self, symbol: str) -> None:
        """`ps.signal.N(env, signum)`: the fixed-shape entry the runtime calls.

        The env is the handler's `{impl, env}` pair: the first slot is the
        handler's implementation (env-first, so the call is
        `impl(handler_env, signum)`) and the second is the handler's own
        environment. A handler that takes the CPython frame as a second
        parameter keeps its default: a native binary has no frame.
        """
        out_lines = self.outline_lines
        out_lines.append(f"define internal void @{symbol}(ptr %env, i64 %signum) {{")
        out_lines.append("entry:")
        out_lines.append("  %impl = load ptr, ptr %env")
        out_lines.append("  %ip = getelementptr ptr, ptr %env, i64 1")
        out_lines.append("  %henv = load ptr, ptr %ip")
        out_lines.append("  call void %impl(ptr %henv, i64 %signum)")
        out_lines.append("  ret void")
        out_lines.append("}")
        out_lines.append("")

    def _emit_exit(self, value: str) -> str:
        self._abi_decl("exit", "void", ["i32"])
        narrow = self.tmp()
        self.line(f"{narrow} = trunc i64 {value} to i32")
        self._call_void("exit", [f"i32 {narrow}"])
        self.line("unreachable")
        self.terminated = 1
        return ""

    def _emit_exit_message(self, message: str) -> str:
        """`sys.exit(str)`: CPython raises `SystemExit(str)`, so the
        uncaught handler writes the message to stderr and exits 1, and an
        `except SystemExit` still catches it (issue #645). The SystemExit
        raise path carries both rules.
        """
        needed = self.needed
        needed.add("exc")
        self._abi_decl("ps_raise_msg", "void", ["i32", "i64", "ptr"])
        length, ptr = self._buf_parts(message)
        self.line(f"call void @ps_raise_msg(i32 {tacc(EXCEPTIONS, 'SystemExit')}, i64 {length}, ptr {ptr}) noreturn")
        self.line("unreachable")
        self.terminated = 1
        return ""

    def _emit_join(self, values: list[str]) -> str:
        count = len(values)
        slot = self.tmp()
        self.line(f"{slot} = alloca [{count} x %ps.buf]")
        for index, value in enumerate(values):
            dest = self.tmp()
            self.line(f"{dest} = getelementptr [{count} x %ps.buf], ptr {slot}, i64 0, i64 {index}")
            length = self.tmp()
            ptr = self.tmp()
            self.line(f"{length} = extractvalue %ps.str {value}, 0")
            self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
            len_ptr = self.tmp()
            data_ptr = self.tmp()
            self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {dest}, i32 0, i32 0")
            self.line(f"store i64 {length}, ptr {len_ptr}")
            self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {dest}, i32 0, i32 1")
            self.line(f"store ptr {ptr}, ptr {data_ptr}")
        first = self.tmp()
        self.line(f"{first} = getelementptr [{count} x %ps.buf], ptr {slot}, i64 0, i64 0")
        self._abi_decl("ps_path_join", "void", ["ptr", "i64", "ptr"])
        return self._buf_out("ps_path_join", [f"ptr {first}", f"i64 {count}"])

    def _emit_deque_store(self, expr: dict[str, Any], values: list[str]) -> str:
        all_args: list[dict[str, Any]] = _node_args(expr)
        arg1: dict[str, Any] = all_args[1]
        elem_t = _arg_type(arg1)
        slot = self._own_stash_cell(elem_t, values[1])
        symbol: str = _node_symbol(expr)
        self._abi_decl(symbol, "void", ["ptr", "ptr"])
        self._call_void(symbol, [f"ptr {values[0]}", f"ptr {slot}"])
        if self._type_kind(elem_t) in {"str", "bytes"}:
            self._release_str_value(values[1])
        return ""

    def _emit_deque_load(self, expr: dict[str, Any], values: list[str]) -> str:
        out = self._alloca(_memory_type(_type_of(expr)))
        symbol: str = _node_symbol(expr)
        self._abi_decl(symbol, "void", ["ptr", "ptr"])
        self._call_void(symbol, [f"ptr {values[0]}", f"ptr {out}"])
        return self._widen_cell(_type_of(expr), out)

    def _emit_class_cmp(self, expr: dict[str, Any], left: str, right: str) -> str:
        left_arg: dict[str, Any] = _node_left(expr)
        left_type: dict[str, Any] = _type_of(left_arg)
        name: str = self._t_name(left_type)
        op: str = _node_op(expr)
        if name == "Path":
            left_ptr = self.tmp()
            right_ptr = self.tmp()
            self.line(f"{left_ptr} = getelementptr %cls.Path, ptr {left}, i32 0, i32 1")
            self.line(f"{right_ptr} = getelementptr %cls.Path, ptr {right}, i32 0, i32 1")
            cmp = self._buf_cmp_cells(self._load("%ps.buf", left_ptr), self._load("%ps.buf", right_ptr))
        elif name in COMPARE_CLASSES or name == "TimeZone":
            # TimeZone reaches here only for `==`/`!=` - the lowering fences
            # ordering - and the single int64 field compares exactly through
            # the generic lex walk (issue #2040).
            if name == "DateTime":
                # Awareness is a runtime property, so the lexicographic field
                # order cannot implement CPython's semantics: ordering a naive
                # and an aware datetime raises TypeError, their equality is
                # simply false, and two aware values read as instants
                # (issue #1819). The runtime answers all three.
                symbol = "ps_dt_eqcmp" if op in {"==", "!="} else "ps_dt_cmp"
                self._abi_decl(symbol, "i32", ["ptr", "ptr"])
                cmp = self._call_ret("i32", symbol, [f"ptr {left}", f"ptr {right}"])
            else:
                fields: list[dict[str, Any]] = _class_fields(self.class_index[name])
                count: int = len(fields)
                self._abi_decl("ps_i64_lex", "i32", ["ptr", "ptr", "i64"])
                cmp = self._call_ret("i32", "ps_i64_lex", [f"ptr {left}", f"ptr {right}", f"i64 {count}"])
        else:
            # A user class without __eq__ compares by identity in CPython.
            if op not in {"==", "!="}:
                raise IRError(f"cannot order {name}")
            pred = "eq" if op == "==" else "ne"
            reg = self.tmp()
            self.line(f"{reg} = icmp {pred} ptr {left}, {right}")
            return reg
        pred = {"==": "eq", "!=": "ne", "<": "slt", "<=": "sle", ">": "sgt", ">=": "sge"}[op]
        reg = self.tmp()
        self.line(f"{reg} = icmp {pred} i32 {cmp}, 0")
        return reg

    def _emit_class_binary(self, expr: dict[str, Any], left: str, right: str) -> str:
        left_arg: dict[str, Any] = _node_left(expr)
        left_type: dict[str, Any] = _type_of(left_arg)
        left_name: str = self._t_name(left_type)
        right_arg: dict[str, Any] = _node_right(expr)
        right_type: dict[str, Any] = _type_of(right_arg)
        right_name: str = self._t_name(right_type)
        out_type: dict[str, Any] = _type_of(expr)
        out_name: str = self._t_name(out_type)
        mem = self._alloc_class(out_name)
        op: str = _node_op(expr)
        sign: str = "1" if op == "+" else "-1"
        if left_name in {"Date", "DateTime"} and right_name == "TimeDelta":
            symbol = "ps_date_add" if left_name == "Date" else "ps_dt_add"
            self._abi_decl(symbol, "void", ["ptr", "ptr", "i32", "ptr"])
            self._call_void(symbol, [f"ptr {left}", f"ptr {right}", f"i32 {sign}", f"ptr {mem}"])
            return mem
        if left_name == "TimeDelta" and right_name == "TimeDelta":
            self._abi_decl("ps_delta_add", "void", ["ptr", "ptr", "i32", "ptr"])
            self._call_void("ps_delta_add", [f"ptr {left}", f"ptr {right}", f"i32 {sign}", f"ptr {mem}"])
            return mem
        if op == "-" and left_name == right_name and left_name in {"Date", "DateTime"}:
            symbol = "ps_date_diff" if left_name == "Date" else "ps_dt_diff"
            self._abi_decl(symbol, "void", ["ptr", "ptr", "ptr"])
            self._call_void(symbol, [f"ptr {left}", f"ptr {right}", f"ptr {mem}"])
            return mem
        raise IRError(f"cannot emit {op} on {left_name}")

    def _emit_minmax(self, name: str, values: list[str], arg_types: list[dict[str, Any]]) -> str:
        kind: str = self._t_kind(arg_types[0])
        left, right = values
        if kind == "int":
            pred = "sle" if name == "min" else "sge"
            cmp = self.tmp()
            self.line(f"{cmp} = icmp {pred} i64 {left}, {right}")
            reg = self.tmp()
            self.line(f"{reg} = select i1 {cmp}, i64 {left}, i64 {right}")
            return reg
        if kind == "float":
            pred = "ole" if name == "min" else "oge"
            cmp = self.tmp()
            self.line(f"{cmp} = fcmp {pred} double {left}, {right}")
            reg = self.tmp()
            self.line(f"{reg} = select i1 {cmp}, double {left}, double {right}")
            return reg
        cmp = self._buf_cmp(left, right)
        pred = "sle" if name == "min" else "sge"
        flag = self.tmp()
        self.line(f"{flag} = icmp {pred} i32 {cmp}, 0")
        reg = self.tmp()
        self.line(f"{reg} = select i1 {flag}, %ps.str {left}, %ps.str {right}")
        return reg

    def _emit_reduce(self, expr: dict[str, Any]) -> str:
        all_args: list[dict[str, Any]] = _node_args(expr)
        arg0: dict[str, Any] = all_args[0]
        seq = self.emit_expr(arg0)
        arg0_type: dict[str, Any] = _type_of(arg0)
        elem: dict[str, Any] = _elem_of(arg0_type)
        llvm_t: str = _llvm_type(elem)
        needed = self.needed
        needed.add("seq")
        length = self._call_ret("i64", "ps_seq_len", [f"ptr {seq}"])
        acc_slot = self._alloca(llvm_t)
        idx_slot = self._alloca("i64")
        if len(all_args) == 2:
            arg1: dict[str, Any] = all_args[1]
            init = self.emit_expr(arg1)
            self.line(f"store {llvm_t} {init}, ptr {acc_slot}")
            self.line(f"store i64 0, ptr {idx_slot}")
        else:
            empty = self.tmp()
            self.line(f"{empty} = icmp eq i64 {length}, 0")
            bad = self.fresh("red.empty")
            ok = self.fresh("red.start")
            self.line(f"br i1 {empty}, label %{bad}, label %{ok}")
            self.terminated = 1
            self.block(bad)
            needed = self.needed
            needed.add("exc")
            self.line(f"call void @ps_raise_code(i32 {tacc(EXCEPTIONS, 'ValueError')}) noreturn")
            self.line("unreachable")
            self.terminated = 1
            self.block(ok)
            first = self._seq_at(seq, "0", elem)
            self.line(f"store {llvm_t} {first}, ptr {acc_slot}")
            self.line(f"store i64 1, ptr {idx_slot}")
        cond_l = self.fresh("red.cond")
        body_l = self.fresh("red.body")
        end_l = self.fresh("red.end")
        self.line(f"br label %{cond_l}")
        self.terminated = 1
        self.block(cond_l)
        idx = self._load("i64", idx_slot)
        cmp = self.tmp()
        self.line(f"{cmp} = icmp slt i64 {idx}, {length}")
        self.line(f"br i1 {cmp}, label %{body_l}, label %{end_l}")
        self.terminated = 1
        self.block(body_l)
        current = self._load(llvm_t, acc_slot)
        item = self._seq_at(seq, idx, elem)
        fn_name: str = _node_fn_name(expr)
        fn: dict[str, Any] = self.functions[fn_name]
        nxt = self.call_function(fn, [current, item])
        self.line(f"store {llvm_t} {nxt}, ptr {acc_slot}")
        bumped = self.tmp()
        self.line(f"{bumped} = add i64 {idx}, 1")
        self.line(f"store i64 {bumped}, ptr {idx_slot}")
        self.line(f"br label %{cond_l}")
        self.terminated = 1
        self.block(end_l)
        return self._load(llvm_t, acc_slot)

    def _seq_at(self, seq: str, index: str, elem: dict[str, Any]) -> str:
        needed = self.needed
        needed.add("seq")
        fast = self._seq_scalar_fast_get(seq, index, elem)
        if fast is not None:
            return fast
        out = self._alloca(_memory_type(elem))
        self.line(f"call void @ps_seq_get(ptr {seq}, i64 {index}, ptr {out})")
        return self._widen_cell(elem, out)

    def _emit_partial_stub(self, symbol: str, spec: dict[str, Any]) -> None:
        """`pa.partial.N(env, p...)`: load the bound arguments and the inner
        pair out of the env, then call the inner impl env-first with the
        bound arguments prepended."""
        bound: list[dict[str, Any]] = _spec_bound(spec)
        params: list[dict[str, Any]] = _spec_params(spec)
        spec_return: dict[str, Any] = _spec_return(spec)
        ret = _llvm_type(spec_return)
        plist: list[str] = ["ptr %env"]
        for index in range(len(params)):
            plist.append(f"{_llvm_type(params[index])} %p{index}")
        out_lines = self.out
        out_lines.append(f"define internal {ret} @{symbol}({', '.join(plist)}) {{")
        out_lines.append("entry:")
        args: list[str] = []
        for index in range(len(bound)):
            typ: dict[str, Any] = bound[index]
            if index == 0:
                out_lines.append(f"  %b{index} = load ptr, ptr %env")
            else:
                out_lines.append(f"  %g{index} = getelementptr ptr, ptr %env, i64 {index}")
                out_lines.append(f"  %b{index} = load ptr, ptr %g{index}")
            out_lines.append(f"  %v{index} = load {_llvm_type(typ)}, ptr %b{index}")
            args.append(f"{_llvm_type(typ)} %v{index}")
        out_lines.append(f"  %ip = getelementptr ptr, ptr %env, i64 {len(bound)}")
        out_lines.append("  %pc = load ptr, ptr %ip")
        out_lines.append("  %pp = load ptr, ptr %pc")
        out_lines.append("  %impl = load ptr, ptr %pp")
        out_lines.append("  %ip2 = getelementptr ptr, ptr %pp, i64 1")
        out_lines.append("  %env2 = load ptr, ptr %ip2")
        call_args: list[str] = ["ptr %env2"]
        call_args.extend(args)
        for index in range(len(params)):
            call_args.append(f"{_llvm_type(params[index])} %p{index}")
        if ret == "void":
            out_lines.append(f"  call void %impl({', '.join(call_args)})")
            out_lines.append("  ret void")
        else:
            out_lines.append(f"  %r = call {ret} %impl({', '.join(call_args)})")
            out_lines.append(f"  ret {ret} %r")
        out_lines.append("}")
        out_lines.append("")

    def _partial_symbol(self, spec: dict[str, Any]) -> str:
        spec_bound: list[dict[str, Any]] = _spec_bound(spec)
        spec_params: list[dict[str, Any]] = _spec_params(spec)
        spec_return: dict[str, Any] = _spec_return(spec)
        key: str = repr((spec_bound, spec_params, self._t_kind(spec_return)))
        symbol: str | None = self.partial_keys.get(key, None)
        if symbol is None:
            symbol = f"pa.partial.{self.partial_n}"
            self.partial_n = self.partial_n + 1
            tset(self.partial_keys, key, symbol)
            tset(self.partials, symbol, spec)
        return symbol

    def _thread_symbol(self, spec: dict[str, Any]) -> str:
        """The env-first stub a `to_thread` worker runs.

        The stub is the partial shim with one more job: it stores the
        callable's return value into the thread record, so the loop can
        hand it back to the awaiting frame.
        """
        spec_bound: list[dict[str, Any]] = _spec_bound(spec)
        spec_params: list[dict[str, Any]] = _spec_params(spec)
        spec_return: dict[str, Any] = _spec_return(spec)
        key: str = repr((spec_bound, spec_params, self._t_kind(spec_return)))
        symbol: str | None = self.thread_keys.get(key, None)
        if symbol is None:
            symbol = f"ps.thread.{self.thread_n}"
            self.thread_n = self.thread_n + 1
            tset(self.thread_keys, key, symbol)
            tset(self.threads, symbol, spec)
        return symbol

    def _emit_thread_stub(self, symbol: str, spec: dict[str, Any]) -> None:
        """`ps.thread.N(env, p...)`: the partial shim plus the result store.

        The env carries the bound arguments, the inner pair and the thread
        record. The stub calls the inner impl env-first with the bound
        arguments prepended, then copies the result into the record.

        The stub is `void`: its only caller is `ps_to_thread_body` in the
        runtime, which invokes it through `ps_call_fn` (`void (*)(void *)`)
        and discards the return. Spelling a struct return would change the
        calling convention — an aggregate wider than 16 bytes returns
        through a hidden sret pointer in the first register, so the C call
        site would hand the env in the second slot and the stub would read
        garbage for the env (the macOS arm64 ABI keeps the env in x0 and
        hides the sret pointer in x8, which is why the same binary
        segfaults only on x86-64).
        """
        bound: list[dict[str, Any]] = _spec_bound(spec)
        params: list[dict[str, Any]] = _spec_params(spec)
        spec_return: dict[str, Any] = _spec_return(spec)
        plist: list[str] = ["ptr %env"]
        for index in range(len(params)):
            plist.append(f"{_llvm_type(params[index])} %p{index}")
        # The stub is emitted outside the abi machinery, so it declares the
        # runtime call it makes itself.
        self._abi_decl("ps_to_thread_store", "void", ["ptr", "ptr", "i64"])
        out_lines = self.out
        out_lines.append(f"define internal void @{symbol}({', '.join(plist)}) {{")
        out_lines.append("entry:")
        args: list[str] = []
        for index in range(len(bound)):
            typ: dict[str, Any] = bound[index]
            if index == 0:
                out_lines.append("  %b0 = load ptr, ptr %env")
            else:
                out_lines.append(f"  %g{index} = getelementptr ptr, ptr %env, i64 {index}")
                out_lines.append(f"  %b{index} = load ptr, ptr %g{index}")
            out_lines.append(f"  %v{index} = load {_llvm_type(typ)}, ptr %b{index}")
            args.append(f"{_llvm_type(typ)} %v{index}")
        # The inner pair sits after the bound arguments.
        out_lines.append(f"  %ip = getelementptr ptr, ptr %env, i64 {len(bound)}")
        out_lines.append("  %pc = load ptr, ptr %ip")
        out_lines.append("  %pp = load ptr, ptr %pc")
        out_lines.append("  %impl = load ptr, ptr %pp")
        out_lines.append("  %ip2 = getelementptr ptr, ptr %pp, i64 1")
        out_lines.append("  %env2 = load ptr, ptr %ip2")
        # The thread record sits after the inner pair. The env entry packs
        # the record into a heap cell, so the stub loads it out of the cell.
        out_lines.append(f"  %ip3 = getelementptr ptr, ptr %env, i64 {len(bound) + 1}")
        out_lines.append("  %reccell = load ptr, ptr %ip3")
        out_lines.append("  %rec = load ptr, ptr %reccell")
        call_args: list[str] = ["ptr %env2"]
        call_args.extend(args)
        for index in range(len(params)):
            call_args.append(f"{_llvm_type(params[index])} %p{index}")
        ret = _llvm_type(spec_return)
        if ret == "void":
            # A None result: the record carries nothing, the store is the
            # worker's done flag alone.
            out_lines.append(f"  call void %impl({', '.join(call_args)})")
            out_lines.append("  ret void")
        else:
            out_lines.append(f"  %r = call {ret} %impl({', '.join(call_args)})")
            # The result travels into the record: the worker stores it, the
            # loop hands it back to the awaiting frame. A str result narrows
            # to the 16-byte prefix the record cell holds.
            spec_return_kind: str = self._t_kind(spec_return)
            if spec_return_kind in {"str", "bytes"}:
                out_lines.append("  %slot = alloca %ps.buf")
                out_lines.append("  %rn = extractvalue %ps.str %r, 0")
                out_lines.append("  %rp = extractvalue %ps.str %r, 1")
                out_lines.append("  %slen = getelementptr %ps.buf, ptr %slot, i32 0, i32 0")
                out_lines.append("  store i64 %rn, ptr %slen")
                out_lines.append("  %sdata = getelementptr %ps.buf, ptr %slot, i32 0, i32 1")
                out_lines.append("  store ptr %rp, ptr %sdata")
            else:
                out_lines.append(f"  %slot = alloca {ret}")
                out_lines.append(f"  store {ret} %r, ptr %slot")
            store_size: int = _elem_size(_spec_return(spec))
            out_lines.append(f"  call void @ps_to_thread_store(ptr %rec, ptr %slot, i64 {store_size})")
            out_lines.append("  ret void")
        out_lines.append("}")
        out_lines.append("")

    def _heap_cell(self, typ: dict[str, Any], value: str) -> str:
        needed = self.needed
        needed.add("alloc")
        cell = self._call_ret("ptr", "ps_alloc", [f"i64 {_elem_size(typ)}"])
        kind: str = self._t_kind(typ)
        if kind in {"str", "bytes"}:
            length = self.tmp()
            ptr = self.tmp()
            self.line(f"{length} = extractvalue %ps.str {value}, 0")
            self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
            len_ptr = self.tmp()
            data_ptr = self.tmp()
            self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {cell}, i32 0, i32 0")
            self.line(f"store i64 {length}, ptr {len_ptr}")
            self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {cell}, i32 0, i32 1")
            self.line(f"store ptr {ptr}, ptr {data_ptr}")
            return cell
        self.line(f"store {_llvm_type(typ)} {value}, ptr {cell}")
        return cell

    def _emit_task_result(self, expr: dict[str, Any], values: list[str]) -> str:
        """`ps_task_result(task, size)`: read the coroutine's result field.

        The result lives at offset 16 in the task's frame (field 0
        `.ps_state`, field 1 `.ps_task`, the layout coro.py guarantees); the
        size is the element size the awaited type carries. The read goes
        straight out of the frame, so the task record copies nothing.

        A failed task has no result: the read is preceded by the failure
        check (`ps_task_failure` re-raises the record's exception), so
        `task.result()` on a failed task raises, the way CPython's does.
        """
        all_args: list[dict[str, Any]] = _node_args(expr)
        arg0: dict[str, Any] = all_args[0]
        arg0_type: dict[str, Any] = _type_of(arg0)
        elem: dict[str, Any] = _elem_of(arg0_type)
        out = self._alloca(_memory_type(elem))
        self._abi_decl("ps_task_failure", "void", ["ptr"])
        self._call_void("ps_task_failure", [f"ptr {values[0]}"])
        symbol: str = _node_symbol(expr)
        self._abi_decl(symbol, "void", ["ptr", "i64", "ptr"])
        self._call_void(symbol, [f"ptr {values[0]}", f"i64 {_elem_size(elem)}", f"ptr {out}"])
        return self._widen_cell(elem, out)
