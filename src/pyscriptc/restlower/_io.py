"""print, input, open and NamedTemporaryFile lowering."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.reflection import kwargs_call_note
from pyscriptc.reprspec import elementwise_repr_ast, elementwise_reprable, type_spec
from pyscriptc.restlower._shared import (
    _asg,
    _call_builtin,
    _call_module,
    _class,
    _const_int,
    _const_json,
    _const_text,
    _field,
    _flag,
    _nm,
    _node_span,
    _node_type,
    _node_type_kind,
    _t_leaf,
    _type_elem,
    _type_kind,
    _type_name,
    _type_value,
)
from pyscriptc.tacc import tacc, tget, thas, tset, tupdate

_OPEN = {"r": 1, "w": 2, "rb": 3, "wb": 4, "a": 5, "ab": 6}

# The text I/O default is UTF-8 (PEP 540, PEP 686): `open(path)` decodes and
# encodes UTF-8 whatever the host locale says. `encoding=` is honored for a
# named codec, a str constant from the three below (CPython's normalized
# spellings: case folded, `_` read as `-`); the value rides the open call as
# a codec nibble above the mode code (UTF-8 0, ASCII 1, Latin-1 2) and the
# runtime decodes on the way up and encodes on the way down. Any other
# codec is a PS2001 fence naming the supported three. `errors=` carries the
# strict/replace/ignore policy as bits 8-9 of the same mode word.
_OPEN_ENCODINGS = {
    "utf-8": 0,
    "utf8": 0,
    "u8": 0,
    "ascii": 1,
    "us-ascii": 1,
    "latin-1": 2,
    "latin1": 2,
    "iso-8859-1": 2,
    "iso8859-1": 2,
    "l1": 2,
}
_ENC_SHIFT = 4
_ERR_SHIFT = 8
_OPEN_ERRORS = {"strict": 0, "replace": 1, "ignore": 2}


def _open_encoding(value: Any) -> int | None:
    """The codec nibble of an `encoding=` constant, or None when not lowered."""
    if value is None:
        return 0
    if not isinstance(value, str):
        return None
    return _OPEN_ENCODINGS.get(value.lower().replace("_", "-"))


# NamedTemporaryFile adds the read/write `+` modes; `open` keeps _OPEN only.
_TEMP_OPEN = {"r": 1, "w": 2, "rb": 3, "wb": 4, "a": 5, "ab": 6, "w+": 7, "w+b": 8}


_PRINT_KINDS = {"str", "int", "float", "bool", "bytes", "exc"}


def _printable(lo: Any, typ: dict[str, Any]) -> bool:
    """printable: a scalar (an exc prints its str()), or a tuple class whose fields are all printable."""

    if _type_kind(typ) in _PRINT_KINDS:
        return True
    if _type_kind(typ) == "class":
        name = _type_name(typ)
        if tget(lo.classes.get(name, {}), "tuple"):
            return all(_printable(lo, _node_type(field)) for field in tacc(lo.classes[name], "fields"))
    return False


def _container_repr(lo: Any, arg: dict[str, Any], span: dict[str, Any]) -> dict[str, Any] | None:
    """A print argument that is a list, set or dict rewrites to its repr str.

    `str(container)` is `repr(container)` for these types, so the argument
    becomes a `ps_seq_repr`/`ps_map_repr` abi call whose str result the
    ordinary print walk emits. The element type rides as a recursive spec
    string (`pyscriptc.reprspec`); every shape outside the printable set
    keeps the PS2003 fence. A `dict[str, dynval]` (issue #1267) rides the
    dynamic walk instead: the values are the tagged cells, so the spec
    string has nothing to say and `ps_dyn_map_repr` reads the tags.
    """

    typ = _node_type(arg)
    kind = _type_kind(typ)
    if kind == "dict":
        if _type_kind(_type_value(typ)) == "dynval":
            return lo._abi_call("builtins", "dyn_map_repr", [arg], _t_leaf("str"), "ps_dyn_map_repr", span)
        spec = type_spec(typ, lo.classes)
        if spec is None:
            return None
        spec_arg = _const_text(spec, "str", span)
        return lo._abi_call("builtins", "map_repr", [arg, spec_arg], _t_leaf("str"), "ps_map_repr", span)
    if kind == "list":
        if _type_kind(_type_elem(typ)) == "dynval":
            # A `list[object]` (issue #1267): the elements are the tagged
            # cells, so the walk is the dynamic one.
            return lo._abi_call("builtins", "dyn_seq_repr", [arg], _t_leaf("str"), "ps_dyn_seq_repr", span)
        elem_spec = type_spec(_type_elem(typ), lo.classes)
        if elem_spec is None:
            return None
        spec_arg = _const_text(elem_spec, "str", span)
        is_set = _const_int(2 if _flag(typ, "vartuple") else (1 if _flag(typ, "set") else 0), span)
        return lo._abi_call("builtins", "seq_repr", [arg, spec_arg, is_set], _t_leaf("str"), "ps_seq_repr", span)
    return None


def _print(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`print` lowers to the builtin of the same name; the emitter writes stdout.

    Subset: positional values of the compiler's scalar set (str, int, float,
    bool, bytes), `sep=`/`end=` str keywords, and `file=` naming sys.stdout
    or sys.stderr, and a literal `flush=`. The keyword exprs ride on the call
    dict so the emitter can splice them; `file` rides as a stream tag.
    """
    extras: dict[str, Any] = {}
    pending: list[tuple[str, ast.expr, ast.keyword]] = []
    for kw in node.keywords:
        if kw.arg is None:
            lo.fail(kw, "PS2002", kwargs_call_note())
        if kw.arg == "file":
            # `sys.stdout` (the default) or `sys.stderr` as the stream tag.
            resolved = lo._resolve_module(kw.value)
            if resolved is not None and resolved[1] == "sys" and resolved[2] in {"stdout", "stderr"}:
                tset(extras, "file", resolved[2])
                continue
            lo.fail(kw, "PS2002", "print file= takes sys.stdout or sys.stderr")
        if kw.arg == "flush":
            # flush=True asks for the stream flush after the write; False is
            # the default either way. A computed flag stays fenced: the
            # emitter splices the flush statically, and the runtime cost of
            # a conditional flush is never what the spelling means.
            if not isinstance(kw.value, ast.Constant) or not isinstance(kw.value.value, bool):
                lo.fail(kw, "PS2003", "print flush= takes a True or False literal")
            if kw.value.value:
                tset(extras, "flush", True)
            continue
        if kw.arg not in {"sep", "end"}:
            lo.fail(
                kw,
                "PS2003",
                f"print keyword argument {kw.arg} is not lowered; print supports sep= and end= only",
            )
        pending.append((kw.arg, kw.value, kw))
    expanded = lo._expand_starred(node)
    for arg in expanded:
        if isinstance(arg, ast.Starred):
            # print is variadic over heterogeneous values: a runtime list
            # spread has no static arity to print against, so the spread
            # keeps its own fence rather than the generic expression one.
            lo.fail(
                arg,
                "PS2002",
                "print of a positional spread is not lowered; join the values or pass them one by one",
            )
    ordered = len(expanded) + len(pending) > 1
    args = []
    for raw in expanded:
        value = lo._expr(raw)
        if ordered and tacc(value, "kind") not in {"const", "name"}:
            # Several print values evaluate left to right. Pin each complex
            # value before lowering the next one so a later argument's
            # dispatch prelude cannot run before an earlier call or mutation.
            pin = lo._temp("printarg")
            tset(lo.locals, pin, tacc(value, "type"))
            lo.prelude.append(_asg(pin, value, span))
            value = _nm(pin, tacc(value, "type"), span)
        args.append(value)
    for key, raw, kw in pending:
        value = lo._expr(raw)
        if _node_type_kind(value) != "str":
            lo.fail(kw, "PS1003", f"print {key}= takes a str")
        if ordered and tacc(value, "kind") not in {"const", "name"}:
            pin = lo._temp("printkw")
            tset(lo.locals, pin, tacc(value, "type"))
            lo.prelude.append(_asg(pin, value, span))
            value = _nm(pin, tacc(value, "type"), span)
        extras[key] = value
    for index, arg in enumerate(args):
        if _node_type_kind(arg) == "class" and tget(lo.classes.get(_type_name(_node_type(arg)), {}), "namedtuple"):
            # A namedtuple prints `P(x=1, y=2)` in CPython; the tuple-class
            # print here would show `(1, 2)`. Fence instead of diverging.
            lo.fail(node, "PS2003", "print of a namedtuple is not lowered; print its fields")
        if _node_type_kind(arg) == "dynval":
            # The tagged dynamic value (issue #1267): print calls str(), and
            # str() of a dynamic value is its arm's str form (the str arm's
            # text, every other arm's repr).
            tset(args, index, lo._abi_call("builtins", "dyn.str", [arg], _t_leaf("str"), "ps_dyn_str_form", span))
            continue
        if _node_type_kind(arg) == "union":
            tset(args, index, lo._union_str(arg, node, span))
            continue
        if not _printable(lo, _node_type(arg)):
            if _node_type_kind(arg) == "bytearray":
                # print(ba) applies str(ba), which is the repr spelling.
                tset(args, index, lo._abi_call("builtins", "bytearray.repr", [arg], _t_leaf("str"), "ps_ba_repr", span))
                continue
            if _node_type_kind(arg) == "class":
                called = None
                if tget(_node_type(arg), "island"):
                    # print(arr) of an island handle: the __str__ invoke
                    # island-side, unmarshalled back - exactly the str()
                    # conversion CPython's print applies (the numpy shape).
                    tset(args, index, lo._island_str_convert(arg, span))
                    continue
                if tget(_node_type(arg), "optional"):
                    # An optional value (`lineof` answers `int | None`):
                    # print unwraps the tag and prints the payload or
                    # `None`, the way CPython prints the value (issue
                    # #415, the library receipt).
                    called = lo._opt_print(arg, node, span)
                if called is None:
                    called = lo._dunder_call(node, arg, "__str__", [], _node_span(arg)) or lo._dunder_call(
                        node, arg, "__repr__", [], _node_span(arg)
                    )
                if called is not None:
                    tset(args, index, called)
                    continue
                if _type_name(_node_type(arg)) == "Path":
                    # print of a Path is its str form, the way str(p) lowers
                    # through the posix spelling (issue #1641).
                    tset(
                        args,
                        index,
                        lo._abi_call("pathlib", "Path.as_posix", [arg], _t_leaf("str"), "ps_path_posix", span),
                    )
                    continue
                dtname = _type_name(_node_type(arg))
                # print of the datetime family is the str form, which is
                # the isoformat spelling (issue #1819): the datetime with a
                # space separator, the date and the time exactly.
                if dtname == "DateTime":
                    tset(args, index, lo._abi_call("datetime", "str", [arg], _t_leaf("str"), "ps_dt_str", span))
                    continue
                if dtname == "Date":
                    tset(args, index, lo._abi_call("datetime", "str", [arg], _t_leaf("str"), "ps_date_iso", span))
                    continue
                if dtname == "Time":
                    tset(args, index, lo._abi_call("datetime", "str", [arg], _t_leaf("str"), "ps_tod_iso", span))
                    continue
                if dtname == "TimeDelta":
                    tset(args, index, lo._abi_call("datetime", "str", [arg], _t_leaf("str"), "ps_td_str", span))
                    continue
                if dtname == "TimeZone":
                    tset(args, index, lo._abi_call("datetime", "str", [arg], _t_leaf("str"), "ps_tz_str", span))
                    continue
                if dtname == "nddtype":
                    # print of a dtype object is its name, numpy's spelling.
                    tset(args, index, _field(arg, "name", _t_leaf("str"), span))
                    continue
            container = _container_repr(lo, arg, span)
            if container is not None:
                tset(args, index, container)
                continue
            if (
                _node_type_kind(arg) == "list"
                and _type_kind(_type_elem(_node_type(arg))) in {"class", "list"}
                and elementwise_reprable(_type_elem(_node_type(arg)), lo.classes)
            ):
                # A list of models prints as the elementwise repr join
                # (issue #1895), exactly CPython's list repr; a nested
                # list element recurses through the same rewrite.
                tset(args, index, lo._expr(elementwise_repr_ast(expanded[index])))
                continue
            lo.fail(
                node,
                "PS2003",
                f"print is lowered for str, int, float, bool, bytes and list/dict/set values,"
                f" not {_node_type_kind(arg)}; wrap it in str(...)",
            )
    # sep/end/file ride the extra side channel (schema completion, W2)
    expr = _call_builtin("print", args, _t_leaf("none"), span)
    tupdate(expr, extras)
    return expr


def _input(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`input()` reads one stdin line without the trailing newline.

    A str prompt writes to stdout without a newline and flushes before the
    read, CPython's exact ordering (issue #1863's census: the prompt form is
    the dominant spelling in real scripts). A non-str prompt stays fenced -
    CPython str()s it, and the coercion belongs to the print machinery.
    EOF raises RuntimeError in place of EOFError, which is not in the
    exception table.
    """
    if node.keywords:
        lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "input expects at most 1 argument(s)")
    if node.args:
        prompt = lo._expr(node.args[0])
        if tget(_node_type(prompt), "kind") != "str":
            lo.fail(node.args[0], "PS1003", "input's prompt is a str")
        return _call_module("builtins", "input", "ps_input_prompt", [prompt], _t_leaf("str"), span)
    return _call_module("builtins", "input", "ps_input_line", [], _t_leaf("str"), span)


def _named_temp(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """tempfile.NamedTemporaryFile(mode, delete) maps onto the open handle
    machinery: it returns a TextIO/BytesIO class whose ps_io_close unlinks
    the file when `delete` is true. `name`, `dir`, and the other CPython
    keywords stay fenced.
    """
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "tempfile.NamedTemporaryFile expects 0 or 1 argument(s)")
    if node.args and any(kw.arg == "mode" for kw in node.keywords):
        lo.fail(node, "PS2003", "NamedTemporaryFile mode is given twice")
    for kw in node.keywords:
        if kw.arg not in {"mode", "delete"}:
            lo.fail(node, "PS2003", "tempfile.NamedTemporaryFile lowers mode and delete keyword arguments")
    keep = 0
    for kw in node.keywords:
        if kw.arg == "delete":
            if not isinstance(kw.value, ast.Constant) or not isinstance(kw.value.value, bool):
                lo.fail(kw.value, "PS2002", "NamedTemporaryFile delete is a bool literal")
            keep = 0 if kw.value.value else 1
    mode = "w+b"
    positional = [*node.args, *[kw.value for kw in node.keywords if kw.arg == "mode"]]
    if positional:
        arg = positional[0]
        if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str) or arg.value not in _TEMP_OPEN:
            lo.fail(arg, "PS2002", "NamedTemporaryFile mode is one of r, w, rb, wb, a, ab, w+, w+b")
        mode = arg.value
    code = _TEMP_OPEN[mode]
    cls = "BytesIO" if thas(mode, "b") else "TextIO"
    args = [_const_json(code, span), _const_json(keep, span)]
    return lo._abi_call("tempfile", "NamedTemporaryFile", args, _class(cls), "ps_temp_named", span)


def _mkstemp(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`tempfile.mkstemp()` returns the `(fd, path)` pair as the synthetic
    tuple. Like the lowered `mkdtemp`, the file lands in the system temp
    directory; CPython's `suffix`/`prefix`/`dir`/`text` arguments stay
    fenced. The caller owns the fd and unlinks the file itself, so the
    probe prints booleans (the path differs between runs).
    """
    if node.keywords:
        lo.fail(node, "PS2003", "tempfile.mkstemp lowers the 0-argument form only")
    if len(node.args) > 0:
        lo.fail(node, "PS2003", "tempfile.mkstemp lowers the 0-argument form only")
    record = lo._tuple_type([_t_leaf("int"), _t_leaf("str")], node)
    call = lo._abi_call("tempfile", "mkstemp", [], record, "ps_temp_mkstemp", span)
    box = lo._temp("mkst")
    tset(lo.locals, box, record)
    lo.prelude.append(_asg(box, call, span))
    rec = _nm(box, record, span)
    fd = _field(rec, "_0", _t_leaf("int"), span)
    path = _field(rec, "_1", _t_leaf("str"), span)
    return lo._materialize_tuple([fd, path], span, node)


def _open(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) > 2:
        # CPython's third positional is `buffering`; the row keeps `file`,
        # `mode` and the `encoding=` keyword, so extra positionals fence.
        lo.fail(node, "PS2003", "open expects 1 or 2 positional arguments; buffering is not lowered")
    slots: list[ast.expr | None] = [
        node.args[0] if len(node.args) > 0 else None,
        node.args[1] if len(node.args) > 1 else None,
    ]
    if any(kw.arg is None for kw in node.keywords):
        lo.fail(node, "PS2002", "**kwargs are not lowered")
    codec = 0
    errors = 0
    encoding_seen = False
    errors_seen = False
    codec_expr: ast.expr | None = None
    for kw in node.keywords:
        if kw.arg == "encoding":
            encoding_seen = True
            found = _open_encoding(kw.value.value) if isinstance(kw.value, ast.Constant) else None
            if len(node.args) > 2:
                lo.fail(kw, "PS2001", "open encoding= is utf-8, ascii, or latin-1")
            if found is None:
                # A variable encoding (issue #415, the library receipt): the
                # codec is a runtime fact, so the name lowers to the
                # runtime's codec lookup and the open takes the codec as its
                # own argument. The name must be a str.
                if not isinstance(kw.value, ast.Name):
                    lo.fail(kw, "PS2001", "open encoding= is utf-8, ascii, or latin-1")
                codec_expr = kw.value
            else:
                codec = found
        elif kw.arg == "errors":
            errors_seen = True
            if not isinstance(kw.value, ast.Constant) or not isinstance(kw.value.value, str):
                lo.fail(kw, "PS2001", "open errors= takes a strict, replace, or ignore string literal")
            found_errors = _OPEN_ERRORS.get(kw.value.value.lower())
            if found_errors is None:
                lo.fail(kw, "PS2001", "open errors= is strict, replace, or ignore")
            errors = found_errors
        elif kw.arg == "newline":
            # The csv-idiom spelling: newline="" (or "\n") asks for exactly
            # the no translation the subset's streams already perform, and
            # None is the default either way. The translating spellings
            # ("\r", "\r\n") would rewrite bytes on write, which the
            # streams never do - those stay fenced rather than diverge.
            if not isinstance(kw.value, ast.Constant) or kw.value.value not in {"", "\n", None}:
                lo.fail(kw, "PS2001", "open newline= is the empty string; translation is not lowered")
        elif kw.arg == "mode":
            if slots[1] is not None:
                lo.fail(kw, "PS2003", "mode given more than once")
            slots[1] = kw.value
        else:
            lo.fail(kw, "PS2003", f"open keyword {kw.arg} is not lowered; open lowers encoding= and errors= only")
    if slots[0] is None:
        lo.fail(node, "PS2003", "open expects a path and an optional mode literal")
    path = lo._expr(slots[0])
    if _node_type_kind(path) != "str":
        lo.fail(node, "PS1003", "open path is str")
    mode = "r"
    if slots[1] is not None:
        mode_node = slots[1]
        if not isinstance(mode_node, ast.Constant) or not isinstance(mode_node.value, str):
            lo.fail(node, "PS2001", "open mode must be a string literal")
        mode = mode_node.value
    if mode not in _OPEN:
        lo.fail(node, "PS2001", "open mode is not lowered")
    cls = "BytesIO" if thas(mode, "b") else "TextIO"
    if encoding_seen and thas(mode, "b"):
        lo.fail(node, "PS2001", "binary mode doesn't take an encoding argument")
    if errors_seen and thas(mode, "b"):
        lo.fail(node, "PS2001", "binary mode doesn't take an errors argument")
    if codec_expr is not None:
        # The variable encoding (issue #415, the library receipt): the
        # codec lookup is a runtime fact, and the open takes the codec
        # beside the mode. The name must be a str.
        name = lo._expr(codec_expr)
        if _node_type_kind(name) != "str":
            lo.fail(codec_expr, "PS2001", "open encoding= is utf-8, ascii, or latin-1")
        codec_value = lo._abi_call("io", "codec", [name], _t_leaf("int"), "ps_io_codec", span)
        code = _const_int(_OPEN[mode], span)
        err_value = _const_int(errors, span)
        return lo._abi_call("io", "open", [path, code, codec_value, err_value], _class(cls), "ps_io_open_enc", span)
    code = _const_int(_OPEN[mode] | (codec << _ENC_SHIFT) | (errors << _ERR_SHIFT), span)
    return lo._abi_call("io", "open", [path, code], _class(cls), "ps_io_open", span)
