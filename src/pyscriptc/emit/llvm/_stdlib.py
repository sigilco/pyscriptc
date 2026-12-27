"""Standard-library call emission: the queued modules (`math`, `re`, `base64`,
`hashlib`, `urllib.parse`, `struct`, `json`) and the deep-copy path.
"""

from __future__ import annotations

import struct
from typing import Any

from pyscriptc._irnode import F_TOPT
from pyscriptc._rows_math import ROW_SYMBOLS as MATH_ROW_SYMBOLS
from pyscriptc.builtins import EXCEPTIONS
from pyscriptc.emit._ir import (
    _field_type,
    _items,
    _llvm_bytes,
    _llvm_double,
    _llvm_type,
    _node_args,
    _type_of,
)
from pyscriptc.emit.llvm._base import EmitterBase
from pyscriptc.errors import IRError
from pyscriptc.sigrec import sig_for
from pyscriptc.stdlib_queue import MATH_FUNCTIONS
from pyscriptc.tacc import tacc, tget, thas, tset
from pyscriptc.tirserde import dict_to_type


class StdlibMixin(EmitterBase):
    def _t_elem_of(self, typ: Any) -> Any:
        """The element `T` record a list or optional type carries, or None.

        The kind tag read lives on `AbiMixin._t_kind` (the emitter is one
        class, so the mixins share the typed-record helpers); only the
        shape walks the JSON and copy tables need stay here.

        A dict with no kind tag is the kind-less wrapper (the FFI `T |
        None` type dict, which carries only `optional` and `elem`); its
        element is the dict's own `elem` key.
        """
        if isinstance(typ, dict) and not thas(typ, "kind"):
            return tget(typ, "elem", None)
        record: Any = dict_to_type(typ)
        return record.elem

    def _t_map_value(self, typ: Any) -> Any:
        """The value `T` record of a dict type, or None."""
        record: Any = dict_to_type(typ)
        return record.value

    def _t_is_optional(self, typ: Any) -> bool:
        """Whether a type record spells the `X | None` optional bit.

        The `T` record carries the bit as the `F_TOPT` flag word; the
        kind-less wrapper spells it as the `optional` key.
        """
        if isinstance(typ, dict) and not thas(typ, "kind"):
            return bool(tget(typ, "optional", False))
        record: Any = dict_to_type(typ)
        return bool(record.flags & F_TOPT)

    def _emit_math(self, name: str, values: list[str]) -> str:
        if name == "isnan":
            reg = self.tmp()
            self.line(f"{reg} = fcmp uno double {values[0]}, 0.0")
            return reg
        if name == "isinf":
            abs_reg = self.tmp()
            self.line(f"{abs_reg} = call double @llvm.fabs.f64(double {values[0]})")
            self.needed.add("fabs")
            reg = self.tmp()
            self.line(f"{reg} = fcmp oeq double {abs_reg}, 0x7FF0000000000000")
            return reg
        if name == "isfinite":
            # `x` is finite when it is neither NaN (fcmp ord) nor at the
            # infinity magnitude (ordered |x| != +inf).
            nn = self.tmp()
            self.line(f"{nn} = fcmp ord double {values[0]}, 0.0")
            abs_reg = self.tmp()
            self.line(f"{abs_reg} = call double @llvm.fabs.f64(double {values[0]})")
            self.needed.add("fabs")
            ni = self.tmp()
            self.line(f"{ni} = fcmp one double {abs_reg}, 0x7FF0000000000000")
            reg = self.tmp()
            self.line(f"{reg} = and i1 {nn}, {ni}")
            return reg
        self.needed.add("math")
        row = MATH_FUNCTIONS.get(name)
        llvm = tacc(sig_for(row), "llvm") if row is not None else "double"
        symbol = tacc(sig_for(row), "symbol") if row is not None else MATH_ROW_SYMBOLS[name]
        return self._call_ret(llvm, symbol, [f"double {value}" for value in values])

    def _emit_math_int(self, symbol: str, values: list[str]) -> str:
        """The `_abi_call` math symbols (`factorial`, `lcm`): i64 params in
        and out, declared from the call shape, not the `MATH_FUNCTIONS`
        float table."""
        self.needed.add("math")
        self._abi_decl(symbol, "i64", ["i64"] * len(values))
        return self._call_ret("i64", symbol, [f"i64 {value}" for value in values])

    def _emit_re(self, name: str, values: list[str]) -> str:
        if name == "compile":
            return self._emit_pattern(values)
        if name == "escape":
            parts: tuple[str, str] = self._buf_parts(values[0])
            length = parts[0]
            ptr = parts[1]
            return self._buf_out("ps_re_escape", [f"i64 {length}", f"ptr {ptr}"])
        if name == "findall":
            pattern_len, pattern_ptr = self._buf_parts(values[0])
            text_len, text_ptr = self._buf_parts(values[1])
            return self._call_ret(
                "ptr",
                "ps_re_findall",
                [
                    f"i64 {pattern_len}",
                    f"ptr {pattern_ptr}",
                    f"i64 {text_len}",
                    f"ptr {text_ptr}",
                    f"i64 {values[2]}",
                ],
            )
        if name == "split":
            pattern_len, pattern_ptr = self._buf_parts(values[0])
            text_len, text_ptr = self._buf_parts(values[1])
            return self._call_ret(
                "ptr",
                "ps_re_split",
                [
                    f"i64 {pattern_len}",
                    f"ptr {pattern_ptr}",
                    f"i64 {text_len}",
                    f"ptr {text_ptr}",
                    f"i64 {values[2]}",
                    f"i64 {values[3]}",
                ],
            )
        if name == "sub":
            pattern_len, pattern_ptr = self._buf_parts(values[0])
            repl_len, repl_ptr = self._buf_parts(values[1])
            text_len, text_ptr = self._buf_parts(values[2])
            return self._buf_out(
                "ps_re_sub",
                [
                    f"i64 {pattern_len}",
                    f"ptr {pattern_ptr}",
                    f"i64 {repl_len}",
                    f"ptr {repl_ptr}",
                    f"i64 {text_len}",
                    f"ptr {text_ptr}",
                    f"i64 {values[3]}",
                    f"i64 {values[4]}",
                ],
            )
        raise IRError(f"no LLVM lowering for re.{name}")

    def _emit_pattern(self, values: list[str]) -> str:
        self.needed.add("alloc")
        size_ptr = self.tmp()
        size = self.tmp()
        self.line(f"{size_ptr} = getelementptr %cls.Pattern, ptr null, i64 1")
        self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
        mem = self._call_ret("ptr", "ps_alloc", [f"i64 {size}"])
        self.line(f"store i64 {self._class_rc_word('Pattern')}, ptr {mem}")
        slot = self.tmp()
        self.line(f"{slot} = getelementptr %cls.Pattern, ptr {mem}, i32 0, i32 1")
        length = self.tmp()
        ptr = self.tmp()
        self.line(f"{length} = extractvalue %ps.str {values[0]}, 0")
        self.line(f"{ptr} = extractvalue %ps.str {values[0]}, 1")
        len_ptr = self.tmp()
        data_ptr = self.tmp()
        self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 0")
        self.line(f"store i64 {length}, ptr {len_ptr}")
        self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
        self.line(f"store ptr {ptr}, ptr {data_ptr}")
        flags = values[1] if len(values) > 1 else "0"
        fslot = self.tmp()
        self.line(f"{fslot} = getelementptr %cls.Pattern, ptr {mem}, i32 0, i32 2")
        self.line(f"store i64 {flags}, ptr {fslot}")
        return mem

    def _emit_b64(self, name: str, values: list[str]) -> str:
        symbols = {
            "b64encode": "ps_b64_std_encode",
            "standard_b64encode": "ps_b64_std_encode",
            "urlsafe_b64encode": "ps_b64_url_encode",
            "b64decode": "ps_b64_std_decode",
            "standard_b64decode": "ps_b64_std_decode",
            "urlsafe_b64decode": "ps_b64_url_decode",
        }
        parts: tuple[str, str] = self._buf_parts(values[0])
        length = parts[0]
        ptr = parts[1]
        return self._buf_out(symbols[name], [f"i64 {length}", f"ptr {ptr}"])

    def _emit_hash(self, name: str, values: list[str]) -> str:
        symbols = {
            "md5": "ps_hash_md5",
            "sha1": "ps_hash_sha1",
            "sha256": "ps_hash_sha256",
            "sha384": "ps_hash_sha384",
            "sha512": "ps_hash_sha512",
        }
        if name in symbols:
            length, ptr = self._buf_parts(values[0])
            return self._call_ret("ptr", symbols[name], [f"i64 {length}", f"ptr {ptr}"])
        if name == "hexdigest":
            return self._buf_out("ps_hash_hex", [f"ptr {values[0]}"])
        if name == "digest":
            return self._buf_out("ps_hash_digest", [f"ptr {values[0]}"])
        raise IRError(f"no LLVM lowering for hashlib.{name}")

    def _emit_url(self, name: str, values: list[str]) -> str:
        if name in {"quote", "quote_plus"}:
            text_len, text_ptr = self._buf_parts(values[0])
            safe_len, safe_ptr = self._buf_parts(values[1])
            symbol = "ps_url_quote" if name == "quote" else "ps_url_quote_plus"
            return self._buf_out(symbol, [f"i64 {text_len}", f"ptr {text_ptr}", f"i64 {safe_len}", f"ptr {safe_ptr}"])
        if name in {"unquote", "unquote_plus"}:
            length, ptr = self._buf_parts(values[0])
            symbol = "ps_url_unquote" if name == "unquote" else "ps_url_unquote_plus"
            return self._buf_out(symbol, [f"i64 {length}", f"ptr {ptr}"])
        if name == "urlencode":
            return self._buf_out("ps_url_encode", [f"ptr {values[0]}"])
        if name == "parse_qs":
            length, ptr = self._buf_parts(values[0])
            return self._call_ret("ptr", "ps_url_parse_qs", [f"i64 {length}", f"ptr {ptr}"])
        if name == "urlsplit":
            return self._emit_urlsplit(values[0])
        if name == "urlparse":
            return self._emit_urlparse(values[0])
        raise IRError(f"no LLVM lowering for urllib.parse.{name}")

    def _emit_urlsplit(self, value: str) -> str:
        return self._emit_url_result(value, "SplitResult", "ps_url_split")

    def _emit_urlparse(self, value: str) -> str:
        return self._emit_url_result(value, "ParseResult", "ps_url_parse")

    def _emit_url_result(self, value: str, cls: str, symbol: str) -> str:
        self.needed.add("alloc")
        size_ptr = self.tmp()
        size = self.tmp()
        self.line(f"{size_ptr} = getelementptr %cls.{cls}, ptr null, i64 1")
        self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
        mem = self._call_ret("ptr", "ps_alloc", [f"i64 {size}"])
        self.line(f"store i64 {self._class_rc_word(cls)}, ptr {mem}")
        parts: tuple[str, str] = self._buf_parts(value)
        length = parts[0]
        ptr = parts[1]
        self.line(f"call void @{symbol}(i64 {length}, ptr {ptr}, ptr {mem})")
        return mem

    def _emit_struct(self, name: str, values: list[str], args: list[dict[str, Any]], typ: dict[str, Any]) -> str:
        if name == "pack":
            return self._emit_struct_pack(values, args)
        elem = self._t_kind(self._t_elem_of(typ))
        want = {"int": 1, "float": 2, "bytes": 3}[elem]
        fmt_len, fmt_ptr = self._buf_parts(values[0])
        data_len, data_ptr = self._buf_parts(values[1])
        if name == "unpack_from":
            return self._call_ret(
                "ptr",
                "ps_struct_unpack_from",
                [
                    f"i64 {fmt_len}",
                    f"ptr {fmt_ptr}",
                    f"i64 {data_len}",
                    f"ptr {data_ptr}",
                    f"i64 {values[2]}",
                    f"i64 {values[3]}",
                    f"i32 {want}",
                ],
            )
        return self._call_ret(
            "ptr",
            "ps_struct_unpack",
            [f"i64 {fmt_len}", f"ptr {fmt_ptr}", f"i64 {data_len}", f"ptr {data_ptr}", f"i32 {want}"],
        )

    def _emit_struct_pack(self, values: list[str], args: list[dict[str, Any]]) -> str:
        fmt_len, fmt_ptr = self._buf_parts(values[0])
        count = len(args) - 1
        if count < 1:
            arg_ptr = "null"
            packed = 0
        else:
            self._ensure_arg_type()
            slot = self.tmp()
            self.line(f"{slot} = alloca [{count} x %ps.arg]")
            for index in range(count):
                value = values[index + 1]
                arg = args[index + 1]
                base = self.tmp()
                self.line(f"{base} = getelementptr [{count} x %ps.arg], ptr {slot}, i64 0, i64 {index}")
                self._store_ps_arg(base, value, _type_of(arg))
            arg_ptr = self.tmp()
            self.line(f"{arg_ptr} = getelementptr [{count} x %ps.arg], ptr {slot}, i64 0, i64 0")
            packed = count
        return self._buf_out("ps_struct_pack", [f"i64 {fmt_len}", f"ptr {fmt_ptr}", f"ptr {arg_ptr}", f"i64 {packed}"])

    def _emit_json_loads(self, text: str, typ: dict[str, Any], symbol_name: str = "ps_json_loads") -> str:
        if self._t_kind(typ) == "dynval":
            # The dynamic annotation (issue #1267): no shape table, the
            # parser assigns the arm as it reads. The result is the cell
            # pointer the type already carries.
            self._abi_decl("ps_json_loads_dyn", "void", ["i64", "ptr", "ptr"])
            length, ptr = self._buf_parts(text)
            slot = self._alloca("ptr")
            self.line(f"call void @ps_json_loads_dyn(i64 {length}, ptr {ptr}, ptr {slot})")
            return self._load("ptr", slot)
        # Optional scalars (`int | None` and kin) are classes in the type
        # table - the opt record - but never models: they keep the dynamic
        # parse. The lower reaches the same answer through the optional
        # unwrap before the class branch.
        if self._t_kind(typ) == "class" and not tget(typ, "optional") and self._json_model_fields(typ) is not None:
            return self._emit_json_loads_model(text, typ, symbol_name)
        elemtyp = tget(typ, "elem") if isinstance(typ, dict) else None
        if (
            self._t_kind(typ) == "list"
            and isinstance(elemtyp, dict)
            and self._t_kind(elemtyp) == "class"
            and not tget(elemtyp, "optional")
            and self._json_model_fields(elemtyp) is not None
        ):
            return self._emit_json_loads_model_list(text, elemtyp, symbol_name)
        symbol, root = self._json_global(typ)
        length, ptr = self._buf_parts(text)
        slot = self._json_alloca(typ)
        self.line(f"call void @{symbol_name}(i64 {length}, ptr {ptr}, ptr {symbol}, i32 {root}, ptr {slot})")
        return self._json_read(typ, slot)

    def _emit_json_dumps(
        self,
        value: str,
        typ: dict[str, Any],
        flags: int = 0,
        exclude: frozenset[str] = frozenset(),
        include: frozenset[str] = frozenset(),
    ) -> str:
        if self._t_kind(typ) == "dynval":
            # The dynamic value's dump walks the tagged tree (issue #1267);
            # the flag word is the typed writer's (sort keys, indent), so
            # the closed dumps subset rides the same way.
            if flags:
                self._abi_decl("ps_json_dumps_dyn_opts", "void", ["ptr", "i32", "ptr"])
                return self._buf_out("ps_json_dumps_dyn_opts", [f"ptr {value}", f"i32 {flags}"])
            self._abi_decl("ps_json_dumps_dyn", "void", ["ptr", "ptr"])
            return self._buf_out("ps_json_dumps_dyn", [f"ptr {value}"])
        if self._t_kind(typ) == "class" and not tget(typ, "optional") and self._json_model_fields(typ) is not None:
            # The dumps mirror of the typed parse (issue #1666): the struct
            # serializes straight off the same field table the parse walks,
            # no dynval tree and no intermediate dict. The instance value is
            # already the struct pointer.
            n = self._json_model_table(tacc(typ, "name"), exclude=exclude, include=include)
            self._abi_decl("ps_json_dumps_model", "void", ["ptr", "ptr", "i32", "ptr"])
            return self._buf_out("ps_json_dumps_model", [f"ptr @ps.json.model.{n}", f"ptr {value}", f"i32 {flags}"])
        elemtyp2 = tget(typ, "elem") if isinstance(typ, dict) else None
        if (
            self._t_kind(typ) == "list"
            and isinstance(elemtyp2, dict)
            and self._t_kind(elemtyp2) == "class"
            and not tget(elemtyp2, "optional")
            and self._json_model_fields(elemtyp2) is not None
        ):
            # The root list-of-models dump: the seq serializes straight off
            # the element model's table, one object writer per entry.
            elemtyp = elemtyp2
            n = self._json_model_table(tacc(elemtyp, "name"), exclude=exclude, include=include)
            self._abi_decl("ps_json_dumps_model_list", "void", ["ptr", "ptr", "i32", "ptr"])
            modelref = f"ptr @ps.json.model.{n}"
            return self._buf_out("ps_json_dumps_model_list", [modelref, f"ptr {value}", f"i32 {flags}"])
        symbol, root = self._json_global(typ)
        slot = self._json_write(typ, value)
        if flags:
            return self._buf_out("ps_json_dumps_opts", [f"ptr {symbol}", f"i32 {root}", f"ptr {slot}", f"i32 {flags}"])
        return self._buf_out("ps_json_dumps", [f"ptr {symbol}", f"i32 {root}", f"ptr {slot}"])

    def _json_model_fields(self, typ: dict[str, Any]) -> list[dict[str, Any]] | None:
        """The field list of a json-model class, or None when the class is
        not one (issue #1666).

        A model is a class whose fields are all scalars the table encodes
        (str, int, float, bool); the lower fences every other shape before
        it reaches the emitter, so a mismatch here is the plain record
        absence of a non-model class."""
        record = self.class_index.get(tget(typ, "name") or "")
        if record is None:
            return None
        if (
            tget(record, "synthetic")
            or tget(record, "union")
            or tget(record, "tuple")
            or tget(record, "iterator")
            or tget(record, "exception")
        ):
            return None
        fields = _items(record, "fields")
        if not fields:
            return None
        for field in fields:
            ftype = _field_type(field)
            fkind = self._t_kind(ftype)
            if fkind == "class" and tget(ftype, "optional"):
                elemkind = self._t_kind(tacc(ftype, "elem"))
                if elemkind == "class":
                    # The optional nested composition: the child is a model
                    # of its own, validated by the lower.
                    continue
                fkind = elemkind
            elif fkind == "list":
                if self._t_kind(tacc(ftype, "elem")) == "class":
                    # The list-of-model arm: the elements are models of
                    # their own, validated by the lower.
                    continue
                fkind = self._t_kind(tacc(ftype, "elem"))
            elif fkind == "class":
                # A nested model field (issue #1666 slice 4): the child is
                # a model of its own. The lower validates the whole graph;
                # the emitter trusts it.
                continue
            if fkind not in {"str", "int", "float", "bool"}:
                return None
        return fields

    def _json_constraints(self, field: dict[str, Any]) -> list[tuple[str, Any]]:
        """The validation constraints of one model field as (op, value) pairs
        (issue #1666, the constraint slice).

        Two spellings read: the pydantic `Field(ge=0, ...)` kwargs form and
        the bare constraint objects `Ge(0)`/`Gt`/`Le`/`Lt`. Every other
        annotated entry is the lower's fence - by the time a model reaches
        the emitter only these forms survive."""
        out: list[tuple[str, Any]] = []
        for entry in tget(field, "annotated") or []:
            if not isinstance(entry, dict) or tget(entry, "form") != "call":
                continue
            name = str(tget(entry, "name") or "")
            short = name.rsplit(".", 1)[-1]
            if short == "Field":
                for key in ("ge", "gt", "le", "lt", "min_length", "max_length", "pattern"):
                    value = tget(entry, "kwargs", {}).get(key)
                    if value is not None:
                        out.append((key, value))
            elif short in {"Ge", "Gt", "Le", "Lt"} and tget(entry, "args"):
                out.append((short.lower(), tacc(entry, "args")[0]))
        return out

    def _json_wire_name(self, field: dict[str, Any]) -> str:
        """The wire key of one model field (issue #1838): the `Field(alias=)`
        spelling renames the key both directions — the parse table matches
        the alias and the model writer writes it, since both walk the same
        table. The python-side attribute keeps the field name either way."""
        for entry in tget(field, "annotated") or []:
            if not isinstance(entry, dict) or tget(entry, "form") != "call":
                continue
            if str(tget(entry, "name") or "").rsplit(".", 1)[-1] != "Field":
                continue
            alias = tget(tget(entry, "kwargs", {}), "alias")
            if isinstance(alias, str) and alias:
                return alias
        return str(tget(field, "name") or "")

    def _json_constraint_value(self, ekind: str, slot: str) -> str:
        if ekind == "int":
            return self._load("i64", slot)
        if ekind == "float":
            return self._load("double", slot)
        if ekind == "str":
            # the buf length rides the first eight bytes of the str slot
            return self._load("i64", slot)
        return self._load("i8", slot)

    def _emit_json_compares(
        self,
        field: dict[str, Any],
        constraints: list[tuple[str, Any]],
        ekind: str,
        value: str,
        fails: list[tuple[str, str]],
        slot: str | None = None,
    ) -> None:
        numeric = ekind in {"int", "float"}
        for op, bound in constraints:
            if op == "pattern":
                # The str field probes the document value against the
                # compile-time pattern through the regex runtime, pydantic's
                # search semantics (issue #1666). The slot is the PsBuf: the
                # length rides `value`, the data pointer sits eight bytes in.
                if ekind != "str" or slot is None:
                    continue
                pdata = str(bound).encode("utf-8")
                psym = f"@ps.json.pat.{len(self.globals)}"
                # The pattern escapes into the regex compiled-program cache,
                # whose pointer keys must be refcounted backing memory: shape
                # the constant like every compile-time string, the immortal
                # rc word leading the bytes.
                word = (1 << 63) | 0xFFFFFFFF | (1 << 32)
                prefix = bytes(word.to_bytes(8, "little"))
                payload = _llvm_bytes(prefix + pdata)
                self.globals.append(
                    f'{psym} = private unnamed_addr constant [{len(pdata) + 9} x i8] c"{payload}", align 8'
                )
                pgep = self.tmp()
                self.line(f"{pgep} = getelementptr [{len(pdata) + 9} x i8], ptr {psym}, i64 0, i64 8")
                dslot = self.tmp()
                self.line(f"{dslot} = getelementptr i8, ptr {slot}, i64 8")
                dptr = self._load("ptr", dslot)
                self._abi_decl("ps_re_search_hit", "i32", ["i64", "ptr", "i64", "ptr", "i64"])
                hit = self.tmp()
                self.line(
                    f"{hit} = call i32 @ps_re_search_hit(i64 {len(pdata)}, ptr {pgep}, i64 {value}, ptr {dptr}, i64 0)"
                )
                reg = self.tmp()
                self.line(f"{reg} = icmp eq i32 {hit}, 0")
                bad = self.fresh("jc.fail")
                ok = self.fresh("jc.ok")
                self.line(f"br i1 {reg}, label %{bad}, label %{ok}")
                self.terminated = 1
                fname = tget(field, "name", "?")
                fails.append((bad, f"JSON field '{fname}' violates the pattern constraint"))
                self.block(ok)
                continue
            if op in {"min_length", "max_length"}:
                if ekind != "str":
                    continue
                pred = "slt" if op == "min_length" else "sgt"
                cmpop = "icmp"
                operand = str(int(bound))
                kind = "i64"
            elif numeric:
                pred = {"ge": "slt", "gt": "sle", "le": "sgt", "lt": "sge"}[op]
                cmpop = "icmp"
                operand = str(int(bound))
                kind = "i64"
                if ekind == "float":
                    pred = {"ge": "olt", "gt": "ole", "le": "ogt", "lt": "oge"}[op]
                    cmpop = "fcmp"
                    operand = _llvm_double(float(bound))
                    kind = "double"
            else:
                continue
            reg = self.tmp()
            self.line(f"{reg} = {cmpop} {pred} {kind} {value}, {operand}")
            bad = self.fresh("jc.fail")
            ok = self.fresh("jc.ok")
            self.line(f"br i1 {reg}, label %{bad}, label %{ok}")
            self.terminated = 1
            fname = tget(field, "name", "?")
            fails.append((bad, f"JSON field '{fname}' violates the {op} constraint"))
            self.block(ok)

    def _emit_json_literal_check(
        self,
        field: dict[str, Any],
        ekind: str,
        cell: str,
        fails: list[tuple[str, str]],
    ) -> None:
        """The Literal membership check of one field (issue #1666): the
        freshly parsed value compares against each constant arm, and no
        match raises the ValueError family. `cell` is the pointer the value
        sits behind - the str length and data pointer ride its memory."""
        values = tget(field, "literal") or []
        if not values:
            return
        matched = None
        for constant in values:
            if ekind == "str":
                data = str(constant).encode("utf-8")
                lsym = f"@ps.json.lit.{len(self.globals)}"
                self.globals.append(
                    f'{lsym} = private unnamed_addr constant [{len(data) + 1} x i8] c"{_llvm_bytes(data)}"'
                )
                vlen = self.tmp()
                self.line(f"{vlen} = load i64, ptr {cell}")
                vptr8 = self.tmp()
                self.line(f"{vptr8} = getelementptr i8, ptr {cell}, i64 8")
                vptr = self.tmp()
                self.line(f"{vptr} = load ptr, ptr {vptr8}")
                lptr = self.tmp()
                self.line(f"{lptr} = getelementptr [{len(data) + 1} x i8], ptr {lsym}, i64 0, i64 0")
                self.needed.add("str")
                self._abi_decl("ps_str_cmp", "i32", ["i64", "ptr", "i64", "ptr"])
                cmp = self._call_ret(
                    "i32", "ps_str_cmp", [f"i64 {vlen}", f"ptr {vptr}", f"i64 {len(data)}", f"ptr {lptr}"]
                )
                eq = self.tmp()
                self.line(f"{eq} = icmp eq i32 {cmp}, 0")
            elif ekind == "int":
                value = self._load("i64", cell)
                eq = self.tmp()
                self.line(f"{eq} = icmp eq i64 {value}, {int(constant)}")
            else:
                value = self._load("i8", cell)
                eq = self.tmp()
                self.line(f"{eq} = icmp eq i8 {value}, {1 if constant else 0}")
            if matched is None:
                matched = eq
            else:
                either = self.tmp()
                self.line(f"{either} = or i1 {matched}, {eq}")
                matched = either
        bad = self.fresh("jc.litfail")
        ok = self.fresh("jc.ok")
        self.line(f"br i1 {matched}, label %{ok}, label %{bad}")
        self.terminated = 1
        fname = tget(field, "name", "?")
        fails.append((bad, f"JSON field '{fname}' is not one of the literal values"))
        self.block(ok)

    def _emit_json_constraint_checks(self, name: str, fields: list[dict[str, Any]], objptr: str) -> None:
        """The fused constraint evaluation behind the typed parse (issue
        #1666): every constrained field compares its freshly parsed slot
        against the compile-time bounds right after the object walk, so a
        violating document raises the ValueError family before the model
        value ever reaches user code. Optional fields check only behind
        the tag - an absent value is the None the annotation allows."""
        fails: list[tuple[str, str]] = []
        any_check = False
        for index, field in enumerate(fields):
            ftype0 = _field_type(field)
            frecord0 = self.class_index.get(tget(ftype0, "name") or "") if self._t_kind(ftype0) == "class" else None
            if (
                self._t_kind(ftype0) == "class"
                and not tget(ftype0, "optional")
                and frecord0 is not None
                and tget(frecord0, "union")
            ):
                # A union field (issue #1677): the slot holds the box
                # (tag, payload), and the constraints of the arm behind the
                # tag are the ones that apply. The dispatch reads the tag
                # and walks the matching arm's struct - the other arms are
                # a different document's business.
                boxslot = self.tmp()
                self.line(f"{boxslot} = getelementptr %cls.{name}, ptr {objptr}, i32 0, i32 {index + 1}")
                boxptr = self._load("ptr", boxslot)
                utag = self.tmp()
                self.line(f"{utag} = getelementptr i8, ptr {boxptr}, i64 8")
                utagv = self._load("i64", utag)
                payslot = self.tmp()
                self.line(f"{payslot} = getelementptr i8, ptr {boxptr}, i64 16")
                payload = self._load("ptr", payslot)
                uend = self.fresh("jc.uend")
                for armindex, arm in enumerate(_items(frecord0, "arms")):
                    isarm = self.tmp()
                    self.line(f"{isarm} = icmp eq i64 {utagv}, {armindex}")
                    arml = self.fresh("jc.uarm")
                    nextl = self.fresh("jc.unext")
                    self.line(f"br i1 {isarm}, label %{arml}, label %{nextl}")
                    self.terminated = 1
                    self.block(arml)
                    armfields = self._json_model_fields(arm) or []
                    self._emit_json_constraint_checks(tacc(arm, "name"), armfields, payload)
                    self.line(f"br label %{uend}")
                    self.terminated = 1
                    self.block(nextl)
                self.line(f"br label %{uend}")
                self.terminated = 1
                self.block(uend)
                continue
            if self._t_kind(ftype0) == "class" and not tget(ftype0, "optional"):
                # A nested model's constraints ride its own struct: the
                # child parse happens inside the runtime recursion, so the
                # checks walk the child after the root object is back.
                childptrslot = self.tmp()
                self.line(f"{childptrslot} = getelementptr %cls.{name}, ptr {objptr}, i32 0, i32 {index + 1}")
                childptr = self._load("ptr", childptrslot)
                childfields = self._json_model_fields(ftype0) or []
                self._emit_json_constraint_checks(tacc(ftype0, "name"), childfields, childptr)
            elif (
                self._t_kind(ftype0) == "class"
                and tget(ftype0, "optional")
                and self._t_kind(tacc(ftype0, "elem")) == "class"
            ):
                # The optional nested composition: the child's constraints
                # check only behind the tag - an absent value is the None
                # the annotation allows. The payload is the child pointer.
                optslot = self.tmp()
                self.line(f"{optslot} = getelementptr %cls.{name}, ptr {objptr}, i32 0, i32 {index + 1}")
                cell = self._load("ptr", optslot)
                otag = self.tmp()
                otagp = self.tmp()
                self.line(f"{otagp} = getelementptr i8, ptr {cell}, i64 8")
                self.line(f"{otag} = load i8, ptr {otagp}")
                has = self.tmp()
                self.line(f"{has} = icmp ne i8 {otag}, 0")
                check_l = self.fresh("jc.optnest")
                skip_l = self.fresh("jc.nestskip")
                self.line(f"br i1 {has}, label %{check_l}, label %{skip_l}")
                self.terminated = 1
                self.block(check_l)
                payl = self.tmp()
                self.line(f"{payl} = getelementptr i8, ptr {cell}, i64 16")
                childptr = self._load("ptr", payl)
                childfields = self._json_model_fields(tacc(ftype0, "elem")) or []
                self._emit_json_constraint_checks(tacc(tacc(ftype0, "elem"), "name"), childfields, childptr)
                self.line(f"br label %{skip_l}")
                self.terminated = 1
                self.block(skip_l)
            constraints = self._json_constraints(field)
            if not constraints and not tget(field, "literal"):
                continue
            any_check = True
            ftype = _field_type(field)
            fkind = self._t_kind(ftype)
            isopt = fkind == "class" and tget(ftype, "optional")
            elemtyp = tacc(ftype, "elem") if isopt else ftype
            ekind = self._t_kind(elemtyp)
            slot = self.tmp()
            self.line(f"{slot} = getelementptr %cls.{name}, ptr {objptr}, i32 0, i32 {index + 1}")
            if isopt:
                cell = self._load("ptr", slot)
                tag = self.tmp()
                tagp = self.tmp()
                self.line(f"{tagp} = getelementptr i8, ptr {cell}, i64 8")
                self.line(f"{tag} = load i8, ptr {tagp}")
                has = self.tmp()
                self.line(f"{has} = icmp ne i8 {tag}, 0")
                check_l = self.fresh("jc.opt")
                skip_l = self.fresh("jc.skip")
                self.line(f"br i1 {has}, label %{check_l}, label %{skip_l}")
                self.terminated = 1
                self.block(check_l)
                payload = self.tmp()
                self.line(f"{payload} = getelementptr i8, ptr {cell}, i64 16")
                value = self._json_constraint_value(ekind, payload)
                self._emit_json_compares(field, constraints, ekind, value, fails, payload)
                self._emit_json_literal_check(field, ekind, payload, fails)
                self.line(f"br label %{skip_l}")
                self.terminated = 1
                self.block(skip_l)
            else:
                value = self._json_constraint_value(ekind, slot)
                self._emit_json_compares(field, constraints, ekind, value, fails, slot)
                self._emit_json_literal_check(field, ekind, slot, fails)
        if not any_check and not fails:
            return
        done = self.fresh("jc.done")
        self.line(f"br label %{done}")
        self.terminated = 1
        for label, msg in fails:
            self.block(label)
            data = msg.encode("utf-8")
            msym = f"@ps.json.cmsg.{len(self.globals)}"
            self.globals.append(f'{msym} = private unnamed_addr constant [{len(data) + 1} x i8] c"{_llvm_bytes(data)}"')
            gep = self.tmp()
            self.line(f"{gep} = getelementptr [{len(data) + 1} x i8], ptr {msym}, i64 0, i64 0")
            self._abi_decl("ps_raise_msg", "void", ["i32", "i64", "ptr"])
            self.line(
                f"call void @ps_raise_msg(i32 {tacc(EXCEPTIONS, 'ValueError')}, i64 {len(data)}, ptr {gep}) noreturn"
            )
            self.line("unreachable")
            self.terminated = 1
        self.block(done)

    def _json_union_table(self, name: str) -> str:
        """The discriminator descriptor of one union type, emitted once per
        module (issue #1677 slice 2).

        The record pairs the discriminator key with one entry per arm - the
        arm's literal tag text and its model table - so the runtime scan is
        a memcmp dispatch with no type names. The arm order is the sorted
        order the union type itself carries, so the table index matches the
        `_tag` values construction writes."""
        if not hasattr(self, "_json_union_tables"):
            self._json_union_tables = {}
        if name in self._json_union_tables:
            return self._json_union_tables[name]
        record = self.class_index[name]
        arms = _items(record, "arms")
        if not thas(self.globals, "%ps.json.unionarm = type { ptr, i64, ptr }"):
            self.globals.append("%ps.json.unionarm = type { ptr, i64, ptr }")
        if not thas(self.globals, "%ps.json.union = type { ptr, i64, i32, ptr }"):
            self.globals.append("%ps.json.union = type { ptr, i64, i32, ptr }")
        n = self.json_n
        self.json_n += 1
        discrim = ""
        entries = []
        for index, arm in enumerate(arms):
            aname = str(tget(arm, "name") or "")
            arecord = self.class_index[aname]
            lit = None
            for afield in _items(arecord, "fields"):
                values = tget(afield, "literal")
                if values and len(values) == 1 and isinstance(values[0], str):
                    lit = str(values[0])
                    if not discrim:
                        discrim = str(tget(afield, "name") or "")
                    break
            assert lit is not None, f"union arm {aname} lost its literal discriminator"
            data = lit.encode("utf-8")
            lsym = f"@ps.json.ulit.{n}.{index}"
            self.globals.append(f'{lsym} = private unnamed_addr constant [{len(data) + 1} x i8] c"{_llvm_bytes(data)}"')
            child = self._json_model_table(aname)
            entries.append(f"%ps.json.unionarm {{ ptr {lsym}, i64 {len(data)}, ptr @ps.json.model.{child} }}")
        atable = f"@ps.json.uarms.{n}"
        self.globals.append(f"{atable} = private constant [{len(entries)} x %ps.json.unionarm] [{', '.join(entries)}]")
        kdata = discrim.encode("utf-8")
        ksym = f"@ps.json.ukey.{n}"
        self.globals.append(f'{ksym} = private unnamed_addr constant [{len(kdata) + 1} x i8] c"{_llvm_bytes(kdata)}"')
        self.globals.append(
            f"@ps.json.union.{n} = private constant %ps.json.union "
            f"{{ ptr {ksym}, i64 {len(kdata)}, i32 {len(entries)}, ptr {atable} }}"
        )
        tset(self._json_union_tables, name, str(n))
        return str(n)

    def _json_model_table(
        self,
        name: str,
        seen: set[str] | None = None,
        exclude: frozenset[str] = frozenset(),
        include: frozenset[str] = frozenset(),
    ) -> str:
        """The field table and descriptor of one model class, emitted once
        per module (issue #1666).

        Nested models recurse: the child descriptor is a static record of
        the child table pointer, the field count and the child struct size
        as constant-folded GEP arithmetic, and the parent field's defbits
        is the descriptor pointer. The runtime never sees a type name —
        only tables, offsets and sizes."""
        if not hasattr(self, "_json_model_tables"):
            self._json_model_tables = {}
        # The filtered dump of dump (the model_dump keywords): the
        # table is the filter - excluded fields simply never enter it, so
        # the runtime writer needs no mask machinery at all. Nested models
        # recurse unfiltered: pydantic's flat exclude/include apply at the
        # root, and the nested-dict filter shapes are outside the slice.
        cache_key = (name, exclude, include)
        if cache_key in self._json_model_tables:
            return self._json_model_tables[cache_key]
        kinds = {"int": 1, "bool": 2, "str": 3, "float": 6}
        record = self.class_index[name]
        fields = _items(record, "fields")
        if not thas(self.globals, "%ps.json.field = type { ptr, i64, i32, i32, i64, i32, i32 }"):
            self.globals.append("%ps.json.field = type { ptr, i64, i32, i32, i64, i32, i32 }")
        if not thas(self.globals, "%ps.json.model = type { ptr, i32, i32, i64 }"):
            self.globals.append("%ps.json.model = type { ptr, i32, i32, i64 }")
        # The table number is allocated up front: a nested model recurses
        # inside the field loop, and the child's emission must not collide
        # with the parent's name constants.
        n = self.json_n
        self.json_n += 1
        entries: list[str] = []
        for index, field in enumerate(fields):
            pyname = str(tget(field, "name") or "")
            if exclude and pyname in exclude:
                continue
            if include and pyname not in include:
                continue
            ftype = _field_type(field)
            fkind = self._t_kind(ftype)
            isopt = 1 if fkind == "class" and tget(ftype, "optional") else 0
            islist = fkind == "list"
            elemtyp = tacc(ftype, "elem") if (isopt or islist) else ftype
            frecord = self.class_index.get(tget(ftype, "name") or "") if fkind == "class" else None
            isunion = bool(frecord and tget(frecord, "union")) and not isopt
            isnested = (fkind == "class" and not isopt and not isunion) or (
                isopt and self._t_kind(elemtyp) == "class" and not tget(elemtyp, "optional")
            )
            islistmodel = islist and self._t_kind(elemtyp) == "class" and not tget(elemtyp, "optional")
            kind = 0 if (isnested or islistmodel or isunion) else kinds[self._t_kind(elemtyp)]
            if islist:
                kind |= 0x10
            if isnested:
                kind |= 0x20
            if islistmodel:
                kind |= 0x40
            if isunion:
                kind |= 0x80
            data = self._json_wire_name(field).encode("utf-8")
            # The wire-name length is captured here: the str-default
            # branch below rebinds `data` to the default's bytes, and the
            # entry must keep the key's length — a wrong length means the
            # runtime's memcmp dispatch never matches the field, so a
            # defaulted str field silently never populated.
            wire_len = len(data)
            nsym = f"@ps.json.fname.{n}.{index}"
            self.globals.append(f'{nsym} = private unnamed_addr constant [{len(data) + 1} x i8] c"{_llvm_bytes(data)}"')
            off = f"ptrtoint (ptr getelementptr (%cls.{name}, ptr null, i32 0, i32 {index + 1}) to i32)"
            defbits = "0"
            hasdef = 0
            factory = tget(field, "factory")
            default = tget(field, "default")
            if isunion:
                uni = self._json_union_table(str(tget(ftype, "name") or ""))
                defbits = f"ptrtoint (ptr @ps.json.union.{uni} to i64)"
            elif isnested or islistmodel:
                childtyp = elemtyp if (isopt or islist) else ftype
                child = self._json_model_table(tacc(childtyp, "name"), seen)
                defbits = f"ptrtoint (ptr @ps.json.model.{child} to i64)"
                if (
                    islistmodel
                    and factory is not None
                    and not isinstance(factory, (str, int, bool, list))
                    and tget(factory, "name") == "list"
                ):
                    # The empty-list default of a model-list field: this
                    # branch claims the field ahead of the generic factory
                    # row below, so without the check here the default was
                    # silently dropped and the field stayed required.
                    hasdef = 3
                elif (
                    isopt
                    and default is not None
                    and not isinstance(default, (str, int, bool, list))
                    and tget(default, "kind") == "const"
                    and tget(default, "value") is None
                ):
                    # The None default of an optional nested field: the
                    # runtime writes the zeroed cell, no bits needed.
                    hasdef = 2
            elif (
                factory is not None
                and not isinstance(factory, (str, int, bool, list))
                and tget(factory, "name") == "list"
            ):
                hasdef = 3
            elif (
                default is not None
                and not isinstance(default, (str, int, bool, list))
                and tget(default, "kind") == "const"
            ):
                raw = tget(default, "value")
                if raw is None:
                    # The None default of an optional field: the runtime
                    # writes the zeroed cell, no bits needed.
                    hasdef = 2
                elif kind == 1:
                    defbits = str(int(raw) & 0xFFFFFFFFFFFFFFFF)
                    hasdef = 1
                elif kind == 2:
                    defbits = str(1 if raw in (True, "True", "true", "1", 1) else 0)
                    hasdef = 1
                elif kind == 6:
                    defbits = str(struct.unpack("<q", struct.pack("<d", float(raw)))[0] & 0xFFFFFFFFFFFFFFFF)
                    hasdef = 1
                elif kind == 3 and isinstance(raw, str):
                    # The str default: defbits points at a constant PsBuf
                    # (hasdef 4) - the length in the first eight bytes, the
                    # data pointer behind it. The bytes themselves are the
                    # second constant; the runtime copies the sixteen bytes
                    # into the slot and the immutable text is shared.
                    data = raw.encode("utf-8")
                    bsym = f"@ps.json.sdefb.{n}.{index}"
                    # The slot copies the constant PsBuf verbatim, so the
                    # program retains the text: the bytes carry the immortal
                    # refcount word in front like every compile-time
                    # constant, the data pointer eight bytes in.
                    word = "\\ff\\ff\\ff\\ff\\01\\00\\00\\80"
                    self.globals.append(
                        f'{bsym} = private unnamed_addr constant [{len(data) + 9} x i8] c"{word}{_llvm_bytes(data)}"'
                    )
                    ssym = f"@ps.json.sdef.{n}.{index}"
                    self.globals.append(
                        f"{ssym} = private constant {{ i64, ptr }} "
                        f"{{ i64 {len(data)}, ptr getelementptr ([{len(data) + 9} x i8], ptr {bsym}, i64 0, i64 8) }}"
                    )
                    defbits = f"ptrtoint (ptr {ssym} to i64)"
                    hasdef = 4
            entries.append(
                f"%ps.json.field {{ ptr {nsym}, i64 {wire_len}, i32 {kind}, i32 {off}, "
                f"i64 {defbits}, i32 {hasdef}, i32 {isopt} }}"
            )
        table = f"@ps.json.fields.{n}"
        self.globals.append(f"{table} = private constant [{len(entries)} x %ps.json.field] [{', '.join(entries)}]")
        size = f"ptrtoint (ptr getelementptr (%cls.{name}, ptr null, i64 1) to i64)"
        self.globals.append(
            f"@ps.json.model.{n} = private constant %ps.json.model "
            f"{{ ptr {table}, i32 {len(entries)}, i32 0, i64 {size} }}"
        )
        tset(self._json_model_tables, cache_key, str(n))
        return str(n)

    def _emit_json_loads_model(self, text: str, typ: dict[str, Any], symbol_name: str) -> str:
        """The typed-parse model path (issue #1666): the object parses
        directly into a fresh class struct — no dynval tree, no map.

        The tables come from `_json_model_table`, memoized per class so a
        model used at several loads sites emits once. The runtime scan
        dispatches a key by length and memcmp and writes the slot, so the
        per-key cost is the comparison, not a hash insert."""
        name = tacc(typ, "name")
        n = self._json_model_table(name)
        fields = self._json_model_fields(typ) or []
        table = f"@ps.json.fields.{n}"
        length, ptr = self._buf_parts(text)
        size_ptr = self.tmp()
        size = self.tmp()
        self.line(f"{size_ptr} = getelementptr %cls.{name}, ptr null, i64 1")
        self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
        slot = self._alloca("ptr")
        if symbol_name == "ps_json_loads_bytes":
            self._abi_decl("ps_json_loads_model_bytes", "void", ["i64", "ptr", "ptr", "i32", "i64", "ptr"])
            fn = "ps_json_loads_model_bytes"
        else:
            self._abi_decl("ps_json_loads_model", "void", ["i64", "ptr", "ptr", "i32", "i64", "ptr"])
            fn = "ps_json_loads_model"
        self.line(f"call void @{fn}(i64 {length}, ptr {ptr}, ptr {table}, i32 {len(fields)}, i64 {size}, ptr {slot})")
        objptr = self._load("ptr", slot)
        self._emit_json_constraint_checks(name, fields, objptr)
        return objptr

    def _emit_json_loads_model_list(self, text: str, elemtyp: dict[str, Any], symbol_name: str) -> str:
        """The root list-of-models parse: `json.loads` under `list[Model]`.

        The element model's field table and struct size drive the runtime
        array walk exactly like the single-model entry drives the object
        walk; the answer is the seq itself, the representation a class
        list already carries. Constraint checks run per element off the
        seq once the parse returns — every element is its own document
        object, so every element's constraints apply."""
        name = tacc(elemtyp, "name")
        n = self._json_model_table(name)
        fields = self._json_model_fields(elemtyp) or []
        table = f"@ps.json.fields.{n}"
        length, ptr = self._buf_parts(text)
        size_ptr = self.tmp()
        size = self.tmp()
        self.line(f"{size_ptr} = getelementptr %cls.{name}, ptr null, i64 1")
        self.line(f"{size} = ptrtoint ptr {size_ptr} to i64")
        slot = self._alloca("ptr")
        if symbol_name == "ps_json_loads_bytes":
            self._abi_decl("ps_json_loads_model_list_bytes", "void", ["i64", "ptr", "ptr", "i32", "i64", "ptr"])
            fn = "ps_json_loads_model_list_bytes"
        else:
            self._abi_decl("ps_json_loads_model_list", "void", ["i64", "ptr", "ptr", "i32", "i64", "ptr"])
            fn = "ps_json_loads_model_list"
        self.line(f"call void @{fn}(i64 {length}, ptr {ptr}, ptr {table}, i32 {len(fields)}, i64 {size}, ptr {slot})")
        seq = self._load("ptr", slot)
        self.needed.add("seq")
        count = self._call_ret("i64", "ps_seq_len", [f"ptr {seq}"])
        idx = self._alloca("i64")
        self.line(f"store i64 0, ptr {idx}")
        loop_l = self.fresh("jml.loop")
        body_l = self.fresh("jml.body")
        done_l = self.fresh("jml.done")
        self.line(f"br label %{loop_l}")
        self.terminated = 1
        self.block(loop_l)
        cur = self._load("i64", idx)
        more = self.tmp()
        self.line(f"{more} = icmp slt i64 {cur}, {count}")
        self.line(f"br i1 {more}, label %{body_l}, label %{done_l}")
        self.terminated = 1
        self.block(body_l)
        eslot = self._alloca("ptr")
        cur2 = self._load("i64", idx)
        self.line(f"call void @ps_seq_get(ptr {seq}, i64 {cur2}, ptr {eslot})")
        objptr = self._load("ptr", eslot)
        self._emit_json_constraint_checks(name, fields, objptr)
        nxt = self.tmp()
        cur3 = self._load("i64", idx)
        self.line(f"{nxt} = add i64 {cur3}, 1")
        self.line(f"store i64 {nxt}, ptr {idx}")
        self.line(f"br label %{loop_l}")
        self.terminated = 1
        self.block(done_l)
        return seq

    def _json_global(self, typ: dict[str, Any]) -> tuple[str, int]:
        entries: list[tuple[int, int] | None] = []

        def add(node: dict[str, Any]) -> int:
            idx = len(entries)
            entries.append(None)
            kind = self._t_kind(node)
            if kind == "int":
                tset(entries, idx, (1, 0))
            elif kind == "bool":
                tset(entries, idx, (2, 0))
            elif kind == "str":
                tset(entries, idx, (3, 0))
            elif kind == "list":
                child = add(self._t_elem_of(node))
                tset(entries, idx, (4, child))
            elif kind == "dict":
                child = add(self._t_map_value(node))
                tset(entries, idx, (5, child))
            elif kind == "float":
                tset(entries, idx, (6, 0))
            elif kind == "dynval":
                # Issue #1267: a dynamic slot inside a typed shape (the
                # `dict[str, object]` value). The runtime cell already
                # carries the arm, so the table entry is the bare kind.
                tset(entries, idx, (8, 0))
            elif self._t_is_optional(node):
                child = add(self._t_elem_of(node))
                tset(entries, idx, (7, child))
            else:
                raise IRError(f"no JSON type for {kind}")
            return idx

        root = add(typ)
        parts: list[str] = []
        for index in range(len(entries)):
            entry = entries[index]
            if entry is None:
                continue
            kind = entry[0]
            child = entry[1]
            parts.append(f"%ps.json.ty {{ i32 {kind}, i32 {child} }}")
        typed = ", ".join(parts)
        symbol = f"@ps.json.{self.json_n}"
        self.json_n += 1
        if not thas(self.globals, "%ps.json.ty = type { i32, i32 }"):
            self.globals.append("%ps.json.ty = type { i32, i32 }")
        self.globals.append(f"{symbol} = private constant [{len(entries)} x %ps.json.ty] [{typed}]")
        return symbol, root

    def _json_alloca(self, typ: dict[str, Any]) -> str:
        kind = self._t_kind(typ)
        if kind == "bool":
            return self._alloca("i32")
        if kind in {"list", "dict"}:
            return self._alloca("ptr")
        return self._alloca(_llvm_type(typ))

    def _json_read(self, typ: dict[str, Any], slot: str) -> str:
        kind = self._t_kind(typ)
        if kind == "bool":
            raw = self._load("i32", slot)
            reg = self.tmp()
            self.line(f"{reg} = trunc i32 {raw} to i1")
            return reg
        if kind in {"list", "dict"}:
            return self._load("ptr", slot)
        return self._load(_llvm_type(typ), slot)

    def _json_write(self, typ: dict[str, Any], value: str) -> str:
        slot = self._json_alloca(typ)
        kind = self._t_kind(typ)
        if kind == "bool":
            wide = self.tmp()
            self.line(f"{wide} = zext i1 {value} to i32")
            self.line(f"store i32 {wide}, ptr {slot}")
            return slot
        if kind in {"list", "dict"}:
            self.line(f"store ptr {value}, ptr {slot}")
            return slot
        self.line(f"store {_llvm_type(typ)} {value}, ptr {slot}")
        return slot

    def _emit_copy_deep(self, expr: dict[str, Any], values: list[str]) -> str:
        copy_args: list[dict[str, Any]] = _node_args(expr)
        symbol, root = self._copy_global(_type_of(copy_args[0]))
        self._abi_decl("ps_copy_deep", "ptr", ["ptr", "i32", "ptr"])
        return self._call_ret("ptr", "ps_copy_deep", [f"ptr {symbol}", f"i32 {root}", f"ptr {values[0]}"])

    def _copy_global(self, typ: dict[str, Any]) -> tuple[str, int]:
        entries: list[tuple[int, int] | None] = []

        def add(node: dict[str, Any]) -> int:
            idx = len(entries)
            entries.append(None)
            kind = self._t_kind(node)
            if kind == "int":
                tset(entries, idx, (1, 0))
            elif kind == "float":
                tset(entries, idx, (2, 0))
            elif kind == "str":
                tset(entries, idx, (3, 0))
            elif kind == "bytes":
                tset(entries, idx, (4, 0))
            elif kind == "list":
                child = add(self._t_elem_of(node))
                tset(entries, idx, (5, child))
            elif kind == "dict":
                child = add(self._t_map_value(node))
                tset(entries, idx, (6, child))
            else:
                raise IRError(f"no copy type for {kind}")
            return idx

        root = add(typ)
        parts: list[str] = []
        for index in range(len(entries)):
            entry = entries[index]
            if entry is None:
                continue
            kind = entry[0]
            child = entry[1]
            parts.append(f"%ps.copy.ty {{ i32 {kind}, i32 {child} }}")
        typed = ", ".join(parts)
        symbol = f"@ps.copy.{self.copy_n}"
        self.copy_n += 1
        if not thas(self.globals, "%ps.copy.ty = type { i32, i32 }"):
            self.globals.append("%ps.copy.ty = type { i32, i32 }")
        self.globals.append(f"{symbol} = private constant [{len(entries)} x %ps.copy.ty] [{typed}]")
        return symbol, root
