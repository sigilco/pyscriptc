"""tomllib call lowering."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.lower._core import _mk_span, _mk_type, _show
from pyscriptc.lower._stdlib_shared import _mod_call
from pyscriptc.restlower._shared import _node_type, _node_type_kind, _t_leaf
from pyscriptc.tirserde import dict_to_node, node_to_dict
from pyscriptc.tacc import tacc, thas, tget, tisnode, titems


def _tomllib_call(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None, attr: str
) -> dict[str, Any]:
    """`tomllib.loads(text)` is `json.loads(ps_toml_to_json(text))`: the TOML
    document is re-emitted as JSON in C and read into the annotated type, so
    the shape rules are json.loads' own. `tomllib.load(fp)` is the same parse
    over `fp.read()` decoded as UTF-8 - CPython's own spelling, since the
    binary file's bytes are the document (issue #255)."""
    if attr not in {"load", "loads"}:
        lo.fail(node, "PS2001", f"tomllib.{attr} is not in the lowered subset of tomllib")
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", f"tomllib.{attr} expects 1 argument(s)")
    if attr == "load":
        if expect is None:
            lo.fail(node, "PS1001", "tomllib.load needs the result annotation")
        lo._json_type(node, expect, "tomllib.load")
        source = lo._expr(node.args[0])
        if str(tget(_node_type(source), "name", "")) != "BytesIO":
            # CPython raises TypeError unless the file is binary; the
            # compile-native answer to a runtime type error is the fence.
            lo.fail(node, "PS1003", "tomllib.load file must be opened in binary mode")
        # The file expression lowers exactly once here - the read, the
        # decode and the parse chain all consume the one evaluation, so an
        # inlined `tomllib.load(open(path, "rb"))` opens the file once.
        read_ir = lo._abi_call("io", "BytesIO.read", [source], _t_leaf("bytes"), "ps_io_read", span)
        text_ir = node_to_dict(
            _ir.call(
                _ir.method_callee("bytes", "decode"),
                [dict_to_node(read_ir)],
                _mk_type(_t_leaf("str")),
                _mk_span(span),
                "",
                "",
                -1,
            )
        )
        doc = _mod_call("tomllib", "load", [text_ir], _t_leaf("str"), span)
        doc.update({"symbol": "ps_toml_to_json"})
        return _mod_call("json", "loads", [doc], expect, span)
    if expect is None:
        lo.fail(node, "PS1001", "tomllib.loads needs the result annotation")
    lo._json_type(node, expect, "tomllib.loads")
    text = lo._expr(node.args[0])
    if _node_type_kind(text) != "str":
        lo.fail(node, "PS1003", "tomllib.loads argument is " + _show(_node_type(text)) + ", expected str")
    doc = _mod_call("tomllib", "loads", [text], _t_leaf("str"), span)
    doc.update({"symbol": "ps_toml_to_json"})
    return _mod_call("json", "loads", [doc], expect, span)
