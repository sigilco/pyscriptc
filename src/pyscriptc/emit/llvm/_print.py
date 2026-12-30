"""Printing: the value formatting and the `print` calls."""

from __future__ import annotations

from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.emit._ir import (
    _field_name,
    _field_type,
    _items,
    _llvm_bytes,
    _llvm_double,
    _llvm_type,
    _opt_node_end,
    _opt_node_sep,
    _opt_record,
    _opt_str_or_none,
    _record,
)
from pyscriptc.emit.llvm._base import EmitterBase
from pyscriptc.errors import FitError, IRError
from pyscriptc.tacc import tget
from pyscriptc.tirserde import dict_to_type


class PrintMixin(EmitterBase):
    def helper_call(self, name: str, ret: str, args: list[str], arg_type: str = "i64") -> str:
        self.needed.add(name)
        rendered = ", ".join(f"{arg_type} {arg}" for arg in args)
        reg = self.tmp()
        self.line(f"{reg} = call {ret} @ps.{name}({rendered})")
        return reg

    def string_value(self, text: str, binary: bool = False) -> str:
        # str constants encode UTF-8; bytes constants ride as Latin-1 (the
        # IR decodes bytes Latin-1 so every byte round-trips one-to-one).
        data = text.encode("latin1" if binary else "utf-8")
        idx = len(self.string_data)
        self.string_data.append(data)
        symbol = f"@ps.str.{idx}"
        # Compile-time constants are immortal heap objects (arc-port-design
        # section 1): the backing array carries the refcount word first —
        # count all-ones, the program-lifetime bit, the layout id — then the
        # bytes, so the word sits at data - 8 exactly like runtime backing.
        # The retain/release pair stage 2 emits on a constant is a no-op on
        # the immortal count, which is what makes constants free to share.
        layout = 8 if binary else 1
        word = (1 << 63) | 0xFFFFFFFF | (layout << 32)
        prefix = bytes(word.to_bytes(8, "little"))
        n = len(data)
        payload = _llvm_bytes(prefix + data)
        self.globals.append(
            f'{symbol} = private unnamed_addr constant [{n + 9} x i8] c"{payload}", align 8'
        )
        # The compiler knows the code-point count and the ASCII flag from
        # the source text, so the constant path fills all four fields.
        count = len(text)
        ascii_flag = 1 if count == len(data) else 0
        parts = self.tmp()
        first = self.tmp()
        second = self.tmp()
        third = self.tmp()
        self.line(f"{parts} = insertvalue %ps.str poison, i64 {len(data)}, 0")
        self.line(
            f"{first} = insertvalue %ps.str {parts}, "
            f"ptr getelementptr inbounds ([{n + 9} x i8], ptr {symbol}, i64 0, i64 8), 1"
        )
        self.line(f"{second} = insertvalue %ps.str {first}, i64 {count}, 2")
        self.line(f"{third} = insertvalue %ps.str {second}, i32 {ascii_flag}, 3")
        self.immortal_str_values.add(third)
        return third

    def materialize_arg(self, typ: dict[str, Any], value: Any) -> str:
        kind = dict_to_type(typ).kind
        if kind == "int":
            return str(value)
        if kind == "float":
            return _llvm_double(value)
        if kind == "bool":
            return "true" if value else "false"
        if kind == "str":
            return self.string_value(value)
        raise FitError(f"cannot pass a {kind} argument into main")

    def print_value(self, typ: dict[str, Any], value: str) -> None:
        kind = dict_to_type(typ).kind
        self.needed.add("printf")
        if kind == "int":
            fmt = self.format_global("int", b"%lld\n")
            self.line(f"call i32 (ptr, ...) @printf(ptr {fmt}, i64 {value})")
            return
        if kind == "float":
            fmt = self.format_global("float", b"%.17g\n")
            self.line(f"call i32 (ptr, ...) @printf(ptr {fmt}, double {value})")
            return
        if kind == "bool":
            picked = self.tmp()
            self.line(
                f"{picked} = select i1 {value}, ptr {self.format_global('boolT', b'True')}, "
                f"ptr {self.format_global('boolF', b'False')}"
            )
            fmt = self.format_global("bool", b"%s\n")
            self.line(f"call i32 (ptr, ...) @printf(ptr {fmt}, ptr {picked})")
            return
        if kind == "str":
            fmt = self.format_global("str", b"%.*s\n")
            length = self.tmp()
            ptr = self.tmp()
            self.line(f"{length} = extractvalue %ps.str {value}, 0")
            self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
            self.line(f"call i32 (ptr, ...) @printf(ptr {fmt}, i64 {length}, ptr {ptr})")
            return
        raise IRError(f"cannot print {kind}")

    def _emit_print(self, values: list[str], arg_types: list[dict[str, Any]], expr: dict[str, Any]) -> None:
        """`print` with CPython defaults: space separator, newline terminator.

        `sep=`/`end=` str arguments ride on the call dict; when absent the
        constants hold. Each value writes through `printf`, mirroring
        `print_value`'s int and str pieces. Floats go through `ps_f64_str` so
        the text is the CPython `str(float)` spelling (shortest round-trip,
        `.0`, `1e+16`), which a raw `%g` conversion cannot reproduce. Bools
        select between the `True` and `False` constants, not the runtime's
        lowercase literals. Bytes print as their `b'...'` repr.
        """
        self.needed.add("printf")
        err = _opt_str_or_none(expr, "file") == "stderr"
        sep_expr: dict[str, Any] | None = _opt_node_sep(expr)
        end_expr: dict[str, Any] | None = _opt_node_end(expr)
        sep = self.emit_expr(sep_expr) if sep_expr is not None else None
        end = self.emit_expr(end_expr) if end_expr is not None else None
        arg_ts: list[_ir.T] = [dict_to_type(typ) for typ in arg_types]
        for index, (value, typ) in enumerate(zip(values, arg_ts, strict=True)):
            if index:
                if sep is None:
                    self._print_fmt("space", b" ", err=err)
                else:
                    slen, sptr = self._buf_parts(sep)
                    self._print_fmt("sep", b"%.*s", [f"i64 {slen}", f"ptr {sptr}"], err=err)
            self._print_one(typ, value, err)
        if end is None:
            self._print_fmt("nl", b"\n", err=err)
        else:
            elen, eptr = self._buf_parts(end)
            self._print_fmt("end", b"%.*s", [f"i64 {elen}", f"ptr {eptr}"], err=err)
        if tget(expr, "flush"):
            helper = "ps_flush_stderr" if err else "ps_flush_stdout"
            self._abi_decl(helper, "void", [])
            self.line(f"call void @{helper}()")
        # `print` borrows its arguments. Each argument evaluation owned one
        # reference, so the print callsite ends those lifetimes once the
        # text is written; sep/end follow the same rule.
        for value, typ in zip(values, arg_ts, strict=True):
            if typ.kind in {"str", "bytes"}:
                self._release_str_value(value)
        if sep is not None:
            self._release_str_value(sep)
        if end is not None:
            self._release_str_value(end)

    def _print_fmt(self, name: str, data: bytes, args: list[str] | None = None, err: bool = False) -> None:
        fmt = self.format_global(name, data)
        call_args = list(args or [])
        if err and self.entry_symbol == "__main_argc_argv":
            # wasm32 varargs are 32-bit: wasi-libc's printf reads a `%.*s`
            # precision through an i32, and an i64 there prints `(null)`.
            # `%lld` with i64 is fine. The fwrite path below skips this: its
            # size_t is i64 everywhere, so its lengths stay raw.
            call_args = [
                self._trunc_i32(arg) if arg.startswith("i64 ") and data.startswith(b"%.*s") else arg
                for arg in call_args
            ]
        if err:
            self.needed.add("fprintf")
            fd = self.tmp()
            # A helper, not `@stderr`: on Darwin `stderr` is a macro for
            # `__stderrp`, so the raw symbol never resolves at link time.
            self.line(f"{fd} = call ptr @ps_stderr_stream()")
            rendered = ", ".join([f"ptr {fd}", f"ptr {fmt}", *call_args])
            self.line(f"call i32 (ptr, ptr, ...) @fprintf({rendered})")
            return
        # A `%.*s` argument can carry an embedded NUL (a str value holds its
        # own length), which printf would truncate at the first NUL byte.
        # The write becomes one `fwrite` per `%.*s` plus a literal write for
        # the rest of the format, so the recorded length is what goes out.
        if data.startswith(b"%.*s"):
            self._abi_decl("ps_stream_write", "void", ["ptr", "ptr", "i64"])
            self._abi_decl("ps_stdout_stream" if not err else "ps_stderr_stream", "ptr", [])
            stream = self.tmp()
            self.line(f"{stream} = call ptr @ps_{'stdout' if not err else 'stderr'}_stream()")
            tail = data[4:]
            for index, arg in enumerate(call_args):
                if index % 2 == 0:
                    alen = arg[4:]
                else:
                    self.line(f"call void @ps_stream_write(ptr {stream}, ptr {arg[4:]}, i64 {alen})")
            if tail:
                self._print_fmt("plain", tail, err=err)
            return
        rendered = ", ".join([f"ptr {fmt}", *call_args])
        self.line(f"call i32 (ptr, ...) @printf({rendered})")

    def _trunc_i32(self, arg: str) -> str:
        reg = self.tmp()
        self.line(f"{reg} = trunc i64 {arg[4:]} to i32")
        return f"i32 {reg}"

    def _print_one(self, typ: _ir.T, value: str, err: bool) -> None:
        """One print argument: scalars spell directly, a tuple class recurses.

        Each branch here is a field of `_emit_print`'s loop; the tuple case
        writes CPython's `(a, b)` shape field by field.
        """

        kind = typ.kind
        if kind == "int":
            self._print_fmt("int", b"%lld", [f"i64 {value}"], err=err)
        elif kind == "float":
            out = self._buf_out("ps_f64_str", [f"double {value}"])
            length, ptr = self._buf_parts(out)
            self._abi_decl("ps_f64_str", "void", ["double", "ptr"])
            self._print_fmt("str", b"%.*s", [f"i64 {length}", f"ptr {ptr}"], err=err)
            self._release_str_value(out)
        elif kind == "bool":
            picked = self.tmp()
            self.line(
                f"{picked} = select i1 {value}, ptr {self.format_global('boolT', b'True')}, "
                f"ptr {self.format_global('boolF', b'False')}"
            )
            self._print_fmt("s", b"%s", [f"ptr {picked}"], err=err)
        elif kind == "bytes":
            self._abi_decl("ps_repr_bytes", "void", ["i64", "ptr", "ptr"])
            rlen, rptr = self._buf_parts(value)
            out = self._buf_out("ps_repr_bytes", [f"i64 {rlen}", f"ptr {rptr}"])
            length, ptr = self._buf_parts(out)
            self._print_fmt("str", b"%.*s", [f"i64 {length}", f"ptr {ptr}"], err=err)
            self._release_str_value(out)
        elif kind == "exc":
            self._abi_decl("ps_exc_str", "void", ["ptr", "ptr"])
            out = self._buf_out("ps_exc_str", [f"ptr {value}"])
            length, ptr = self._buf_parts(out)
            self._print_fmt("str", b"%.*s", [f"i64 {length}", f"ptr {ptr}"], err=err)
            self._release_str_value(out)
        elif kind == "class" and self._is_tuple(typ.name):
            self._print_tuple(typ.name, value, err)
        else:
            length, ptr = self._buf_parts(value)
            self._print_fmt("str", b"%.*s", [f"i64 {length}", f"ptr {ptr}"], err=err)

    def _is_tuple(self, name: str) -> bool:
        """Tuple classes the lowerer synthesizes: `tuple_N_*` over fields _0.._n."""

        info = _opt_record(self.class_index, name)
        if info is None or not name.startswith("tuple_"):
            return False
        return all(_field_name(field) == f"_{index}" for index, field in enumerate(_items(info, "fields")))

    def _print_tuple(self, name: str, value: str, err: bool) -> None:
        """A synthetic tuple prints `(a, b)`; a lone field keeps the `,` tail.

        CPython's `tuple.__str__` is its `__repr__`: every element renders
        with `repr`, so a `str` field is quoted (through the runtime's
        escape helper, which is also the exception-message and `repr`
        spelling). Scalars keep their direct shapes.
        """

        fields = _items(_record(self.class_index, name), "fields")
        self._print_fmt("lparen", b"(", err=err)
        for index, field in enumerate(fields):
            if index:
                self._print_fmt("tsep", b", ", err=err)
            slot = self._field_ptr(name, value, self._field(name, _field_name(field)))
            ftype_dict: dict[str, Any] = _field_type(field)
            ftype: _ir.T = dict_to_type(ftype_dict)
            if ftype.kind in {"str", "bytes"}:
                length = self.tmp()
                ptr = self.tmp()
                self.line(f"{length} = load i64, ptr {slot}")
                data_ptr = self.tmp()
                self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
                self.line(f"{ptr} = load ptr, ptr {data_ptr}")
                if ftype.kind == "str":
                    self._abi_decl("ps_repr_quoted", "void", ["i64", "ptr", "ptr"])
                    out = self._buf_out("ps_repr_quoted", [f"i64 {length}", f"ptr {ptr}"])
                    length, ptr = self._buf_parts(out)
                elif ftype.kind == "bytes":
                    # A bytes field reprs as b'...' (CPython's repr(bytes),
                    # issue #1424).
                    self._abi_decl("ps_repr_bytes", "void", ["i64", "ptr", "ptr"])
                    out = self._buf_out("ps_repr_bytes", [f"i64 {length}", f"ptr {ptr}"])
                    length, ptr = self._buf_parts(out)
                self._print_fmt("str", b"%.*s", [f"i64 {length}", f"ptr {ptr}"], err=err)
                if ftype.kind in {"str", "bytes"}:
                    self._release_str_value(out)
            else:
                loaded = self._load(_llvm_type(ftype_dict), slot)
                self._print_one(ftype, loaded, err)
        if len(fields) == 1:
            self._print_fmt("tsep", b",", err=err)
        self._print_fmt("rparen", b")", err=err)

    def format_global(self, name: str, data: bytes) -> str:
        base = f"@ps.fmt.{name}"
        body = f'private unnamed_addr constant [{len(data) + 1} x i8] c"{_llvm_bytes(data)}"'
        defined = {g.split(" = ", 1)[0] for g in self.globals}
        symbol = base
        suffix = 0
        while symbol in defined and f"{symbol} = {body}" not in self.globals:
            suffix += 1
            symbol = f"{base}.{suffix}"
        if symbol not in defined:
            self.globals.append(f"{symbol} = {body}")
        return symbol

    def immortal_global(self, name: str, data: bytes) -> str:
        """A format constant shaped as an immortal heap object: the refcount
        word leads the bytes so the array is a valid str value backing, for
        the emission paths that answer a compile-time constant as a runtime
        string (str(True) being the one in tree). Returns the data pointer
        past the word, ready for a %ps.str insertvalue."""
        base = f"@ps.fmti.{name}"
        word = (1 << 63) | 0xFFFFFFFF | (1 << 32)
        prefix = bytes(word.to_bytes(8, "little"))
        n = len(data)
        body = f'private unnamed_addr constant [{n + 9} x i8] c"{_llvm_bytes(prefix + data)}", align 8'
        defined = {g.split(" = ", 1)[0] for g in self.globals}
        symbol = base
        suffix = 0
        while symbol in defined and f"{symbol} = {body}" not in self.globals:
            suffix += 1
            symbol = f"{base}.{suffix}"
        if symbol not in defined:
            self.globals.append(f"{symbol} = {body}")
        return f"getelementptr inbounds ([{n + 9} x i8], ptr {symbol}, i64 0, i64 8)"
