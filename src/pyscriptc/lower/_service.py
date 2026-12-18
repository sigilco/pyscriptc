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
from pyscriptc.tacc import tacc, tget, thas, tset

SERVICE_MODULE = "pyscriptc.service"

# The method set the generated do_<METHOD> handlers cover;
# BaseHTTPRequestHandler dispatches on the verb name.
_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH"}

_SCALAR_CONVERTERS = {"int", "float", "str"}


def _fail(node: ast.AST, code: str, message: str, filename: str) -> None:
    raise Fence(code, message, span_of(node, filename), None)


def _serve_names(tree: ast.Module) -> tuple[set[str], set[str], list[ast.stmt]]:
    """The local names `serve` and `App` are bound under, from the service
    from-import.

    Returns (serve names, app class names, import statements to drop). Any
    other import spelling of the service module is a fence: the intrinsic
    needs the direct name.
    """
    names: set[str] = set()
    app_names: set[str] = set()
    drop: list[ast.stmt] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == SERVICE_MODULE and not stmt.level:
            for alias in stmt.names:
                if alias.name == "serve":
                    names.add(alias.asname or alias.name)
                elif alias.name == "App":
                    app_names.add(alias.asname or alias.name)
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
    return names, app_names, drop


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
        elif thas(raw, "{") or thas(raw, "}"):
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
        if not any(tacc(p, "name") == pname for p in params):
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
        if tacc(param, "kind") != "query" or tacc(param, "name") not in defaults:
            continue
        node_default = defaults[tacc(param, "name")]
        value = node_default.value if isinstance(node_default, ast.Constant) else None
        if (
            not isinstance(node_default, ast.Constant)
            or isinstance(value, bool)
            or not isinstance(value, (int, float, str))
        ):
            _fail(
                node_default,
                "PS2003",
                f"serve query parameter {tacc(param, 'name')} default is a scalar constant",
                filename,
            )
        ptype = tacc(param, "type")
        if ptype == "int" and not isinstance(value, int):
            _fail(
                node_default,
                "PS2003",
                f"serve query parameter {tacc(param, 'name')} default does not match its int type",
                filename,
            )
        if ptype == "float" and not isinstance(value, (int, float)):
            _fail(
                node_default,
                "PS2003",
                f"serve query parameter {tacc(param, 'name')} default does not match its float type",
                filename,
            )
        if ptype == "str" and not isinstance(value, str):
            _fail(
                node_default,
                "PS2003",
                f"serve query parameter {tacc(param, 'name')} default does not match its str type",
                filename,
            )
        tset(param, "default", value)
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
    routes: list[dict[str, object]] = []
    functions = {stmt.name: stmt for stmt in tree.body if isinstance(stmt, ast.FunctionDef)}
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
        routes.append({"method": method, "path": path_node.value, "segments": segments, "handler": info, "status": 200})
    return routes


def _gen_route_check(route: dict[str, object]) -> list[str]:
    """The dispatch lines of one route inside its do_<METHOD> — condition
    and body. Path matching is generated straight-line code: the static
    segment count plus the literal comparisons, then the typed conversions."""
    segments: list[tuple[str, str]] = tacc(route, "segments")  # type: ignore[assignment]
    handler: dict[str, object] = tacc(route, "handler")  # type: ignore[assignment]
    suv = "_" + str(tacc(handler, "name"))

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
    for param in tacc(handler, "params"):  # type: ignore[union-attr]
        pname: str = tacc(param, "name")  # type: ignore[assignment]
        ptype: str = tacc(param, "type")  # type: ignore[assignment]
        if tacc(param, "kind") == "query":
            continue
        idx = next(i for i, (kind, text) in enumerate(segments) if kind == "param" and text == pname) + 1
        var = f"__ps_p{suv}_{pname}"
        if ptype == "str":
            lines.append(f"            {var}: str = __ps_parts[{idx}]")
        else:
            lines += [
                "            try:",
                f"                {var}: {ptype} = {ptype}(__ps_parts[{idx}])",
                "            except ValueError:",
                '                __ps_svc_respond(self, 404, \'{"error":"not found"}\', __ps_headers)',
                "                return",
            ]
        call_args.append(f"{pname}={var}")
    # The query-parameter seam (issue #1684): a scalar param matching no
    # path segment reads the urlencoded query. Required means absent is a
    # 422; a default makes the parameter optional. A failed numeric
    # conversion is a 422, not the path's route no-match 404.
    for param in tacc(handler, "params"):  # type: ignore[union-attr]
        if tacc(param, "kind") != "query":
            continue
        qname: str = tacc(param, "name")  # type: ignore[assignment]
        qtype: str = tacc(param, "type")  # type: ignore[assignment]
        raw = f"__ps_qv{suv}_{qname}"
        has = f"__ps_has{suv}_{qname}"
        var = f"__ps_p{suv}_{qname}"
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
        if thas(param, "default"):
            default = tacc(param, "default")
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
                    f"                    __ps_svc_respond(self, 422, {bad!r}, __ps_headers)",
                    "                    return",
                ]
        else:
            lines += [
                f"            if not {has}:",
                f"                __ps_svc_respond(self, 422, {missing!r}, __ps_headers)",
                "                return",
            ]
            if qtype == "str":
                lines.append(f"            {var}: str = {raw}")
            else:
                lines += [
                    "            try:",
                    f"                {var}: {qtype} = {qtype}({raw})",
                    "            except ValueError:",
                    f"                __ps_svc_respond(self, 422, {bad!r}, __ps_headers)",
                    "                return",
                ]
        call_args.append(f"{qname}={var}")
    fname0: str = tacc(handler, "name")  # type: ignore[assignment]
    sfx = "_" + fname0
    if tacc(handler, "body") is not None:
        body = tacc(handler, "body")
    if body is not None:
        bname: str = tacc(body, "name")  # type: ignore[union-attr]
        btype: str = tacc(body, "type")  # type: ignore[assignment]
        lines += [
            f'            __ps_length_raw{sfx} = self.headers.get("Content-Length")',
            f"            if __ps_length_raw{sfx} is None:",
            '                __ps_svc_respond(self, 400, \'{"error":"missing content length"}\', __ps_headers)',
            "                return",
            f"            __ps_raw{sfx} = self.rfile.read(int(__ps_length_raw{sfx}))",
        ]
        # The raw-body escape hatch: a bytes-typed body param receives the
        # request body unparsed for what the extraction seam does not cover -
        # non-JSON payloads, custom validation, manual parsing.
        if btype == "bytes":
            lines.append(f"            __ps_body{sfx}: bytes = __ps_raw{sfx}")
        else:
            lines += [
                "            try:",
                f"                __ps_body{sfx} = parse({btype}, __ps_raw{sfx}.decode())",
                "            except ValueError as __ps_exc:",
                "                __ps_svc_respond(",
                "                    self, 422,",
                '                    \'{"error":"validation failed","detail":"\' + str(__ps_exc) + \'"}\',',
                "                    __ps_headers,",
                "                )",
                "                return",
            ]
        call_args.append(f"{bname}=__ps_body{sfx}")
    ret: str = tacc(handler, "return")  # type: ignore[assignment]
    fname: str = tacc(handler, "name")  # type: ignore[assignment]
    status = tget(route, "status", 200)
    args_text = ", ".join(call_args)
    if ret == "str":
        lines += [
            f"            __ps_result{sfx}: str = {fname}({args_text})",
            f"            __ps_svc_respond(self, {status}, __ps_result{sfx}, __ps_headers)",
        ]
    else:
        lines += [
            f"            __ps_result_m{sfx}: {ret} = {fname}({args_text})",
            f"            __ps_svc_respond(self, {status}, dump(__ps_result_m{sfx}), __ps_headers)",
        ]
    lines.append("            return")
    return lines


def _generate(routes: list[dict[str, object]], host: str, port: int, hooks: list[str] | None = None) -> str:
    """The desugared service source. Everything generated is ordinary
    lowered-subset Python; the runtime behaviors ride the verified lanes."""
    methods = sorted({tacc(route, "method") for route in routes})  # type: ignore[type-var]
    needs_query = any(
        tacc(param, "kind") == "query"
        for route in routes
        for param in tacc(tacc(route, "handler"), "params")  # type: ignore[index,union-attr]
    )
    out: list[str] = [
        "import json",
        "from pyscriptc import parse, dump",
        "import urllib.parse" if needs_query else "",
        "from http.server import BaseHTTPRequestHandler, HTTPServer",
        "",
        "",
        "def __ps_svc_respond(",
        '    __ps_handler: "__ps_svc_Handler",',
        "    __ps_status: int,",
        "    __ps_text: str,",
        "    __ps_extra: dict[str, str],",
        ") -> None:",
        "    __ps_handler.send_response(__ps_status)",
        '    __ps_handler.send_header("Content-Type", "application/json")',
        "    for __ps_hk in __ps_extra:",
        "        __ps_handler.send_header(__ps_hk, __ps_extra[__ps_hk])",
        "    __ps_handler.end_headers()",
        "    __ps_handler.wfile.write(__ps_text.encode())",
        "",
        "",
        "class __ps_svc_Handler(BaseHTTPRequestHandler):",
        "    def log_message(self, format: str, *args: object) -> None:",
        "        pass",
        "",
    ]
    hooks = hooks or []
    for method in methods:
        out.append(f"    def do_{method}(self) -> None:")
        out.append('        __ps_qparts: list[str] = self.path.split("?")')
        out.append('        __ps_parts: list[str] = __ps_qparts[0].split("/")')
        # The middleware hooks weave ahead of routing in registration order:
        # a before-hook's zero continues the chain and any other int answers
        # the request there; a header hook contributes its response headers
        # whatever the answer turns out to be.
        out.append("        __ps_headers: dict[str, str] = {}")
        for hook in hooks:
            hname = tacc(hook, "name") if isinstance(hook, dict) else hook
            hkind = tacc(hook, "kind") if isinstance(hook, dict) else "before"
            if hkind == "before":
                out.append(f'        __ps_hook_{hname}: int = {hname}("{method}", __ps_qparts[0])')
                out.append(f"        if __ps_hook_{hname} != 0:")
                out.append(
                    f"""            __ps_svc_respond(self, __ps_hook_{hname}, '{{"error":"rejected"}}', __ps_headers)"""
                )
                out.append("            return")
            else:
                out.append(f'        __ps_hh_{hname}: dict[str, str] = {hname}("{method}", __ps_qparts[0])')
                out.append(f"        for __ps_hk in __ps_hh_{hname}:")
                out.append(f"            __ps_headers[__ps_hk] = __ps_hh_{hname}[__ps_hk]")
        for route in routes:
            if tacc(route, "method") == method:
                out.extend(_gen_route_check(route))
        out.append('        __ps_svc_respond(self, 404, \'{"error":"not found"}\', __ps_headers)')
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


def _app_instances(tree: ast.Module, app_names: set[str]) -> tuple[dict[str, ast.stmt], list[ast.stmt]]:
    """The `x = App()` module assignments: instance name to its statement,
    plus the statements to drop from the rewritten tree."""
    instances: dict[str, ast.stmt] = {}
    drop: list[ast.stmt] = []
    for stmt in tree.body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
            and isinstance(stmt.value, ast.Call)
            and isinstance(stmt.value.func, ast.Name)
            and stmt.value.func.id in app_names
            and not stmt.value.args
            and not stmt.value.keywords
        ):
            instances[stmt.targets[0].id] = stmt
            drop.append(stmt)
    return instances, drop


def _decorator_routes(
    tree: ast.Module, instances: dict[str, ast.stmt], filename: str
) -> tuple[list[dict[str, object]], dict[str, list[ast.expr]]]:
    """The routes the `@app.verb(path, status_code=...)` decorators declare,
    in source order.

    Returns the route entries as (method, path, handler name, status) plus,
    per function name, the decorator nodes to strip. The spelling is
    FastAPI's own, read syntactically: the compiler composes the dispatch
    statically and the decorator never exists at runtime.
    """
    routes: list[dict[str, object]] = []
    strip: dict[str, list[ast.expr]] = {}
    for stmt in tree.body:
        if not isinstance(stmt, ast.FunctionDef):
            continue
        for dec in stmt.decorator_list:
            if not (
                isinstance(dec, ast.Call)
                and isinstance(dec.func, ast.Attribute)
                and isinstance(dec.func.value, ast.Name)
                and dec.func.value.id in instances
            ):
                continue
            method = dec.func.attr.upper()
            if method not in _METHODS:
                _fail(dec, "PS2003", f"serve method {method} is not one of {sorted(_METHODS)}", filename)
            if len(dec.args) != 1 or not (isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str)):
                _fail(dec, "PS2003", f"serve @{dec.func.attr} takes the path as one str constant", filename)
            status = 200
            for keyword in dec.keywords:
                if keyword.arg == "status_code":
                    if not (
                        isinstance(keyword.value, ast.Constant)
                        and isinstance(keyword.value.value, int)
                        and not isinstance(keyword.value.value, bool)
                    ):
                        _fail(keyword.value, "PS2003", "serve status_code is an int constant", filename)
                    status = keyword.value.value
                else:
                    _fail(dec, "PS2003", f"serve @{dec.func.attr} keyword {keyword.arg} is not lowered", filename)
            path = dec.args[0].value
            assert isinstance(path, str)
            segments = _segments(path, dec, filename)
            info = _handler_info(stmt, segments, method, dec, filename)
            routes.append({"method": method, "path": path, "segments": segments, "handler": info, "status": status})
            strip.setdefault(stmt.name, []).append(dec)
    return routes, strip


def _use_hooks(
    tree: ast.Module, instances: dict[str, ast.stmt], filename: str
) -> tuple[list[dict[str, str]], list[ast.stmt]]:
    """The `app.use(fn)` middleware registrations, in source order.

    A hook is a module-level function `(method: str, path: str) -> int`
    the compiler weaves into the generated dispatch ahead of routing: the
    zero return continues the chain, any other int is the response status
    and the request is answered there - the middleware contract is user
    code with a fixed signature, since parity with the incumbent middleware
    corpus is unreachable by design (issue #1676).
    """
    functions = {stmt.name: stmt for stmt in tree.body if isinstance(stmt, ast.FunctionDef)}
    hooks: list[str] = []
    drop: list[ast.stmt] = []
    for stmt in tree.body:
        if not (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Call)
            and isinstance(stmt.value.func, ast.Attribute)
            and stmt.value.func.attr == "use"
            and isinstance(stmt.value.func.value, ast.Name)
            and stmt.value.func.value.id in instances
        ):
            continue
        call = stmt.value
        if len(call.args) != 1 or not isinstance(call.args[0], ast.Name):
            _fail(call, "PS2003", "app.use takes the hook as one direct function reference", filename)
        fn = functions.get(call.args[0].id)
        if fn is None:
            _fail(call.args[0], "PS2003", f"serve hook {call.args[0].id} is not a module-level function", filename)
        assert fn is not None
        args = list(fn.args.args)
        returns = _annotation_name(fn.returns)
        if returns is None and isinstance(fn.returns, ast.Subscript):
            # dict[str, str] spells as a subscript; the header contract.
            returns = _annotation_name(fn.returns.value) if isinstance(fn.returns, ast.Subscript) else returns
        is_before = (
            len(args) == 2
            and _annotation_name(args[0].annotation) == "str"
            and _annotation_name(args[1].annotation) == "str"
            and returns == "int"
        )
        is_header = (
            len(args) == 2
            and _annotation_name(args[0].annotation) == "str"
            and _annotation_name(args[1].annotation) == "str"
            and isinstance(fn.returns, ast.Subscript)
            and _annotation_name(fn.returns.value) == "dict"
        )
        if not (is_before or is_header):
            _fail(
                fn,
                "PS2003",
                (
                    f"serve hook {fn.name} signature is (method: str, path: str) -> int "
                    "for a before-hook or -> dict[str, str] for a header hook"
                ),
                filename,
            )
        hooks.append({"name": fn.name, "kind": "before" if is_before else "header"})
        drop.append(stmt)
    return hooks, drop


def _strip_decorators(tree: ast.Module, strip: dict[str, list[ast.expr]], filename: str) -> None:
    """Remove the service decorators from their functions: the composition
    consumed them at compile time, and leaving one would lower a runtime
    call to a method that does not exist."""
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef) and stmt.name in strip:
            drop = strip[stmt.name]
            stmt.decorator_list = [dec for dec in stmt.decorator_list if dec not in drop]


def rewrite_serve(tree: ast.Module, filename: str) -> ast.Module:
    """The serve() desugar: rewrite every compile-time route composition in
    the module tree into the generated service. No serve spelling, no work.

    Two spellings compose the same table: the explicit `serve(routes)` list
    of triples, and the FastAPI decorator spelling - `app = App()` plus
    `@app.get("/users/{id}")` on the handlers, closed by `serve(app)`. The
    decorators are read syntactically and stripped: they never exist at
    runtime, the composition is static either way.
    """
    names, app_names, drop_imports = _serve_names(tree)
    names.discard("")
    app_names.discard("")
    instances, drop_apps = _app_instances(tree, app_names)
    dec_routes, strip = _decorator_routes(tree, instances, filename)
    hooks, drop_uses = _use_hooks(tree, instances, filename)
    if not names and not instances:
        return tree
    if not names and instances:
        raise Fence(
            "PS2002",
            ("the service App is created but serve is never called at module level (issue #1676)"),
            span_of(drop_imports[0], filename),
            None,
        )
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
    drop_assign: ast.stmt | None = None
    routes: list[dict[str, object]] = []
    if node.args and isinstance(node.args[0], ast.Name) and node.args[0].id in instances:
        # serve(app): the decorator spelling's close. The routes are the
        # ones the decorators declared, in source order.
        routes = dec_routes
        if not routes:
            raise Fence(
                "PS2002",
                f"serve({node.args[0].id}) composes no routes: no @app.<verb> decorator was found (issue #1676)",
                span_of(node, filename),
                None,
            )
        _strip_decorators(tree, strip, filename)
    else:
        if dec_routes:
            raise Fence(
                "PS2002",
                (
                    "the service composes one way per program: either the route table or the decorators, "
                    "not both (issue #1676)"
                ),
                span_of(node, filename),
                None,
            )
        if hooks:
            raise Fence(
                "PS2002",
                "app.use hooks belong to the decorator spelling: the table composes without them (issue #1676)",
                span_of(node, filename),
                None,
            )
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
    source = _generate(routes, host, port, hooks)
    generated = ast.parse(source)
    body: list[ast.stmt] = []
    for stmt in tree.body:
        if stmt in drop_imports or stmt is drop_assign or stmt in drop_apps or stmt in drop_uses:
            continue
        if stmt is call_stmt:
            body.extend(generated.body)
            continue
        body.append(stmt)
    tree.body = body
    return tree
