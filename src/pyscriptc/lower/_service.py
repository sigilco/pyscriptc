# SPDX-License-Identifier: Apache-2.0
"""The `pyscriptc.service` compile-time route composition (issue #1676).

`serve(routes)` is a compiler intrinsic, not a runtime call: the desugar
rewrites it before any lowering pass runs. The route table is a syntactic
constant - a list literal inline or a module-level assignment used only for
the serve call - and every entry is a (method, path, handler) triple of two
str constants and a direct function reference. The rewrite reads the handler
signatures out of the module tree (the annotation IS the schema: a param
named in the path pattern is the extraction seam, a param typed as a class
is the typed-parse validation seam, the return annotation drives the dumps
mirror) and splices a generated BaseHTTPRequestHandler service into the
module AST. The generated code is ordinary lowered-subset Python, so every
runtime behavior - the http.server substrate, the typed-parse tables, the
model serialization - rides the machinery the validation lanes already
verify instead of a parallel codegen path.

The decorator spelling of the web frameworks is deliberately not the shape:
a statically compiled whole-program compiler cannot lower registration
side effects, and the closed route set is exactly what makes the dispatch
compile-time composition rather than runtime routing (the chttp lesson).
"""

from __future__ import annotations

import ast

from pyscriptc.errors import span_of
from pyscriptc.lower._core import Fence

SERVICE_MODULE = "pyscriptc.service"

# The method set the generated do_<METHOD> handlers cover;
# BaseHTTPRequestHandler dispatches on the verb name.
_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH"}

_SCALAR_CONVERTERS = {"int", "float", "str"}


def _fail(node: ast.AST, code: str, message: str, filename: str) -> None:
    raise Fence(code, message, span_of(node, filename), None)


def _serve_names(tree: ast.Module) -> tuple[set[str], list[ast.stmt]]:
    """The local names `serve` is bound under, from the service from-import.

    Returns (names, import statements to drop). Any other import spelling of
    the service module is a fence: the intrinsic needs the direct name.
    """
    names: set[str] = set()
    drop: list[ast.stmt] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == SERVICE_MODULE and not stmt.level:
            for alias in stmt.names:
                if alias.name == "serve":
                    names.add(alias.asname or alias.name)
                else:
                    names.add("")  # ignored member; the import row still drops
            drop.append(stmt)
        elif isinstance(stmt, ast.Import) and any(a.name == SERVICE_MODULE for a in stmt.names):
            # `import pyscriptc.service` binds a module object the intrinsic
            # cannot spell through; require the from-import form.
            raise Fence(
                "PS2002",
                "the service framework spells `from pyscriptc.service import serve` (issue #1676)",
                span_of(stmt, ""),
                None,
            )
    return names, drop


def _find_serve_calls(tree: ast.Module, names: set[str]) -> list[ast.Expr]:
    calls: list[ast.Expr] = []
    for stmt in tree.body:
        if (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Call)
            and isinstance(stmt.value.func, ast.Name)
            and stmt.value.func.id in names
        ):
            calls.append(stmt)
    return calls


def _route_list(node: ast.Call, tree: ast.Module, filename: str) -> tuple[list[ast.expr], ast.stmt | None]:
    """The route entries plus the assignment statement to drop, if the table
    is a named module constant rather than an inline literal."""
    if not node.args:
        _fail(node, "PS2003", "serve expects the route table as its first argument", filename)
    table = node.args[0]
    if isinstance(table, ast.List):
        return list(table.elts), None
    if isinstance(table, ast.Name):
        target = table.id
        found: ast.Assign | ast.AnnAssign | None = None
        for stmt in tree.body:
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
                and stmt.targets[0].id == target
            ):
                found = stmt
                break
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == target:
                found = stmt
                break
        if found is None or found.value is None or not isinstance(found.value, ast.List):
            _fail(
                table,
                "PS2002",
                f"serve route table {target} is not a module-level list constant (issue #1676)",
                filename,
            )
        assert isinstance(found.value, ast.List)
        return list(found.value.elts), found
    _fail(
        node,
        "PS2002",
        "serve route table is a list constant or the name of one - the compiler walks it at compile time (issue #1676)",
        filename,
    )
    raise AssertionError("unreachable")


def _segments(pattern: str, node: ast.AST, filename: str) -> list[tuple[str, str]]:
    """The pattern as (kind, text) segments: ('lit', 'users') or ('param', 'id')."""
    if not pattern.startswith("/"):
        _fail(node, "PS2003", f"route path {pattern!r} starts with /", filename)
    out: list[tuple[str, str]] = []
    for raw in pattern.strip("/").split("/"):
        if not raw:
            continue
        if raw.startswith("{") and raw.endswith("}"):
            name = raw[1:-1]
            if not name.isidentifier():
                _fail(node, "PS2003", f"route parameter {raw!r} is not a valid name", filename)
            out.append(("param", name))
        elif "{" in raw or "}" in raw:
            _fail(node, "PS2003", f"route segment {raw!r} mixes literal and parameter text", filename)
        else:
            out.append(("lit", raw))
    return out


def _annotation_name(ann: ast.expr | None) -> str | None:
    if isinstance(ann, ast.Name):
        return ann.id
    return None


def _handler_info(
    fn: ast.FunctionDef, segments: list[tuple[str, str]], method: str, node: ast.AST, filename: str
) -> dict[str, object]:
    """Read the handler signature: params are annotated scalars matching the
    path parameters, plus at most one class-typed body param. The return
    annotation is a class or str."""
    params: list[dict[str, object]] = []
    path_names = {text for kind, text in segments if kind == "param"}
    body_param: dict[str, object] | None = None
    for arg in fn.args.args:
        ann = _annotation_name(arg.annotation)
        if ann is None:
            _fail(arg, "PS2003", f"serve handler {fn.name} parameter {arg.arg} needs a plain annotation", filename)
        if arg.arg in path_names:
            if ann not in _SCALAR_CONVERTERS:
                _fail(
                    arg, "PS2003", f"serve path parameter {arg.arg} converts to int, float or str, not {ann}", filename
                )
            params.append({"name": arg.arg, "kind": "path", "type": ann})
        else:
            if ann in _SCALAR_CONVERTERS:
                # A scalar parameter that matches no path segment is the
                # query-parameter seam (issue #1684): optional when the
                # signature carries a default, required otherwise.
                params.append({"name": arg.arg, "kind": "query", "type": ann})
                continue
            if ann == "bool":
                _fail(
                    arg,
                    "PS2003",
                    (
                        f"serve handler {fn.name} parameter {arg.arg} is a bool, which neither path "
                        "nor query converts (issue #1676)"
                    ),
                    filename,
                )
            if body_param is not None:
                _fail(arg, "PS2003", f"serve handler {fn.name} has more than one body parameter", filename)
            body_param = {"name": arg.arg, "kind": "body", "type": ann}
    for pname in path_names:
        if not any(p["name"] == pname for p in params):
            _fail(
                node,
                "PS2003",
                f"serve route parameter {pname} has no matching handler parameter in {fn.name}",
                filename,
            )
    if body_param is not None and method == "GET":
        _fail(node, "PS2003", f"serve GET handler {fn.name} cannot take a body", filename)
    # The defaults of the trailing positional args, keyed by the parameter
    # name: query extraction reads them for the optional/required split.
    positional = list(fn.args.args)
    defaults: dict[str, ast.expr] = {}
    ndefaults = len(fn.args.defaults)
    for arg, default in zip(positional[len(positional) - ndefaults :], fn.args.defaults, strict=True):
        defaults[arg.arg] = default
    for param in params:
        if param["kind"] != "query" or param["name"] not in defaults:
            continue
        node_default = defaults[param["name"]]
        value = node_default.value if isinstance(node_default, ast.Constant) else None
        if (
            not isinstance(node_default, ast.Constant)
            or isinstance(value, bool)
            or not isinstance(value, (int, float, str))
        ):
            _fail(
                node_default, "PS2003", f"serve query parameter {param['name']} default is a scalar constant", filename
            )
        ptype = param["type"]
        if ptype == "int" and not isinstance(value, int):
            _fail(
                node_default,
                "PS2003",
                f"serve query parameter {param['name']} default does not match its int type",
                filename,
            )
        if ptype == "float" and not isinstance(value, (int, float)):
            _fail(
                node_default,
                "PS2003",
                f"serve query parameter {param['name']} default does not match its float type",
                filename,
            )
        if ptype == "str" and not isinstance(value, str):
            _fail(
                node_default,
                "PS2003",
                f"serve query parameter {param['name']} default does not match its str type",
                filename,
            )
        param["default"] = value
    ret = _annotation_name(fn.returns)
    if ret is None:
        _fail(fn, "PS2003", f"serve handler {fn.name} needs a return annotation of a model class or str", filename)
    return {
        "name": fn.name,
        "params": params,
        "body": body_param,
        "return": ret,
        "node": fn,
    }


def _parse_routes(entries: list[ast.expr], tree: ast.Module, filename: str) -> list[dict[str, object]]:
    functions = {stmt.name: stmt for stmt in tree.body if isinstance(stmt, ast.FunctionDef)}
    routes: list[dict[str, object]] = []
    for entry in entries:
        if not isinstance(entry, ast.Tuple) or len(entry.elts) != 3:
            _fail(entry, "PS2003", "serve route entries are (method, path, handler) triples", filename)
        method_node, path_node, handler_node = entry.elts
        if not (isinstance(method_node, ast.Constant) and isinstance(method_node.value, str)):
            _fail(method_node, "PS2003", "serve route method is a str constant", filename)
        if not (isinstance(path_node, ast.Constant) and isinstance(path_node.value, str)):
            _fail(path_node, "PS2003", "serve route path is a str constant", filename)
        if not isinstance(handler_node, ast.Name):
            _fail(handler_node, "PS2003", "serve route handler is a direct function reference", filename)
        method = method_node.value.upper()  # type: ignore[union-attr]
        if method not in _METHODS:
            _fail(method_node, "PS2003", f"serve method {method} is not one of {sorted(_METHODS)}", filename)
        fn = functions.get(handler_node.id)
        if fn is None:
            _fail(handler_node, "PS2003", f"serve handler {handler_node.id} is not a module-level function", filename)
        assert isinstance(path_node.value, str)
        segments = _segments(path_node.value, path_node, filename)
        info = _handler_info(fn, segments, method, entry, filename)  # type: ignore[arg-type]
        routes.append({"method": method, "path": path_node.value, "segments": segments, "handler": info})
    return routes


def _gen_route_check(route: dict[str, object]) -> list[str]:
    """The dispatch lines of one route inside its do_<METHOD> — condition
    and body. Path matching is generated straight-line code: the static
    segment count plus the literal comparisons, then the typed conversions."""
    segments: list[tuple[str, str]] = route["segments"]  # type: ignore[assignment]
    handler: dict[str, object] = route["handler"]  # type: ignore[assignment]

    # '/users' splits to ['', 'users']: the split parts count is the segment
    # count plus one, and literal segment i sits at index i + 1.
    count = len(segments) + 1
    conds = [f"len(__ps_parts) == {count}"]
    for i, (kind, text) in enumerate(segments):
        if kind == "lit":
            conds.append(f"__ps_parts[{i + 1}] == {text!r}")
    cond = " and ".join(conds) if segments else "len(__ps_parts) == 2 and __ps_parts[1] == ''"
    lines = [f"        if {cond}:"]
    call_args: list[str] = []
    body = None
    for param in handler["params"]:  # type: ignore[union-attr]
        pname: str = param["name"]  # type: ignore[assignment]
        ptype: str = param["type"]  # type: ignore[assignment]
        if param["kind"] == "query":
            continue
        idx = next(i for i, (kind, text) in enumerate(segments) if kind == "param" and text == pname) + 1
        var = f"__ps_p_{pname}"
        if ptype == "str":
            lines.append(f"            {var}: str = __ps_parts[{idx}]")
        else:
            lines += [
                "            try:",
                f"                {var}: {ptype} = {ptype}(__ps_parts[{idx}])",
                "            except ValueError:",
                '                __ps_svc_respond(self, 404, \'{"error":"not found"}\')',
                "                return",
            ]
        call_args.append(f"{pname}={var}")
    # The query-parameter seam (issue #1684): a scalar param matching no
    # path segment reads the urlencoded query. Required means absent is a
    # 422; a default makes the parameter optional. A failed numeric
    # conversion is a 422, not the path's route no-match 404.
    for param in handler["params"]:  # type: ignore[union-attr]
        if param["kind"] != "query":
            continue
        qname: str = param["name"]  # type: ignore[assignment]
        qtype: str = param["type"]  # type: ignore[assignment]
        raw = f"__ps_qv_{qname}"
        has = f"__ps_has_{qname}"
        var = f"__ps_p_{qname}"
        bad = '{"error":"validation failed","detail":"query parameter ' + qname + '"}'
        missing = '{"error":"validation failed","detail":"missing required query parameter ' + qname + '"}'
        lines += [
            f'            {raw}: str = ""',
            f"            {has}: bool = False",
            "            if len(__ps_qparts) > 1:",
            '                for __ps_pair in __ps_qparts[1].split("&"):',
            '                    __ps_kv: list[str] = __ps_pair.split("=")',
            f'                    if len(__ps_kv) == 2 and __ps_kv[0] == "{qname}":',
            f"                        {raw} = urllib.parse.unquote_plus(__ps_kv[1])",
            f"                        {has} = True",
        ]
        if "default" in param:
            default = param["default"]
            if qtype == "str":
                lines.append(f"            {var}: str = {default!r}")
            else:
                lines.append(f"            {var}: {qtype} = {qtype}({default!r})")
            lines.append(f"            if {has}:")
            if qtype == "str":
                lines.append(f"                {var} = {raw}")
            else:
                lines += [
                    "                try:",
                    f"                    {var} = {qtype}({raw})",
                    "                except ValueError:",
                    f"                    __ps_svc_respond(self, 422, {bad!r})",
                    "                    return",
                ]
        else:
            lines += [
                f"            if not {has}:",
                f"                __ps_svc_respond(self, 422, {missing!r})",
                "                return",
            ]
            if qtype == "str":
                lines.append(f"            {var}: str = {raw}")
            else:
                lines += [
                    "            try:",
                    f"                {var}: {qtype} = {qtype}({raw})",
                    "            except ValueError:",
                    f"                __ps_svc_respond(self, 422, {bad!r})",
                    "                return",
                ]
        call_args.append(f"{qname}={var}")
    if handler["body"] is not None:
        body = handler["body"]
    if body is not None:
        bname: str = body["name"]  # type: ignore[union-attr]
        btype: str = body["type"]  # type: ignore[assignment]
        lines += [
            '            __ps_length_raw = self.headers.get("Content-Length")',
            "            if __ps_length_raw is None:",
            '                __ps_svc_respond(self, 400, \'{"error":"missing content length"}\')',
            "                return",
            "            __ps_raw = self.rfile.read(int(__ps_length_raw))",
            "            try:",
            f"                __ps_body: {btype} = json.loads(__ps_raw.decode())",
            "            except ValueError as __ps_exc:",
            "                __ps_svc_respond(",
            "                    self, 422,",
            '                    \'{"error":"validation failed","detail":"\' + str(__ps_exc) + \'"}\',',
            "                )",
            "                return",
        ]
        call_args.append(f"{bname}=__ps_body")
    ret: str = handler["return"]  # type: ignore[assignment]
    fname: str = handler["name"]  # type: ignore[assignment]
    args_text = ", ".join(call_args)
    if ret == "str":
        lines += [
            f"            __ps_result: str = {fname}({args_text})",
            "            __ps_svc_respond(self, 200, __ps_result)",
        ]
    else:
        lines += [
            f"            __ps_result_m: {ret} = {fname}({args_text})",
            "            __ps_svc_respond(self, 200, json.dumps(__ps_result_m))",
        ]
    lines.append("            return")
    return lines


def _generate(routes: list[dict[str, object]], host: str, port: int) -> str:
    """The desugared service source. Everything generated is ordinary
    lowered-subset Python; the runtime behaviors ride the verified lanes."""
    methods = sorted({route["method"] for route in routes})  # type: ignore[type-var]
    needs_query = any(
        param["kind"] == "query"
        for route in routes
        for param in route["handler"]["params"]  # type: ignore[index,union-attr]
    )
    out: list[str] = [
        "import json",
        "import urllib.parse" if needs_query else "",
        "from http.server import BaseHTTPRequestHandler, HTTPServer",
        "",
        "",
        'def __ps_svc_respond(__ps_handler: "__ps_svc_Handler", __ps_status: int, __ps_text: str) -> None:',
        "    __ps_handler.send_response(__ps_status)",
        '    __ps_handler.send_header("Content-Type", "application/json")',
        "    __ps_handler.end_headers()",
        "    __ps_handler.wfile.write(__ps_text.encode())",
        "",
        "",
        "class __ps_svc_Handler(BaseHTTPRequestHandler):",
        "    def log_message(self, format: str, *args: object) -> None:",
        "        pass",
        "",
    ]
    for method in methods:
        out.append(f"    def do_{method}(self) -> None:")
        out.append('        __ps_qparts: list[str] = self.path.split("?")')
        out.append('        __ps_parts: list[str] = __ps_qparts[0].split("/")')
        for route in routes:
            if route["method"] == method:
                out.extend(_gen_route_check(route))
        out.append('        __ps_svc_respond(self, 404, \'{"error":"not found"}\')')
        out.append("")
    out += [
        "",
        "def __ps_svc_main() -> None:",
        f"    __ps_server = HTTPServer(({host!r}, {port}), __ps_svc_Handler)",
        "    __ps_server.serve_forever()",
        "",
        "",
        "__ps_svc_main()",
    ]
    return "\n".join(out) + "\n"


def rewrite_serve(tree: ast.Module, filename: str) -> ast.Module:
    """The serve() desugar: rewrite every compile-time route composition in
    the module tree into the generated service. No serve spelling, no work.
    """
    names, drop_imports = _serve_names(tree)
    if not names:
        return tree
    names.discard("")
    calls = _find_serve_calls(tree, names)
    if not calls:
        # The import without a call is a spelling error worth naming: the
        # module exists only for the intrinsic.
        raise Fence(
            "PS2002",
            "pyscriptc.service is imported but serve is never called at module level (issue #1676)",
            span_of(drop_imports[0], filename),
            None,
        )
    if len(calls) > 1:
        raise Fence(
            "PS2002",
            "serve is called once per program: the route table is the whole service (issue #1676)",
            span_of(calls[1], filename),
            None,
        )
    call_stmt = calls[0]
    node: ast.Call = call_stmt.value  # type: ignore[assignment]
    entries, drop_assign = _route_list(node, tree, filename)
    routes = _parse_routes(entries, tree, filename)
    host = "127.0.0.1"
    port = 8000
    for keyword in node.keywords:
        if keyword.arg == "host":
            if not (isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str)):
                _fail(keyword.value, "PS2003", "serve host is a str constant", filename)
            host = keyword.value.value
        elif keyword.arg == "port":
            if not (
                isinstance(keyword.value, ast.Constant)
                and isinstance(keyword.value.value, int)
                and not isinstance(keyword.value.value, bool)
            ):
                _fail(keyword.value, "PS2003", "serve port is an int constant", filename)
            port = keyword.value.value
        else:
            _fail(node, "PS2003", f"serve keyword {keyword.arg} is not lowered", filename)
    source = _generate(routes, host, port)
    generated = ast.parse(source)
    body: list[ast.stmt] = []
    for stmt in tree.body:
        if stmt in drop_imports or stmt is drop_assign:
            continue
        if stmt is call_stmt:
            body.extend(generated.body)
            continue
        body.append(stmt)
    tree.body = body
    return tree
