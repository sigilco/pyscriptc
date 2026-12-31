"""Call emission: builtins, module calls, method calls and constructors."""

from __future__ import annotations

from typing import Any

from pyscriptc.boxed import DEF_HANDLE_SYMBOL, INVOKE_SYMBOL, MOD_DEF_HANDLE_SYMBOL
from pyscriptc.emit._direct_borrow import _direct_lane_borrow_summary
from pyscriptc.emit._ir import (
    _arg_type,
    _callee_kind,
    _callee_module,
    _callee_name,
    _callee_receiver,
    _callee_tuple,
    _elem_of,
    _elem_size,
    _mark_fmt,
    _memory_type,
    _node_args,
    _node_callee,
    _node_symbol,
    _opt_int,
    _opt_str_or_none,
    _type_of,
)
from pyscriptc.emit._ir import (
    _has as _ir_has,
)

# boxed:begin
from pyscriptc.emit.llvm._base import EmitterBase

# boxed:end
from pyscriptc.errors import IRError
from pyscriptc.tacc import tget, thas
from pyscriptc.tirserde import dict_to_node, dict_to_type


def _has(expr: dict[str, Any], key: str) -> bool:
    """Whether an expression record carries a key at all."""
    return _ir_has(expr, key)


def _raw_callee_view(raw: dict[str, Any]) -> tuple[str, str, str, str]:
    """The `(kind, name, module, receiver)` tuple of a dict-spelled callee.

    The dict spelling carries `module` only on a module callee and
    `receiver` only on a method callee, so the optional reads stay
    conditional: the accessor raises on a missing key.
    """
    kind: str = _callee_kind(raw)
    name: str = _callee_name(raw)
    module: str = _callee_module(raw) if thas(raw, "module") else ""
    receiver: str = _callee_receiver(raw) if thas(raw, "receiver") else ""
    return kind, name, module, receiver


def _callee_view(expr: dict[str, Any]) -> tuple[str, str, str, str]:
    """The `(kind, name, module, receiver)` tuple of a call's callee.

    The callee reads through the typed `_irnode` record (#829): the record
    carries the callee's kind and its name, module or receiver. A call the
    escape hatch kept whole (the island call's payload keys, print's
    `sep`/`end`, sys.exit's `exitMessage`) has no record, so the dict
    spelling answers instead — the tag itself is the one shape both
    spellings agree on.
    """
    node: Any = dict_to_node(expr)
    if isinstance(node, dict):
        # The escape hatch kept the call whole: the callee is still a dict.
        return _raw_callee_view(_node_callee(expr))
    callee: Any = node.callee
    if callee is None:
        return _raw_callee_view(_node_callee(expr))
    ckind: str = callee.kind
    cname: str = callee.name
    cmodule: str = callee.module
    creceiver: str = callee.receiver
    return ckind, cname, cmodule, creceiver


def _callee_tuple_name(expr: dict[str, Any]) -> str:
    """The tuple class a method call packs its result into.

    The record carries the tuple class in its `tuple_` field; the dict
    spelling carries it in `tuple`. A method call without the spelling
    packs nothing, so the name is empty.
    """
    node: Any = dict_to_node(expr)
    if isinstance(node, dict):
        raw: dict[str, Any] = _node_callee(expr)
        return _callee_tuple(raw) if thas(raw, "tuple") else ""
    callee: Any = node.callee
    if callee is None:
        raw = _node_callee(expr)
        return _callee_tuple(raw) if thas(raw, "tuple") else ""
    return callee.tuple_


class CallsMixin(EmitterBase):
    def emit_call(self, expr: dict[str, Any]) -> str:
        # The dispatch reads the callee through the typed `_irnode` record
        # (#829): the callee's kind and name come off the record, never off
        # the raw dict keys. The `expr` dict still feeds the child paths —
        # `emit_expr` on the argument dicts — the same transitional boundary
        # the _stmts slice documents.
        ckind, cname, _cmodule, _creceiver = _callee_view(expr)
        args: list[dict[str, Any]] = _node_args(expr)
        values: list[str] = [self.emit_expr(arg) for arg in args]
        if ckind == "builtin":
            arg_types: list[dict[str, Any]] = [_arg_type(arg) for arg in args]
            return self.emit_builtin(cname, values, arg_types, expr)
        if ckind == "module":
            return self.emit_module_call(expr, values)
        if ckind == "method":
            return self.emit_method(expr, values)
        if ckind == "class":
            return self.emit_constructor(cname, values)
        if ckind == "value":
            return self.emit_value_call(expr, values)
        fn: dict[str, Any] | None = self.functions.get(cname)
        if fn is None:
            # Refs #641: the defining module planned the callee for the
            # island and the merged module emits no body for it. A crash
            # here is a planning hole; name the callee instead.
            raise IRError(f"call to {cname} has no lowered body (its module planned it for the island floor)")
        result = self.call_function(fn, values)
        self._release_borrowed_union_args(cname, args, values)
        return result

    def _release_borrowed_union_args(self, cname: str, args: list[dict[str, Any]], values: list[str]) -> None:
        """End caller-owned union construction temporaries passed to proven borrows.

        The direct lane passes object-shaped parameters as borrows. A union
        construction written directly in the argument list therefore has no
        owner left once the call returns: unlike a scalar argument, lowering
        it allocated a cell. Release only the exact temporary shape and only
        when the whole-program borrow proof says the callee never moves that
        parameter past the call; every other shape keeps the conservative
        leak rather than risking a use-after-free.
        """
        releasable: list[str] = []
        for index, (arg, value) in enumerate(zip(args, values, strict=True)):
            if tget(arg, "kind") != "call":
                continue
            if not str(tget(arg, "symbol") or "").startswith("ps_union_new_"):
                continue
            summary = self._dl_borrow_summary
            if summary is None:
                summary = _direct_lane_borrow_summary(self.module, set())
                self._dl_borrow_summary = summary
            if index not in summary.get(cname, set()):
                continue
            releasable.append(value)
        if not releasable:
            return
        self._abi_decl("ps_obj_release", "void", ["ptr"])
        for value in releasable:
            self.line(f"call void @ps_obj_release(ptr {value})")

    def emit_builtin(self, name: str, values: list[str], arg_types: list[dict[str, Any]], expr: dict[str, Any]) -> str:
        if name == "print":
            self._emit_print(values, arg_types, expr)
            return ""
        # The kind of the first argument, read only for the builtins that
        # dispatch on it. The `T` record carries the tag; the dict stays
        # for the `_llvm_type` family the sibling mixins still spell.
        at0: dict[str, Any] = arg_types[0]
        at0_t: Any = dict_to_type(at0)
        arg_kind: str = at0_t.kind
        if name == "len" and arg_kind == "str":
            # The code-point count: field 2 (field 0 is the byte length).
            reg = self.tmp()
            self.line(f"{reg} = extractvalue %ps.str {values[0]}, 2")
            self._release_str_value(values[0])
            return reg
        if name == "len" and arg_kind == "bytes":
            reg = self.tmp()
            self.line(f"{reg} = extractvalue %ps.str {values[0]}, 0")
            self._release_str_value(values[0])
            return reg
        if name == "len" and arg_kind == "list":
            needed: set[str] = self.needed
            needed.add("seq")
            return self._call_ret("i64", "ps_seq_len", [f"ptr {values[0]}"])
        if name == "len" and arg_kind == "bytearray":
            # The mutable byte sequence is the same header shape (issue #2477):
            # the length field rides where every sequence carries it.
            needed = self.needed
            needed.add("seq")
            return self._call_ret("i64", "ps_seq_len", [f"ptr {values[0]}"])
        if name == "len" and arg_kind == "dict":
            needed = self.needed
            needed.add("map")
            return self._call_ret("i64", "ps_map_len", [f"ptr {values[0]}"])
        if name == "len" and arg_kind == "dynval":
            # The arm dispatch lives in the runtime (issue #1661): the seq
            # length, the map size or the str code-point count.
            self._abi_decl("ps_dyn_len", "i64", ["ptr"])
            return self._call_ret("i64", "ps_dyn_len", [f"ptr {values[0]}"])
        if name == "len" and arg_kind == "class" and at0_t.name == "Deque":
            self._abi_decl("ps_deque_len", "i64", ["ptr"])
            return self._call_ret("i64", "ps_deque_len", [f"ptr {values[0]}"])
        if name == "id":
            # CPython's id() is the object's address; same here for heap values.
            # str/bytes carry their buffer in field 1 — the stable identity.
            reg = self.tmp()
            if arg_kind in {"str", "bytes"}:
                ptr = self.tmp()
                self.line(f"{ptr} = extractvalue %ps.str {values[0]}, 1")
                self.line(f"{reg} = ptrtoint ptr {ptr} to i64")
                return reg
            self.line(f"{reg} = ptrtoint ptr {values[0]} to i64")
            return reg
        if name in {"min", "max"}:
            return self._emit_minmax(name, values, arg_types)
        if name == "int":
            if arg_kind == "int":
                # int(x) of an int is the identity conversion; the value
                # already is the result.
                return values[0]
            if arg_kind == "bool":
                reg = self.tmp()
                self.line(f"{reg} = zext i1 {values[0]} to i64")
                return reg
            if arg_kind in {"bytes", "str"}:
                # The bytes kind strips ASCII whitespace only (#1424); str
                # keeps ps_int_from_bytes, the name the IR spells for both kinds.
                isym: str = "ps_int_from_buf" if arg_kind == "bytes" else "ps_int_from_bytes"
                self._abi_decl(isym, "i64", ["i64", "ptr"])
                parts1: tuple[str, str] = self._buf_parts(values[0])
                length: str = parts1[0]
                ptr: str = parts1[1]
                reg = self._call_ret("i64", isym, [f"i64 {length}", f"ptr {ptr}"])
                self._release_str_value(values[0])
                return reg
            needed = self.needed
            needed.add("math")
            return self._call_ret("i64", "ps_float_to_int", [f"double {values[0]}"])
        if name == "float" and arg_kind == "float":
            # float(x) of a float is the identity conversion.
            return values[0]
        if name == "float" and arg_kind == "bool":
            wide = self.tmp()
            self.line(f"{wide} = zext i1 {values[0]} to i64")
            reg = self.tmp()
            self.line(f"{reg} = sitofp i64 {wide} to double")
            return reg
        if name == "float" and arg_kind == "str":
            self._abi_decl("ps_float_from_str", "double", ["i64", "ptr"])
            parts2: tuple[str, str] = self._buf_parts(values[0])
            length: str = parts2[0]
            ptr: str = parts2[1]
            reg = self._call_ret("double", "ps_float_from_str", [f"i64 {length}", f"ptr {ptr}"])
            self._release_str_value(values[0])
            return reg
        if name == "str":
            kind: str = arg_kind
            if kind == "str":
                return values[0]
            if kind == "int":
                self._abi_decl("ps_i64_str", "void", ["i64", "ptr"])
                return self._buf_out("ps_i64_str", [f"i64 {values[0]}"])
            if kind == "float":
                self._abi_decl("ps_f64_str", "void", ["double", "ptr"])
                return self._buf_out("ps_f64_str", [f"double {values[0]}"])
            if kind == "bool":
                t_len = self.tmp()
                t_ptr = self.tmp()
                self.line(f"{t_len} = select i1 {values[0]}, i64 4, i64 5")
                self.line(
                    f"{t_ptr} = select i1 {values[0]}, ptr {self.immortal_global('boolT', b'True')}, "
                    f"ptr {self.immortal_global('boolF', b'False')}"
                )
                # "True"/"False" are ASCII: the count is the byte count and
                # the flag is set.
                agg = self.tmp()
                p1 = self.tmp()
                p2 = self.tmp()
                ret = self.tmp()
                self.line(f"{agg} = insertvalue %ps.str poison, i64 {t_len}, 0")
                self.line(f"{p1} = insertvalue %ps.str {agg}, ptr {t_ptr}, 1")
                self.line(f"{p2} = insertvalue %ps.str {p1}, i64 {t_len}, 2")
                self.line(f"{ret} = insertvalue %ps.str {p2}, i32 1, 3")
                return ret
            if kind == "bytes":
                self._abi_decl("ps_repr_bytes", "void", ["i64", "ptr", "ptr"])
                parts3: tuple[str, str] = self._buf_parts(values[0])
                length: str = parts3[0]
                ptr: str = parts3[1]
                return self._buf_out("ps_repr_bytes", [f"i64 {length}", f"ptr {ptr}"])
            if kind == "exc":
                self._abi_decl("ps_exc_str", "void", ["ptr", "ptr"])
                return self._buf_out("ps_exc_str", [f"ptr {values[0]}"])
            if kind == "class" and at0_t.name == "Path":
                self._abi_decl("ps_path_posix", "void", ["ptr", "ptr"])
                return self._buf_out("ps_path_posix", [f"ptr {values[0]}"])
        raise IRError(f"no LLVM lowering for builtin {name}")

    def emit_module_call(self, expr: dict[str, Any], values: list[str]) -> str:
        _ckind, name, module, _creceiver = _callee_view(expr)
        args: list[dict[str, Any]] = _node_args(expr)
        typ: dict[str, Any] = _type_of(expr)
        if _has(expr, "fn"):
            return self._emit_reduce(expr)
        if name == "exit":
            if _has(expr, "exitMessage"):
                return self._emit_exit_message(values[0])
            return self._emit_exit(values[0])
        if module == "atexit" and name == "register":
            return self._emit_atexit(expr)
        if _has(expr, "symbol"):
            symbol: str = _node_symbol(expr)
            if symbol in {"ps_signal_install", "ps_signal_ignore", "ps_signal_default"}:
                return self._emit_signal(expr, values, symbol)
        if _has(expr, "symbol"):
            symbol: str = _node_symbol(expr)
            if symbol in {"ps_math_factorial", "ps_math_lcm", "ps_math_comb", "ps_math_perm", "ps_math_isqrt"}:
                # The int helpers (factorial, lcm, comb, perm, isqrt) ride
                # the `_abi_call` shape: the `_math_*` declares carry i64
                # params, not doubles.
                return self._emit_math_int(symbol, values)
            if symbol == "ps_math_fma":
                self._abi_decl(symbol, "double", ["double"] * len(values))
                self.needed.add("math")
                return self._call_ret("double", symbol, [f"double {value}" for value in values])
            if symbol == "ps_exc_payload":
                # str(e) over a user exception class (issue #448): the class
                # instance the record carries as its payload, the receiver
                # the lowered `__str__` call reads its fields off.
                self._abi_decl("ps_exc_payload", "ptr", ["ptr"])
                return self._call_ret("ptr", "ps_exc_payload", [f"ptr {values[0]}"])
            if symbol == "ps_path_join":
                return self._emit_join(values)
            if symbol in {"ps_deque_append", "ps_deque_appendleft"}:
                return self._emit_deque_store(expr, values)
            if symbol in {"ps_deque_pop", "ps_deque_popleft"}:
                return self._emit_deque_load(expr, values)
            if symbol == "ps_task_result":
                return self._emit_task_result(expr, values)
            if symbol in {"ps_cfuture_result", "ps_cfuture_result_wait"}:
                elem = typ
                mem = "i8" if self._type_kind(elem) == "none" else _memory_type(elem)
                size = 0 if self._type_kind(elem) == "none" else _elem_size(elem)
                out = self._alloca(mem)
                if symbol == "ps_cfuture_result":
                    self._abi_decl(symbol, "void", ["ptr", "double", "i64", "ptr"])
                    self._call_void(symbol, [f"ptr {values[0]}", f"double {values[1]}", f"i64 {size}", f"ptr {out}"])
                else:
                    self._abi_decl(symbol, "void", ["ptr", "i64", "ptr"])
                    self._call_void(symbol, [f"ptr {values[0]}", f"i64 {size}", f"ptr {out}"])
                if self._type_kind(elem) == "none":
                    return "0"
                return self._widen_cell(elem, out)
            if symbol == "ps_queue_put":
                # The item travels as a pointer to a stashed slot, the shape
                # `deque.append` uses: the queue stores element-sized slots.
                stash_args: list[dict[str, Any]] = _node_args(expr)
                stash_arg: dict[str, Any] = stash_args[2]
                stash_typ: dict[str, Any] = _arg_type(stash_arg)
                slot = self._own_stash_cell(stash_typ, values[2])
                self._abi_decl("ps_queue_put", "void", ["ptr", "i64", "ptr"])
                self._call_void("ps_queue_put", [f"ptr {values[0]}", f"i64 {values[1]}", f"ptr {slot}"])
                if self._type_kind(stash_typ) in {"str", "bytes"}:
                    self._release_str_value(values[2])
                return ""
            if symbol == "ps_queue_get":
                out = self._alloca(_memory_type(typ))
                self._abi_decl("ps_queue_get", "void", ["ptr", "i64", "ptr"])
                self._call_void("ps_queue_get", [f"ptr {values[0]}", f"i64 {values[1]}", f"ptr {out}"])
                return self._widen_cell(typ, out)
            if symbol == "ps_aqueue_put":
                # The item travels as a pointer to a stashed slot, the shape
                # `deque.append` uses: the queue stores element-sized slots.
                aq_args: list[dict[str, Any]] = _node_args(expr)
                aq_arg: dict[str, Any] = aq_args[1]
                aq_typ: dict[str, Any] = _arg_type(aq_arg)
                slot = self._own_stash_cell(aq_typ, values[1])
                self._abi_decl("ps_aqueue_put", "i64", ["ptr", "ptr"])
                reg = self._call_ret("i64", "ps_aqueue_put", [f"ptr {values[0]}", f"ptr {slot}"])
                if self._type_kind(aq_typ) in {"str", "bytes"}:
                    self._release_str_value(values[1])
                return reg
            if symbol == "ps_aqueue_taken":
                # The element the take removed rides out through an out pointer.
                elem: dict[str, Any] = typ
                out = self._alloca(_memory_type(elem))
                self._abi_decl("ps_aqueue_taken", "void", ["ptr", "i64", "ptr"])
                self._call_void("ps_aqueue_taken", [f"ptr {values[0]}", f"i64 {_elem_size(elem)}", f"ptr {out}"])
                return self._widen_cell(elem, out)
            if symbol == "ps_to_thread_result":
                elem = typ
                out = self._alloca(_memory_type(elem))
                self._abi_decl("ps_to_thread_result", "void", ["ptr", "i64", "ptr"])
                self._call_void("ps_to_thread_result", [f"ptr {values[0]}", f"i64 {_elem_size(elem)}", f"ptr {out}"])
                return self._widen_cell(elem, out)
            if symbol == "ps_to_thread_new":
                return self._emit_to_thread_new(expr, values)
            if symbol == "ps_to_thread_start":
                return self._emit_to_thread_start(expr, values)
            if symbol == "ps_list_push":
                return self._emit_list_push(expr, values)
            if symbol == "ps_seq_fill_splice":
                return self._emit_seq_fill_splice(expr, values)
            if symbol.startswith("ps_exc_isa_value:"):
                # isinstance(e, Exc): the wanted code rides in the symbol name;
                # the runtime walks the parent chain off the caught value.
                needed: set[str] = self.needed
                needed.add("exc")
                code: str = symbol.split(":", 1)[1]
                self._abi_decl("ps_exc_isa_value", "i32", ["ptr", "i32"])
                raw = self._call_ret("i32", "ps_exc_isa_value", [f"ptr {values[0]}", f"i32 {code}"])
                return self._flag(raw)
            if symbol.startswith("ps_obj_layout_is:") or symbol.startswith("ps_union_obj_layout_is:"):
                # A subclass test inside a union arm: the concrete class name
                # rides in the symbol because layout ids are emitter-side
                # numbering, while the runtime only compares the rc word.
                base, class_name = symbol.split(":", 1)
                layout = self._layout_ids().get(class_name, 0)
                self._abi_decl(base, "i32", ["ptr", "i64"])
                raw_layout = self._call_ret("i32", base, [f"ptr {values[0]}", f"i64 {layout}"])
                return self._flag(raw_layout)
            if symbol.startswith("ps_dyn_is:"):
                # isinstance(v, T) on a dynamic value (issue #1226): the arm
                # rides in the symbol name and the runtime reads the cell's
                # tag. An int arm also matches a bool cell, because
                # CPython's bool is a subclass of int.
                needed = self.needed
                needed.add("dyn")
                arm: str = symbol.split(":", 1)[1]
                self._abi_decl("ps_dyn_is", "i32", ["ptr", "i32"])
                raw = self._call_ret("i32", "ps_dyn_is", [f"ptr {values[0]}", f"i32 {arm}"])
                return self._flag(raw)
            if symbol == "ps_dyn_truth":
                # Truthiness of a dynamic value: the runtime dispatches on
                # the cell's arm, the same dispatch CPython's truth test runs.
                self.needed.add("dyn")
                self._abi_decl("ps_dyn_truth", "i32", ["ptr"])
                raw_truth = self._call_ret("i32", "ps_dyn_truth", [f"ptr {values[0]}"])
                return self._flag(raw_truth)
            if symbol == "ps_dyn_get_str":
                # The narrowed read of the str arm (issue #1280): the cell
                # carries the 16-byte prefix, the compiler's `str` value is
                # the four-field header, so the projection fills the count
                # and the flag out pointers and the emitter assembles the
                # %ps.str aggregate from the five values.
                needed = self.needed
                needed.add("dyn")
                nbytes = self._alloca("i64")
                data = self._alloca("ptr")
                nchars = self._alloca("i64")
                flags = self._alloca("i32")
                self._abi_decl("ps_dyn_get_str", "void", ["ptr", "ptr", "ptr", "ptr", "ptr"])
                self._call_void(
                    "ps_dyn_get_str",
                    [f"ptr {values[0]}", f"ptr {nbytes}", f"ptr {data}", f"ptr {nchars}", f"ptr {flags}"],
                )
                length = self.tmp()
                raw_ptr = self.tmp()
                count = self.tmp()
                flag = self.tmp()
                self.line(f"{length} = load i64, ptr {nbytes}")
                self.line(f"{raw_ptr} = load ptr, ptr {data}")
                self.line(f"{count} = load i64, ptr {nchars}")
                self.line(f"{flag} = load i32, ptr {flags}")
                agg = self.tmp()
                p1 = self.tmp()
                p2 = self.tmp()
                p3 = self.tmp()
                self.line(f"{agg} = insertvalue %ps.str poison, i64 {length}, 0")
                self.line(f"{p1} = insertvalue %ps.str {agg}, ptr {raw_ptr}, 1")
                self.line(f"{p2} = insertvalue %ps.str {p1}, i64 {count}, 2")
                self.line(f"{p3} = insertvalue %ps.str {p2}, i32 {flag}, 3")
                # The projection is a read of backing the dynamic cell owns:
                # the returned evaluation reference needs its own count before
                # the consuming operation releases it.
                retained = self.tmp()
                self.line(f"{retained} = extractvalue %ps.str {p3}, 1")
                self._abi_decl("ps_rt_str_retain", "void", ["ptr"])
                self.line(f"call void @ps_rt_str_retain(ptr {retained})")
                return p3
            if symbol in {"ps_dyn_int", "ps_dyn_float", "ps_dyn_bool", "ps_dyn_list", "ps_dyn_dict"}:
                # The narrowed read of a scalar or heap arm (issue #1280):
                # the tag test already proved the arm, so the projection is
                # the payload load off the cell. The bool payload rides i64
                # (the cell's word) and the compiler's bool is an i1.
                needed = self.needed
                needed.add("dyn")
                if symbol == "ps_dyn_bool":
                    self._abi_decl(symbol, "i64", ["ptr"])
                    wide = self._call_ret("i64", symbol, [f"ptr {values[0]}"])
                    flag = self.tmp()
                    self.line(f"{flag} = icmp ne i64 {wide}, 0")
                    return flag
                ret = "i64" if symbol == "ps_dyn_int" else "double" if symbol == "ps_dyn_float" else "ptr"
                self._abi_decl(symbol, ret, ["ptr"])
                return self._call_ret(ret, symbol, [f"ptr {values[0]}"])
            if symbol in {"ps_map_del", "ps_map_del_owning"}:
                needed = self.needed
                needed.add("map")
                del_args: list[dict[str, Any]] = _node_args(expr)
                del_arg: dict[str, Any] = del_args[1]
                del_typ: dict[str, Any] = _arg_type(del_arg)
                key = self._stash_map_key(del_typ, values[1])
                self._abi_decl(symbol, "void", ["ptr", "ptr"])
                self._call_void(symbol, [f"ptr {values[0]}", f"ptr {key}"])
                if dict_to_type(del_typ).kind in {"str", "bytes"}:
                    self._release_str_value(values[1])
                return ""
            if symbol == "ps_copy_deep":
                return self._emit_copy_deep(expr, values)
            if symbol == "ps_dict_items":
                # The element is a synthetic tuple_N class; the C side packs key
                # and value cells at byte offsets read off the class layout.
                tname: str = dict_to_type(_elem_of(typ)).name
                size_ptr = self.tmp()
                size = self.tmp()
                self.line(f"{size_ptr} = getelementptr %cls.{tname}, ptr null, i64 1")
                self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
                voff_ptr = self.tmp()
                voff = self.tmp()
                self.line(f"{voff_ptr} = getelementptr %cls.{tname}, ptr null, i32 0, i32 2")
                self.line(f"{voff} = ptrtoint ptr {voff_ptr} to i64")
                koff_ptr = self.tmp()
                koff = self.tmp()
                self.line(f"{koff_ptr} = getelementptr %cls.{tname}, ptr null, i32 0, i32 1")
                self.line(f"{koff} = ptrtoint ptr {koff_ptr} to i64")
                self._abi_decl("ps_dict_items", "ptr", ["ptr", "i64", "i64", "i64", "i64"])
                # The elem type reads through the `T` record: `tname` is the
                # class name, and the element record the `_elem_of` walk
                # spells is the same one `dict_to_type` returns.
                # Slice (d): the rows are born counted - the rc word of the
                # synthetic tuple class rides as the fifth argument, and the
                # seq owns them through its object cell kind.
                rcword = self._class_rc_word(tname)
                return self._call_ret(
                    "ptr",
                    "ps_dict_items",
                    [f"ptr {values[0]}", f"i64 {voff}", f"i64 {size}", f"i64 {koff}", f"i64 {rcword}"],
                )
            if symbol == "ps_re_findall_groups":
                # The rows are synthetic tuple_N records, the same shape the
                # dict items rows carry: the C side packs the group bufs at
                # the class layout - the first field offset and the class
                # size ride as arguments, the rc word makes the row counted.
                tname_fg: str = dict_to_type(_elem_of(typ)).name
                size_fg_ptr = self.tmp()
                size_fg = self.tmp()
                self.line(f"{size_fg_ptr} = getelementptr %cls.{tname_fg}, ptr null, i64 1")
                self.line(f"{size_fg} = ptrtoint ptr {size_fg_ptr} to i64")
                foff_fg_ptr = self.tmp()
                foff_fg = self.tmp()
                self.line(f"{foff_fg_ptr} = getelementptr %cls.{tname_fg}, ptr null, i32 0, i32 1")
                self.line(f"{foff_fg} = ptrtoint ptr {foff_fg_ptr} to i64")
                rcword_fg = self._class_rc_word(tname_fg)
                pat_len, pat_ptr = self._buf_parts(values[0])
                text_len, text_ptr = self._buf_parts(values[1])
                self._abi_decl("ps_re_findall_groups", "ptr", ["i64", "ptr", "i64", "ptr", "i64", "i64", "i64", "i64"])
                return self._call_ret(
                    "ptr",
                    "ps_re_findall_groups",
                    [
                        f"i64 {pat_len}",
                        f"ptr {pat_ptr}",
                        f"i64 {text_len}",
                        f"ptr {text_ptr}",
                        f"i64 {values[2]}",
                        f"i64 {size_fg}",
                        f"i64 {foff_fg}",
                        f"i64 {rcword_fg}",
                    ],
                )
            if symbol == "ps_email_items":
                # The element is the synthetic (str, str) tuple class; the
                # C side packs the pair cells at the class layout, the shape
                # `dict.items` uses.
                tname2: str = dict_to_type(_elem_of(typ)).name
                size2_ptr = self.tmp()
                size2 = self.tmp()
                self.line(f"{size2_ptr} = getelementptr %cls.{tname2}, ptr null, i64 1")
                self.line(f"{size2} = ptrtoint ptr {size2_ptr} to i64")
                voff2_ptr = self.tmp()
                voff2 = self.tmp()
                self.line(f"{voff2_ptr} = getelementptr %cls.{tname2}, ptr null, i32 0, i32 2")
                self.line(f"{voff2} = ptrtoint ptr {voff2_ptr} to i64")
                koff2_ptr = self.tmp()
                koff2 = self.tmp()
                self.line(f"{koff2_ptr} = getelementptr %cls.{tname2}, ptr null, i32 0, i32 1")
                self.line(f"{koff2} = ptrtoint ptr {koff2_ptr} to i64")
                self._abi_decl("ps_email_items", "ptr", ["ptr", "i64", "i64", "i64"])
                return self._call_ret(
                    "ptr", "ps_email_items", [f"ptr {values[0]}", f"i64 {voff2}", f"i64 {size2}", f"i64 {koff2}"]
                )
            if symbol == "ps_os_walk":
                # The element is the synthetic (str, list[str], list[str]) tuple
                # class; the C side builds one heap record per walk row at the
                # class layout (path cell, dirs cell, files cell).
                needed = self.needed
                needed.add("seq")
                tname = dict_to_type(_elem_of(typ)).name
                size_ptr = self.tmp()
                size = self.tmp()
                self.line(f"{size_ptr} = getelementptr %cls.{tname}, ptr null, i64 1")
                self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
                self._abi_decl("ps_os_walk", "ptr", ["i64", "ptr", "i64"])
                parts4: tuple[str, str] = self._buf_parts(values[0])
                length: str = parts4[0]
                ptr: str = parts4[1]
                return self._call_ret("ptr", "ps_os_walk", [f"i64 {length}", f"ptr {ptr}", f"i64 {size}"])
            if symbol == "ps_os_fspath":
                self._abi_decl("ps_os_fspath", "void", ["i64", "ptr", "ptr"])
                parts5: tuple[str, str] = self._buf_parts(values[0])
                length5: str = parts5[0]
                ptr5: str = parts5[1]
                return self._buf_out("ps_os_fspath", [f"i64 {length5}", f"ptr {ptr5}"])
            if symbol == "ps_str_format":
                # args[0] is the format string; the rest marshal into %ps.arg.
                count = len(values) - 1
                nkw: int = 0
                nkw = _opt_int(expr, "format_kwnames", 0)
                style_name: str | None = _opt_str_or_none(expr, "format_style")
                if style_name is None:
                    style_name = "percent"
                style: int = {"percent": 0, "dot": 1, "map": 2}[style_name]
                if count:
                    self._ensure_arg_type()
                    fmt_slot = self.tmp()
                    self.line(f"{fmt_slot} = alloca [{count} x %ps.arg]")
                    for index in range(count):
                        base = self.tmp()
                        self.line(f"{base} = getelementptr [{count} x %ps.arg], ptr {fmt_slot}, i64 0, i64 {index}")
                        fmt_arg: dict[str, Any] = args[index + 1]
                        fmt_typ: dict[str, Any] = _arg_type(fmt_arg)
                        self._store_ps_arg(base, values[index + 1], _mark_fmt(fmt_typ))
                    arg_ptr = self.tmp()
                    self.line(f"{arg_ptr} = getelementptr [{count} x %ps.arg], ptr {fmt_slot}, i64 0, i64 0")
                else:
                    arg_ptr = "null"
                parts5: tuple[str, str] = self._buf_parts(values[0])
                flen: str = parts5[0]
                fptr: str = parts5[1]
                self._abi_decl("ps_str_format", "void", ["i64", "ptr", "ptr", "i64", "i64", "i64", "ptr"])
                return self._buf_out(
                    "ps_str_format",
                    [
                        f"i64 {flen}",
                        f"ptr {fptr}",
                        f"ptr {arg_ptr}",
                        f"i64 {count}",
                        f"i64 {nkw}",
                        f"i64 {style}",
                    ],
                )
            if symbol == "ps_loop_call_threadsafe":
                return self._emit_loop_call_threadsafe(expr, values)
            if symbol == "ps_thread_new":
                return self._emit_thread_new(expr)
            if symbol == "ps_timer_new":
                return self._emit_timer_new(expr, values)
            if symbol == "ps_cond_init":
                # `Condition()`: the runtime owns the record; the value is its
                # pointer, allocated here and initialized by ps_cond_init.
                needed = self.needed
                needed.add("alloc")
                cond_slot = self._call_ret("ptr", "ps_alloc", ["i64 96"])
                self._abi_decl("ps_cond_init", "void", ["ptr"])
                self._call_void("ps_cond_init", [f"ptr {cond_slot}"])
                return cond_slot
            # boxed:begin
            if symbol == "ps_island_call":
                return self._emit_island_call(expr, values)
            if symbol == INVOKE_SYMBOL:
                return self._emit_island_fn_call(expr, values)
            if symbol == DEF_HANDLE_SYMBOL:
                return self._emit_island_def_handle(expr)
            if symbol == MOD_DEF_HANDLE_SYMBOL:
                return self._emit_island_mod_def_handle(expr)
            if symbol == "ps_island_getattr":
                return self._emit_island_getattr(expr, values)
            if symbol == "ps_island_getitem":
                return self._emit_island_getitem(expr, values)
            if symbol == "ps_island_unmarshal":
                return self._emit_island_unmarshal(expr, values)
            # boxed:end
            if module == "pyscriptc_ndarray":
                # The ndarray surface (issue #496): every call here carries
                # the runtime symbol the lowering attached.
                return self._nd_emit(expr, values)
            return self._emit_abi(expr, values)
        if module == "math":
            return self._emit_math(name, values)
        if module == "re":
            needed = self.needed
            needed.add("re")
            return self._emit_re(name, values)
        if module in {"json", "orjson"}:
            # orjson is the pack over the same writer and reader: dumps comes
            # back as bytes, loads accepts str or bytes through the same
            # (len, ptr) ABI.
            needed = self.needed
            needed.add("json")
            if name == "loads":
                # A bytes input decodes through ps_json_loads_bytes: the
                # buffer is validated as UTF-8 the way CPython's decode does
                # before the parse; a str is already a UTF-8 buffer.
                loads_symbol = "ps_json_loads_bytes" if self._t_kind(_arg_type(args[0])) == "bytes" else "ps_json_loads"
                return self._emit_json_loads(values[0], typ, loads_symbol)
            json_arg: dict[str, Any] = args[0]
            json_typ: dict[str, Any] = _arg_type(json_arg)
            flags: int = _opt_int(expr, "json_flags", 0)
            exclude = frozenset(tget(expr, "json_exclude") or ())
            include = frozenset(tget(expr, "json_include") or ())
            if tget(expr, "json_exclude_none"):
                flags |= 0x80000
            return self._emit_json_dumps(values[0], json_typ, flags, exclude, include)
        if module == "urllib.parse":
            needed = self.needed
            needed.add("url")
            return self._emit_url(name, values)
        if module == "base64":
            needed = self.needed
            needed.add("b64")
            return self._emit_b64(name, values)
        if module == "hashlib":
            needed = self.needed
            needed.add("hash")
            return self._emit_hash(name, values)
        if module == "struct":
            needed = self.needed
            needed.add("struct")
            return self._emit_struct(name, values, args, typ)
        raise IRError(f"no LLVM lowering for {module}.{name}")

    def emit_method(self, expr: dict[str, Any], values: list[str]) -> str:
        _ckind, name, _cmodule, receiver = _callee_view(expr)
        kind: str = "str"
        if receiver:
            kind = receiver
        tuple_name: str = _callee_tuple_name(expr)
        if receiver == "int":
            # The scalar numeric methods take the register value, no buffer.
            if name in {"bit_count", "bit_length"}:
                isym: str = f"ps_int_{name}"
                self._abi_decl(isym, "i64", ["i64"])
                return self._call_ret("i64", isym, [f"i64 {values[0]}"])
            if name == "is_integer":
                self._abi_decl("ps_int_is_integer", "i64", ["i64"])
                return self._flag(self._call_ret("i64", "ps_int_is_integer", [f"i64 {values[0]}"]), "i64")
            if name == "as_integer_ratio":
                mem = self._alloc_class(tuple_name)
                self._abi_decl("ps_int_ratio", "void", ["i64", "ptr"])
                self._call_void("ps_int_ratio", [f"i64 {values[0]}", f"ptr {mem}"])
                return mem
            if name == "to_bytes":
                blen, bptr = self._buf_parts(values[2])
                wide = self.tmp()
                self.line(f"{wide} = zext i1 {values[3]} to i64")
                self._abi_decl("ps_int_to_bytes", "void", ["i64", "i64", "i64", "ptr", "i64", "ptr"])
                return self._buf_out(
                    "ps_int_to_bytes",
                    [f"i64 {values[0]}", f"i64 {values[1]}", f"i64 {blen}", f"ptr {bptr}", f"i64 {wide}"],
                )
        if receiver == "float" and name == "as_integer_ratio":
            mem = self._alloc_class(tuple_name)
            self._abi_decl("ps_float_ratio", "void", ["double", "ptr"])
            self._call_void("ps_float_ratio", [f"double {values[0]}", f"ptr {mem}"])
            return mem
        if receiver == "float" and name == "hex":
            self._abi_decl("ps_float_hex", "void", ["double", "ptr"])
            return self._buf_out("ps_float_hex", [f"double {values[0]}"])
        if receiver == "float" and name == "is_integer":
            self._abi_decl("ps_float_is_integer", "i64", ["double"])
            return self._flag(self._call_ret("i64", "ps_float_is_integer", [f"double {values[0]}"]), "i64")
        needed: set[str] = self.needed
        needed.add("str")
        parts6: tuple[str, str] = self._buf_parts(values[0])
        length: str = parts6[0]
        ptr: str = parts6[1]
        if name in {"upper", "lower"}:
            # The bytes kind maps ASCII letters only (#1424); str keeps the
            # Unicode case engine.
            symbol: str = f"ps_buf_{name}" if kind == "bytes" else f"ps_str_{name}"
            self._abi_decl(symbol, "void", ["i64", "ptr", "ptr"])
            return self._buf_out(symbol, [f"i64 {length}", f"ptr {ptr}"])
        if kind == "bytes" and name in {"strip", "lstrip", "rstrip"}:
            # The bytes strip family removes ASCII whitespace only (#1424);
            # a chars argument is a byte set.
            side: str = {"strip": "0", "lstrip": "1", "rstrip": "2"}[name]
            if len(values) > 1:
                cparts: tuple[str, str] = self._buf_parts(values[1])
                self._abi_decl("ps_buf_strip_chars", "void", ["i64", "ptr", "i64", "ptr", "i64", "ptr"])
                return self._buf_out(
                    "ps_buf_strip_chars",
                    [f"i64 {length}", f"ptr {ptr}", f"i64 {cparts[0]}", f"ptr {cparts[1]}", f"i64 {side}"],
                )
            self._abi_decl("ps_buf_strip", "void", ["i64", "ptr", "i64", "ptr"])
            return self._buf_out("ps_buf_strip", [f"i64 {length}", f"ptr {ptr}", f"i64 {side}"])
        if name == "hex":
            if len(values) > 1:
                sep_parts: tuple[str, str] = self._buf_parts(values[1])
                step: str = values[2] if len(values) > 2 else "1"
                sep_is_str = (
                    values[3]
                    if len(values) > 3
                    else ("1" if self._t_kind(_arg_type(_node_args(expr)[1])) == "str" else "0")
                )
                self._abi_decl("ps_buf_hex_sep", "void", ["i64", "ptr", "i64", "ptr", "i64", "i64", "ptr"])
                return self._buf_out(
                    "ps_buf_hex_sep",
                    [
                        f"i64 {length}",
                        f"ptr {ptr}",
                        f"i64 {sep_parts[0]}",
                        f"ptr {sep_parts[1]}",
                        f"i64 {step}",
                        f"i64 {sep_is_str}",
                    ],
                )
            self._abi_decl("ps_buf_hex", "void", ["i64", "ptr", "ptr"])
            return self._buf_out("ps_buf_hex", [f"i64 {length}", f"ptr {ptr}"])
        if name in {"strip", "lstrip", "rstrip"} and len(values) > 1:
            side = {"strip": "0", "lstrip": "1", "rstrip": "2"}[name]
            cparts2: tuple[str, str] = self._buf_parts(values[1])
            self._abi_decl("ps_str_strip_chars", "void", ["i64", "ptr", "i64", "ptr", "i64", "ptr"])
            return self._buf_out(
                "ps_str_strip_chars",
                [f"i64 {length}", f"ptr {ptr}", f"i64 {cparts2[0]}", f"ptr {cparts2[1]}", f"i64 {side}"],
            )
        if name in {"strip", "lstrip", "rstrip", "title", "capitalize", "casefold", "swapcase"}:
            self._abi_decl(f"ps_str_{name}", "void", ["i64", "ptr", "ptr"])
            return self._buf_out(f"ps_str_{name}", [f"i64 {length}", f"ptr {ptr}"])
        if name in {
            "isdigit",
            "isalpha",
            "isalnum",
            "isspace",
            "isupper",
            "islower",
            "isdecimal",
            "isnumeric",
            "isprintable",
            "istitle",
        }:
            # The bytes predicates are ASCII-only (#1424), and bytes.isdigit
            # keeps the ASCII answer now that the str tables answer the
            # Unicode one (issue #1591); isnumeric and isdecimal are str-only
            # in CPython, so the kinds gate in builtins.py fences them on
            # bytes before this dispatch sees them.
            psym: str = f"ps_buf_{name}" if kind == "bytes" else f"ps_str_{name}"
            self._abi_decl(psym, "i64", ["i64", "ptr"])
            return self._flag(self._call_ret("i64", psym, [f"i64 {length}", f"ptr {ptr}"]), "i64")
        if name == "isidentifier":
            self._abi_decl("ps_str_isidentifier", "i64", ["i64", "ptr"])
            return self._flag(self._call_ret("i64", "ps_str_isidentifier", [f"i64 {length}", f"ptr {ptr}"]), "i64")
        if name == "isascii":
            self._abi_decl("ps_str_isascii", "i64", ["i64", "ptr"])
            return self._flag(self._call_ret("i64", "ps_str_isascii", [f"i64 {length}", f"ptr {ptr}"]), "i64")
        if name in {"encode", "encode_latin1", "encode_ascii"}:
            enc_sym: str = "ps_utf8_encode"
            if name == "encode_latin1":
                enc_sym = "ps_latin1_encode"
            elif name == "encode_ascii":
                enc_sym = "ps_ascii_encode"
            self._abi_decl(enc_sym, "void", ["i64", "ptr", "ptr"])
            return self._buf_out(enc_sym, [f"i64 {length}", f"ptr {ptr}"])
        if name in {"decode", "decode_latin1", "decode_ascii"}:
            dec_sym: str = "ps_utf8_decode"
            if name == "decode_latin1":
                dec_sym = "ps_latin1_decode"
            elif name == "decode_ascii":
                dec_sym = "ps_ascii_decode"
            self._abi_decl(dec_sym, "void", ["i64", "ptr", "ptr"])
            return self._buf_out(dec_sym, [f"i64 {length}", f"ptr {ptr}"])
        if name == "splitlines":
            # The keepends flag rides the call: the 0-arg form is False.
            # The compiler's bool is an i1, the runtime takes an i64.
            keepends: str = "i64 0"
            if len(values) > 1:
                wide = self.tmp()
                self.line(f"{wide} = zext i1 {values[1]} to i64")
                keepends = f"i64 {wide}"
            sl_sym: str = "ps_buf_splitlines" if kind == "bytes" else "ps_str_splitlines"
            self._abi_decl(sl_sym, "ptr", ["i64", "ptr", "i64"])
            return self._call_ret("ptr", sl_sym, [f"i64 {length}", f"ptr {ptr}", keepends])
        if name == "expandtabs":
            tabsize: str = "8"
            if len(values) > 1:
                tabsize = values[1]
            self._abi_decl("ps_str_expandtabs", "void", ["i64", "ptr", "i64", "ptr"])
            return self._buf_out("ps_str_expandtabs", [f"i64 {length}", f"ptr {ptr}", f"i64 {tabsize}"])
        if name == "zfill":
            zf_sym: str = "ps_buf_zfill" if kind == "bytes" else "ps_str_zfill"
            self._abi_decl(zf_sym, "void", ["i64", "ptr", "i64", "ptr"])
            return self._buf_out(zf_sym, [f"i64 {length}", f"ptr {ptr}", f"i64 {values[1]}"])
        if name in {"ljust", "rjust", "center"}:
            side: str = {"ljust": "0", "rjust": "1", "center": "2"}[name]
            fill_len: str = "1"
            fill_ptr: str = self.format_global("fill", b" ")
            if len(values) > 2:
                parts7: tuple[str, str] = self._buf_parts(values[2])
                fill_len: str = parts7[0]
                fill_ptr: str = parts7[1]
            jsym: str = "ps_buf_justify" if kind == "bytes" else "ps_str_justify"
            self._abi_decl(jsym, "void", ["i64", "ptr", "i64", "i64", "ptr", "i64", "ptr"])
            return self._buf_out(
                jsym,
                [
                    f"i64 {length}",
                    f"ptr {ptr}",
                    f"i64 {values[1]}",
                    f"i64 {fill_len}",
                    f"ptr {fill_ptr}",
                    f"i64 {side}",
                ],
            )
        if name in {"partition", "rpartition"}:
            parts8: tuple[str, str] = self._buf_parts(values[1])
            sep_len: str = parts8[0]
            sep_ptr: str = parts8[1]
            tname: str = tuple_name
            mem = self._alloc_class(tname)
            right: str = "0"
            if name == "rpartition":
                right = "1"
            # The bytes parts are byte slices (#1424); str keeps its form.
            psplit: str = "ps_buf_partition" if kind == "bytes" else "ps_str_partition"
            self._abi_decl(psplit, "void", ["i64", "ptr", "i64", "ptr", "i64", "ptr"])
            self._call_void(
                psplit,
                [
                    f"i64 {length}",
                    f"ptr {ptr}",
                    f"i64 {sep_len}",
                    f"ptr {sep_ptr}",
                    f"i64 {right}",
                    f"ptr {mem}",
                ],
            )
            return mem
        if name in {"split", "rsplit"}:
            sep_len: str
            sep_ptr: str
            mode: str
            maxsplit: str
            if len(values) == 1:
                sep_len, sep_ptr = "0", "null"
                mode = "1"
                if kind == "bytes":
                    mode = "2"
                maxsplit = "-1"
            else:
                parts9: tuple[str, str] = self._buf_parts(values[1])
                sep_len: str = parts9[0]
                sep_ptr: str = parts9[1]
                mode = "0"
                maxsplit = "-1"
                if len(values) > 2:
                    maxsplit = values[2]
            right = "0"
            if name == "rsplit":
                right = "1"
            self._abi_decl("ps_str_split_m", "ptr", ["i64", "ptr", "i64", "ptr", "i64", "i64", "i64"])
            return self._call_ret(
                "ptr",
                "ps_str_split_m",
                [
                    f"i64 {length}",
                    f"ptr {ptr}",
                    f"i64 {sep_len}",
                    f"ptr {sep_ptr}",
                    f"i64 {mode}",
                    f"i64 {maxsplit}",
                    f"i64 {right}",
                ],
            )
        if name == "join":
            self._abi_decl("ps_str_join", "void", ["i64", "ptr", "ptr", "ptr"])
            return self._buf_out("ps_str_join", [f"i64 {length}", f"ptr {ptr}", f"ptr {values[1]}"])
        parts10: tuple[str, str] = self._buf_parts(values[1])
        arg_len: str = parts10[0]
        arg_ptr: str = parts10[1]
        if name in {"removeprefix", "removesuffix"}:
            self._abi_decl(f"ps_str_{name}", "void", ["i64", "ptr", "i64", "ptr", "ptr"])
            return self._buf_out(f"ps_str_{name}", [f"i64 {length}", f"ptr {ptr}", f"i64 {arg_len}", f"ptr {arg_ptr}"])
        if name == "replace":
            parts11: tuple[str, str] = self._buf_parts(values[2])
            new_len: str = parts11[0]
            new_ptr: str = parts11[1]
            if len(values) > 3:
                self._abi_decl("ps_str_replace_count", "void", ["i64", "ptr", "i64", "ptr", "i64", "ptr", "i64", "ptr"])
                return self._buf_out(
                    "ps_str_replace_count",
                    [
                        f"i64 {length}",
                        f"ptr {ptr}",
                        f"i64 {arg_len}",
                        f"ptr {arg_ptr}",
                        f"i64 {new_len}",
                        f"ptr {new_ptr}",
                        f"i64 {values[3]}",
                    ],
                )
            self._abi_decl("ps_str_replace", "void", ["i64", "ptr", "i64", "ptr", "i64", "ptr", "ptr"])
            return self._buf_out(
                "ps_str_replace",
                [f"i64 {length}", f"ptr {ptr}", f"i64 {arg_len}", f"ptr {arg_ptr}", f"i64 {new_len}", f"ptr {new_ptr}"],
            )
        if name in {"find", "count", "index", "rfind", "rindex"}:
            # The bytes search counts bytes and answers byte offsets (#1424);
            # str counts code points.
            search: list[str] = [f"i64 {length}", f"ptr {ptr}", f"i64 {arg_len}", f"ptr {arg_ptr}"]
            if kind == "bytes":
                # The "str" runtime block declares every ps_buf_* search form.
                # `find` reads from offset 0; `index` is its raising sibling.
                bsym: str = {
                    "find": "ps_buf_find_from",
                    "count": "ps_buf_count",
                    "index": "ps_buf_index",
                    "rfind": "ps_buf_rfind",
                    "rindex": "ps_buf_rindex",
                }[name]
                if name == "find":
                    search.append("i64 0")
                return self._call_ret("i64", bsym, search)
            symbol: str = f"ps_str_{name}"
            # ps_str_find is already declared by the "str" runtime block.
            if name != "find":
                self._abi_decl(symbol, "i64", ["i64", "ptr", "i64", "ptr"])
            return self._call_ret("i64", symbol, search)
        if name in {"startswith", "endswith"}:
            if len(values) > 2:
                prefix = "str" if kind == "str" else "buf"
                symbol_range = f"ps_{prefix}_{name}_range"
                self._abi_decl(symbol_range, "i32", ["i64", "ptr", "i64", "ptr", "i64", "i64"])
                end = values[3] if len(values) > 3 else "9223372036854775807"
                flag = self._call_ret(
                    "i32",
                    symbol_range,
                    [
                        f"i64 {length}",
                        f"ptr {ptr}",
                        f"i64 {arg_len}",
                        f"ptr {arg_ptr}",
                        f"i64 {values[2]}",
                        f"i64 {end}",
                    ],
                )
            else:
                flag = self._call_ret(
                    "i32", f"ps_str_{name}", [f"i64 {length}", f"ptr {ptr}", f"i64 {arg_len}", f"ptr {arg_ptr}"]
                )
            reg = self.tmp()
            self.line(f"{reg} = icmp ne i32 {flag}, 0")
            return reg
        raise IRError(f"no LLVM lowering for method {name}")

    def emit_constructor(self, name: str, values: list[str]) -> str:
        needed: set[str] = self.needed
        needed.add("alloc")
        size_ptr = self.tmp()
        size = self.tmp()
        self.line(f"{size_ptr} = getelementptr %cls.{name}, ptr null, i64 1")
        self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
        mem = self._call_ret("ptr", "ps_alloc", [f"i64 {size}"])
        self.line(f"store i64 {self._class_rc_word(name)}, ptr {mem}")
        init = f"cls.{name}.__init__"
        if init in self.functions:
            fn = self.functions[init]
            call_args: list[str] = [mem]
            for value in values:
                call_args.append(value)
            self.call_function(fn, call_args)
        if name.startswith("opt_"):
            self.fresh_optional_values.add(mem)
        return mem
