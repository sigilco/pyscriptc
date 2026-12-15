"""jinjaot.codegen: the ahead-of-time template compiler.

The architecture the outreach doc scoped: jinja2's own parser runs at
BUILD time (a pure CPython-side tool dependency, never shipped), the AST
lowers to ordinary compile-native Python - string accumulation over typed
context dataclasses - and the generated module compiles under pyscriptc
unchanged while also running on CPython for debugging. Template
inheritance resolves statically at codegen: the block overrides merge
into one flat function per leaf template, so no runtime template loader
exists at all.

The divergence contract (documented in VERDICT.md): context is TYPED -
the consumer declares dataclass shapes, missing attributes are compile
errors rather than jinja2's silent Undefined, and autoescape is always
on for the `|e` filter with raw interpolation the explicit choice.
"""

from __future__ import annotations

import jinja2
import jinja2.nodes as nodes


class Unsupported(Exception):
    pass


def _expr(node: nodes.Node, ctx: Gen) -> str:
    if isinstance(node, nodes.Const):
        if isinstance(node.value, str):
            return repr(node.value)
        if node.value is None:
            return '""'
        if isinstance(node.value, bool):
            return "True" if node.value else "False"
        return repr(node.value)
    if isinstance(node, nodes.Name):
        return node.name if node.name in ctx.locals else "ctx." + node.name
    if isinstance(node, nodes.Getattr):
        return _expr(node.node, ctx) + "." + node.attr
    if isinstance(node, nodes.Getitem):
        arg = _expr(node.arg, ctx)
        return _expr(node.node, ctx) + "[" + arg + "]"
    if isinstance(node, nodes.Filter):
        return _filter(node, ctx)
    if isinstance(node, nodes.Compare):
        ops = []
        for op in node.ops:
            ops.append(_cmpop(op.ops[0]) + " " + _expr(op.expr, ctx))
        return _expr(node.expr, ctx) + " " + ops[0] if len(ops) == 1 else " ".join([_expr(node.expr, ctx)] + ops)
    if isinstance(node, nodes.Operand):
        return _expr(node.expr, ctx)
    if isinstance(node, nodes.And):
        return "(" + _expr(node.left, ctx) + " and " + _expr(node.right, ctx) + ")"
    if isinstance(node, nodes.Or):
        return "(" + _expr(node.left, ctx) + " or " + _expr(node.right, ctx) + ")"
    if isinstance(node, nodes.Not):
        return "(not " + _expr(node.node, ctx) + ")"
    if isinstance(node, nodes.Add):
        return "(" + _expr(node.left, ctx) + " + " + _expr(node.right, ctx) + ")"
    if isinstance(node, nodes.Sub):
        return "(" + _expr(node.left, ctx) + " - " + _expr(node.right, ctx) + ")"
    if isinstance(node, nodes.Mul):
        return "(" + _expr(node.left, ctx) + " * " + _expr(node.right, ctx) + ")"
    if isinstance(node, nodes.Div):
        return "(" + _expr(node.left, ctx) + " / " + _expr(node.right, ctx) + ")"
    if isinstance(node, nodes.Mod):
        return "(" + _expr(node.left, ctx) + " % " + _expr(node.right, ctx) + ")"
    if isinstance(node, nodes.Neg):
        return "(-" + _expr(node.node, ctx) + ")"
    if isinstance(node, nodes.List):
        return "[" + ", ".join(_expr(item, ctx) for item in node.items) + "]"
    if isinstance(node, nodes.Tuple):
        return "[" + ", ".join(_expr(item, ctx) for item in node.items) + "]"
    if isinstance(node, nodes.Slice):
        start = _expr(node.start, ctx) if node.start is not None else ""
        stop = _expr(node.stop, ctx) if node.stop is not None else ""
        return start + ":" + stop
    if isinstance(node, nodes.Call):
        raise Unsupported("call nodes (macros/helpers) are v1.1 - inline the value or use a filter")
    if isinstance(node, nodes.Test):
        raise Unsupported("tests (is defined etc) are v1.1")
    if isinstance(node, nodes.CondExpr):
        return "(" + _expr(node.expr1, ctx) + " if " + _expr(node.test, ctx) + " else " + _expr(node.expr2, ctx) + ")"
    raise Unsupported(f"expression node {type(node).__name__} is outside v1")


def _cmpop(op: str) -> str:
    table = {
        "eq": "==",
        "ne": "!=",
        "lt": "<",
        "lteq": "<=",
        "gt": ">",
        "gteq": ">=",
        "in": "in",
        "notin": "not in",
    }
    if op not in table:
        raise Unsupported(f"comparison {op} is outside v1")
    return table[op]


def _filter(node: nodes.Filter, ctx: Gen) -> str:
    inner = _expr(node.node, ctx)
    name = node.name
    if name in ("e", "escape"):
        return "escape(str(" + inner + "))"
    if name == "upper":
        return "str(" + inner + ").upper()"
    if name == "lower":
        return "str(" + inner + ").lower()"
    if name == "capitalize":
        return "str(" + inner + ").capitalize()"
    if name == "trim":
        return "str(" + inner + ").strip()"
    if name == "striptags":
        return "striptags(str(" + inner + "))"
    if name == "join":
        sep = _expr(node.args[0], ctx) if node.args else '""'
        return "join_strings(" + inner + ", " + sep + ")"
    if name in ("length", "count"):
        return "len(" + inner + ")"
    if name in ("d", "default"):
        if node.args:
            return "(" + inner + " if " + inner + " else " + _expr(node.args[0], ctx) + ")"
        return inner
    if name == "reverse":
        return "list(reversed(" + inner + "))"
    if name == "sort":
        return "sorted(" + inner + ")"
    if name == "first":
        return inner + "[0]"
    if name == "last":
        return inner + "[len(" + inner + ") - 1]"
    if name == "string":
        return "str(" + inner + ")"
    if name == "int":
        return "int(" + inner + ")"
    if name == "abs":
        return "abs(" + inner + ")"
    if name == "urlencode":
        return "quote(str(" + inner + '), safe="")'
    raise Unsupported(f"filter {name} is outside v1")


class Gen:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.depth = 0
        self.top_level = True
        self.var_counter = 0
        self.locals: set[str] = set()

    def emit(self, line: str) -> None:
        self.lines.append("    " * self.depth + line)


def _stmt_list(body: list, gen: Gen) -> None:
    for node in body:
        _stmt(node, gen)


def _stmt(node: nodes.Node, gen: Gen) -> None:
    if isinstance(node, nodes.TemplateData):
        if node.data:
            gen.emit("out += " + repr(node.data))
        return
    if isinstance(node, nodes.Output):
        for item in node.nodes:
            _output_expr(item, gen)
        return
    if isinstance(node, nodes.If):
        gen.emit("if " + _expr(node.test, gen) + ":")
        gen.depth += 1
        _stmt_list(node.body, gen)
        gen.depth -= 1
        if node.elif_:
            for elif_node in node.elif_:
                gen.emit("elif " + _expr(elif_node.test, gen) + ":")
                gen.depth += 1
                _stmt_list(elif_node.body, gen)
                gen.depth -= 1
        if node.else_:
            gen.emit("else:")
            gen.depth += 1
            _stmt_list(node.else_, gen)
            gen.depth -= 1
        return
    if isinstance(node, nodes.For):
        target = node.target.name if isinstance(node.target, nodes.Name) else None
        if target is None:
            raise Unsupported("tuple unpacking in for targets is v1.1")
        iter_src = _expr(node.iter, gen)
        gen.emit("for " + target + " in " + iter_src + ":")
        gen.depth += 1
        gen.locals.add(target)
        _stmt_list(node.body, gen)
        gen.depth -= 1
        return
    if isinstance(node, nodes.Assign):
        if isinstance(node.target, nodes.Name):
            gen.locals.add(node.target.name)
            gen.emit(node.target.name + " = " + _expr(node.node, gen))
            return
        raise Unsupported("non-name assignment targets are outside v1")
    if isinstance(node, nodes.Block):
        # the merged inheritance tree keeps Block wrappers around content
        # already substituted; the block is transparent after the merge
        _stmt_list(list(node.body), gen)
        return
    raise Unsupported(f"statement node {type(node).__name__} is outside v1")


def _output_expr(node: nodes.Node, gen: Gen) -> None:
    """The interpolation: jinja2 stringifies everything; autoescape is the
    consumer's explicit filter in v1 (raw by default, escape with |e)."""
    if isinstance(node, nodes.TemplateData):
        if node.data:
            gen.emit("out += " + repr(node.data))
        return
    if isinstance(node, nodes.Filter):
        # string-returning filters dominate, but len/int-shaped ones exist;
        # the str() wrap is exactly what jinja2's output coercion does
        gen.emit("out += str(" + _expr(node, gen) + ")")
        return
    gen.emit("out += str(" + _expr(node, gen) + ")")


def compile_template(source: str, fn_name: str, env: jinja2.Environment | None = None) -> str:
    """One template source to one render function body (the lines, indented
    at depth 1 inside `def fn_name(ctx)`). Inheritance must already be
    resolved - see compile_package for the static block merging."""
    env = env or jinja2.Environment()
    tree = env.parse(source)
    gen = Gen()
    gen.top_level = True
    gen.depth = 1
    gen.emit('out = ""')
    _stmt_list(list(tree.body), gen)
    gen.emit("return out")
    return "\n".join(gen.lines) + "\n"


def resolve_inheritance(source: str, loader, env: jinja2.Environment | None = None) -> str:
    """Statically flatten `{% extends %}` chains into one template source.

    jinja2's inheritance is a runtime overlay: the child renders the parent
    with its own blocks substituted. At AOT time the same merge is pure
    text surgery over the parsed trees - the parent's TemplateData and
    statement flow survive, each overridden block's content swaps in, and
    the recursion walks up the chain. `{{ super() }}` is outside v1 (the
    override REPLACES, the merge that would need two render passes).
    """
    env = env or jinja2.Environment()
    tree = env.parse(source)
    extends = None
    blocks: dict[str, nodes.Block] = {}
    for node in tree.body:
        if isinstance(node, nodes.Extends):
            extends = node
        elif isinstance(node, nodes.Block):
            blocks[node.name] = node
    if extends is None:
        return source
    if not isinstance(extends.template, nodes.Const):
        raise Unsupported("extends with a non-constant template name is outside v1")
    parent_source = loader(extends.template.value)
    parent_flat = resolve_inheritance(parent_source, loader, env)
    parent_tree = env.parse(parent_flat)

    def merge(node_list: list) -> None:
        for node in node_list:
            if isinstance(node, nodes.Block) and node.name in blocks:
                override = blocks[node.name]
                node.body = list(override.body)
            elif isinstance(node, (nodes.If, nodes.For)):
                merge(list(node.body))
                if isinstance(node, nodes.If):
                    for elif_node in node.elif_ or []:
                        merge(list(elif_node.body))
                    if node.else_:
                        merge(list(node.else_))

    merge(list(parent_tree.body))
    # Serialize the merged tree back to template source is NOT what happens
    # here: compile_template consumes trees directly in the package driver.
    # For the single-tree spelling we re-render through the tree serializer.
    return unparse(parent_tree)


def unparse(tree: nodes.Template) -> str:
    """A template tree back to source text. Only the v1 node set round-trips;
    this exists so inheritance flattening composes with single-source
    compile_template. The whitespace is exact because TemplateData carries
    the original bytes."""
    out = []
    for node in tree.body:
        out.append(_unparse_stmt(node))
    return "".join(out)


def _unparse_stmt(node: nodes.Node) -> str:
    if isinstance(node, nodes.TemplateData):
        return node.data
    if isinstance(node, nodes.Output):
        return "{{ " + " ".join(_unparse_expr(item) for item in node.nodes) + " }}"
    if isinstance(node, nodes.If):
        parts = ["{% if " + _unparse_expr(node.test) + " %}"]
        parts += [_unparse_stmt(item) for item in node.body]
        for elif_node in node.elif_ or []:
            parts.append("{% elif " + _unparse_expr(elif_node.test) + " %}")
            parts += [_unparse_stmt(item) for item in elif_node.body]
        if node.else_:
            parts.append("{% else %}")
            parts += [_unparse_stmt(item) for item in node.else_]
        parts.append("{% endif %}")
        return "".join(parts)
    if isinstance(node, nodes.For):
        parts = ["{% for " + node.target.name + " in " + _unparse_expr(node.iter) + " %}"]
        parts += [_unparse_stmt(item) for item in node.body]
        parts.append("{% endfor %}")
        return "".join(parts)
    if isinstance(node, nodes.Block):
        return "".join(_unparse_stmt(item) for item in node.body)
    raise Unsupported(f"cannot unparse {type(node).__name__}")


def _unparse_expr(node: nodes.Node) -> str:
    if isinstance(node, nodes.Const):
        return repr(node.value)
    if isinstance(node, nodes.Name):
        return node.name
    if isinstance(node, nodes.Getattr):
        return _unparse_expr(node.node) + "." + node.attr
    if isinstance(node, nodes.Filter):
        inner = _unparse_expr(node.node) + "|" + node.name
        if node.args:
            inner += "(" + ", ".join(_unparse_expr(a) for a in node.args) + ")"
        return inner
    if isinstance(node, nodes.Compare):
        ops = node.ops
        s = _unparse_expr(node.expr)
        for op in ops:
            s += " " + op.ops[0] + " " + _unparse_expr(op.expr)
        return s
    if isinstance(node, nodes.Operand):
        return _unparse_expr(node.expr)
    raise Unsupported(f"cannot unparse expr {type(node).__name__}")


def compile_tree(tree: nodes.Template, fn_name: str) -> str:
    """compile_template over an already-merged tree - the inheritance path
    skips the unparse round trip entirely."""
    gen = Gen()
    gen.top_level = True
    gen.depth = 1
    gen.emit('out = ""')
    _stmt_list(list(tree.body), gen)
    gen.emit("return out")
    return "\n".join(gen.lines) + "\n"


def compile_flattened(source: str, loader, fn_name: str, env: jinja2.Environment | None = None) -> str:
    """The one-call spelling: flatten inheritance statically, compile the
    merged tree. loader answers template source by name."""
    env = env or jinja2.Environment()
    tree = env.parse(source)
    extends = None
    blocks: dict[str, nodes.Block] = {}
    for node in tree.body:
        if isinstance(node, nodes.Extends):
            extends = node
        elif isinstance(node, nodes.Block):
            blocks[node.name] = node
    if extends is not None:
        if not isinstance(extends.template, nodes.Const):
            raise Unsupported("extends with a non-constant template name is outside v1")
        parent_source = loader(extends.template.value)
        parent_tree = env.parse(parent_source)
        merged = _merge_into(parent_tree, blocks, env, loader)
        return compile_tree(merged, fn_name)
    return compile_tree(tree, fn_name)


def _merge_into(parent_tree: nodes.Template, blocks: dict, env: jinja2.Environment, loader) -> nodes.Template:
    # the parent may itself extend - resolve recursively first
    for node in parent_tree.body:
        if isinstance(node, nodes.Extends):
            if not isinstance(node.node, nodes.Const):
                raise Unsupported("extends with a non-constant template name is outside v1")
            parent_blocks = {}
            for b in parent_tree.body:
                if isinstance(b, nodes.Block):
                    parent_blocks[b.name] = b
            grand = env.parse(loader(node.template.value))
            merged_parent = _merge_into(grand, parent_blocks, env, loader)
            parent_tree = merged_parent
            break

    def merge(node_list: list) -> None:
        for node in node_list:
            if isinstance(node, nodes.Block) and node.name in blocks:
                override = blocks[node.name]
                node.body = list(override.body)
            elif isinstance(node, (nodes.If, nodes.For)):
                merge(list(node.body))
                if isinstance(node, nodes.If):
                    for elif_node in node.elif_ or []:
                        merge(list(elif_node.body))
                    if node.else_:
                        merge(list(node.else_))

    merge(list(parent_tree.body))
    return parent_tree
