"""The statically-applied class-decorator fold (issue #1774).

A user class decorator whose only observable effect is registration into
module tables does not need decorator application at runtime — there is no
runtime class object to apply it to (divergence 119), so the wrap erases
today and the registration silently never happens (PS3099). When the
decorator body is compile-time evaluatable, the fold executes it at
compile time instead and splices its table mutations as ordinary
module-init statements right after the class — program order preserved,
so the bytes the program prints match CPython's exactly.

The token surface needs no runtime representation: `cls.__name__` and
`cls.__qualname__` are compile-time constants at the fold site (the class
being created is known), so the rewrite substitutes them directly and the
rewritten body is ordinary subset Python — the executor consumes it
through the ordinary lowering, and the v1 slice never synthesizes a
ClassToken at all.

The v1 shape is deliberately narrow; anything outside it keeps the
ordinary erasure, never a worse outcome:

- exactly one decorator, a bare name resolving to a module-level function
  in the same module, taking exactly one parameter
- every use of the parameter is a `__name__`/`__qualname__` attribute
  read or the bare `return cls` — and every return is a bare `return cls`
  (a decorator returning anything else rebinds the class name, which the
  erase-and-keep semantics cannot reproduce)
- the body's only global effects are subscript writes into module tables
  annotated `dict[K, V]` with constant initializers; reads of mutable
  globals refuse because the compile-time table state cannot know the
  runtime mutations preceding the class in program order
- keys and values materialize as constants matching the declared table
  types — a mismatch would fence the splice at lowering, which is worse
  than the erasure, so the fold refuses first
"""

from __future__ import annotations

import ast
import copy
from typing import Any

from pyscriptc.ctfe import MISSING, evaluate_ast, execute_function
from pyscriptc.tacc import tacc, tget, thas, tset

_SCALAR_TYPES = {"str": str, "int": int, "float": float, "bool": bool}


def _constant_container(node: ast.expr) -> Any:
    """The constant value of a module table initializer, or MISSING.

    The scalar algebra (`evaluate_ast`) answers the leaves; the displays
    are a structural read here — every leaf must fold or the whole
    initializer is not a compile-time constant.
    """
    if isinstance(node, ast.Dict):
        pairs = {}
        for key_node, val_node in zip(node.keys, node.values, strict=True):
            if key_node is None:
                return MISSING
            key = _constant_container(key_node)
            val = _constant_container(val_node)
            if key is MISSING or val is MISSING:
                return MISSING
            tset(pairs, key, val)
        return pairs
    if isinstance(node, ast.List):
        elems = [_constant_container(elt) for elt in node.elts]
        if any(elt is MISSING for elt in elems):
            return MISSING
        return elems
    if isinstance(node, ast.Tuple):
        elems = [_constant_container(elt) for elt in node.elts]
        if any(elt is MISSING for elt in elems):
            return MISSING
        return tuple(elems)
    return evaluate_ast(node)


def _annotation_shape(node: ast.expr) -> Any:
    """The type shape of a `dict[K, V]` annotation as nested type names.

    Answers a tuple `(key_shape, value_shape)` of str/int/float/bool or
    nested ("list", shape)/("dict", ks, vs)/("tuple", [shapes]) tuples —
    or None when the annotation is not one the fold can check against.
    """
    shape = _type_shape(node)
    if isinstance(shape, tuple) and len(shape) == 3 and shape[0] == "dict":
        return shape[1], shape[2]
    return None


def _type_shape(node: ast.expr) -> Any:
    if isinstance(node, ast.Name) and node.id in _SCALAR_TYPES:
        return node.id
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        if node.value.id == "dict" and isinstance(node.slice, ast.Tuple) and len(node.slice.elts) == 2:
            key = _type_shape(node.slice.elts[0])
            val = _type_shape(node.slice.elts[1])
            if key is not None and val is not None:
                return ("dict", key, val)
        if node.value.id == "list":
            elem = _type_shape(node.slice)
            if elem is not None:
                return ("list", elem)
    return None


def _value_matches(value: Any, shape: Any) -> bool:
    """A materialized value checked against a type shape — host-type exact,
    with the bool/int distinction CPython's type() keeps."""
    if isinstance(shape, str):
        typ = _SCALAR_TYPES[shape]
        if typ is int and isinstance(value, bool):
            return False
        if typ is float and isinstance(value, bool):
            return False
        if typ is not float:
            return type(value) is typ
        # int values promote into float slots exactly like the subset's
        # numeric tower does at runtime.
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if shape[0] == "list":
        return isinstance(value, list) and all(_value_matches(item, shape[1]) for item in value)
    if shape[0] == "dict":
        return isinstance(value, dict) and all(
            _value_matches(key, shape[1]) and _value_matches(val, shape[2]) for key, val in value.items()
        )
    return False


def _materialize_ast(value: Any) -> ast.expr | None:
    """The AST spelling of a materialized constant — scalars and nested
    containers of scalars. None when the value has no literal spelling."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return ast.Constant(value=value)
    if isinstance(value, list):
        elts = [_materialize_ast(item) for item in value]
        if any(elt is None for elt in elts):
            return None
        return ast.List(elts=elts, ctx=ast.Load())
    if isinstance(value, tuple):
        elts = [_materialize_ast(item) for item in value]
        if any(elt is None for elt in elts):
            return None
        return ast.Tuple(elts=elts, ctx=ast.Load())
    if isinstance(value, dict):
        keys = [_materialize_ast(key) for key in value]
        vals = [_materialize_ast(val) for val in value.values()]
        if any(key is None for key in keys) or any(val is None for val in vals):
            return None
        return ast.Dict(keys=keys, values=vals)
    return None


class _ClsUseScanner(ast.NodeVisitor):
    """Collect every use of the class parameter inside the decorator body.

    The allowed positions are exactly two: the owner of a `__name__` or
    `__qualname__` attribute read, and the bare `return cls`. Anything
    else — the class as a value, an alias, a call argument — is a use the
    constant substitution cannot cover, so the fold refuses.
    """

    def __init__(self, param: str) -> None:
        self.param = param
        self.bad = False
        self.returns_identity = True
        self.has_return = False

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == self.param and isinstance(node.ctx, ast.Load):
            self.bad = True
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (
            isinstance(node.value, ast.Name)
            and node.value.id == self.param
            and node.attr in {"__name__", "__qualname__"}
        ):
            # The attribute read is an allowed use: do not descend into the
            # owner name (it would count as a bare read).
            return
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> None:
        self.has_return = True
        if not (isinstance(node.value, ast.Name) and node.value.id == self.param):
            self.returns_identity = False
        # The bare `return cls` name is an allowed use.
        if isinstance(node.value, ast.Name) and node.value.id == self.param:
            return
        self.generic_visit(node)


class _Rewrite(ast.NodeTransformer):
    """Substitute the token surface with the compile-time constants."""

    def __init__(self, param: str, name: str, qualname: str) -> None:
        self.param = param
        self.cls_name = name
        self.cls_qualname = qualname

    def visit_Attribute(self, node: ast.Attribute) -> ast.expr:
        self.generic_visit(node)
        if isinstance(node.value, ast.Name) and node.value.id == self.param:
            if node.attr == "__name__":
                return ast.copy_location(ast.Constant(value=self.cls_name), node)
            if node.attr == "__qualname__":
                return ast.copy_location(ast.Constant(value=self.cls_qualname), node)
        return node

    def visit_Return(self, node: ast.Return) -> ast.Return:
        if isinstance(node.value, ast.Name) and node.value.id == self.param:
            return ast.copy_location(ast.Return(value=ast.Constant(value=None)), node)
        return node


def _write_targets_only(fn: ast.FunctionDef, tables: set[str]) -> bool:
    """Every use of a seeded table name is the container of a subscript in
    an ordinary assignment's target position — the write-only shape that
    keeps the fold sound against runtime table state it cannot see."""
    parents: dict[int, ast.AST] = {}
    for node in ast.walk(fn):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
    for node in ast.walk(fn):
        if not isinstance(node, ast.Name) or node.id not in tables:
            continue
        parent = parents.get(id(node))
        if not (isinstance(parent, ast.Subscript) and parent.value is node):
            return False
        grand = parents.get(id(parent))
        # The subscript must be a Store target of a plain Assign.
        if not (isinstance(grand, ast.Assign) and parent in grand.targets):
            return False
    return True


def _foldable_function(fn: ast.FunctionDef) -> str | None:
    """The class parameter's name when the decorator body is in the v1
    shape — single parameter, no global/nonlocal, no del."""
    if len(fn.args.args) != 1 or fn.args.kwarg or fn.args.vararg or fn.args.kwonlyargs:
        return None
    param = fn.args.args[0].arg
    for node in ast.walk(fn):
        if isinstance(node, (ast.Global, ast.Nonlocal, ast.Delete)):
            return None
    return param


class _OwnerReadScanner(ast.NodeVisitor):
    """Whether a `__set_name__` body reads its owner parameter — the v1
    fold refuses those, since the compile-time owner datum (a token) and
    the runtime owner spelling (the class-id int, divergence 119) are
    different values and a body that observes it could diverge."""

    def __init__(self, param: str) -> None:
        self.param = param
        self.reads = False

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == self.param and isinstance(node.ctx, ast.Load):
            self.reads = True
        self.generic_visit(node)


def _fold_set_name(
    cls: ast.ClassDef,
    classes: dict[str, ast.ClassDef],
    tables: dict[str, tuple[Any, Any]],
    initializers: dict[str, ast.stmt],
    live: dict[str, dict],
) -> dict[str, dict] | None:
    """Compile-time execution of the `__set_name__` protocol for one
    class's descriptor attributes (issue #1774, phase 2).

    For each class-body attribute spelled `<attr> = Desc(args...)` where
    Desc is a module-level class defining `__set_name__`, and the whole
    chain — constructor arguments constant, `__init__` and `__set_name__`
    pure apart from writes into the module tables — executes at compile
    time, the registration effects accumulate into the live tables. The
    runtime protocol still fires (nothing is erased): the baked writes
    are idempotent re-writes of the same keys with the same values, so
    the post-init table state matches CPython exactly, while compile-time
    consumers observe the registration the erasure hid.

    The v1 shape is narrow in the same spirit as the decorator fold:
    the `__set_name__` body never reads its owner parameter (the
    compile-time owner token and the runtime class-id int are different
    values), every constructor argument is a compile-time constant, and
    the write-target scan covers both method bodies. Any deviation
    answers None and the attribute keeps its ordinary runtime lowering —
    never a worse outcome.
    """
    driver_stmts: list[ast.stmt] = []
    needed_classes: dict[str, ast.ClassDef] = {}
    n = 0
    for stmt in cls.body:
        if not (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
            and isinstance(stmt.value, ast.Call)
            and isinstance(stmt.value.func, ast.Name)
            and not stmt.value.keywords
        ):
            continue
        desc_cls = classes.get(stmt.value.func.id)
        if desc_cls is None:
            continue
        methods = {m.name: m for m in desc_cls.body if isinstance(m, ast.FunctionDef)}
        set_name = methods.get("__set_name__")
        if set_name is None or len(set_name.args.args) != 3:
            continue
        owner_param = set_name.args.args[1].arg
        scanner = _OwnerReadScanner(owner_param)
        scanner.visit(set_name)
        if scanner.reads:
            continue
        init = methods.get("__init__")
        body_fns = [set_name] + ([init] if init is not None else [])
        if any(
            any(isinstance(inner, (ast.Global, ast.Nonlocal, ast.Delete)) for inner in ast.walk(body_fn))
            for body_fn in body_fns
        ):
            continue
        if not all(_write_targets_only(body_fn, set(tables)) for body_fn in body_fns):
            continue
        const_args: list[ast.expr] = []
        evaluatable = True
        for arg in stmt.value.args:
            value = evaluate_ast(arg)
            if value is MISSING or not isinstance(value, (str, int, float, bool)) or value is None:
                evaluatable = False
                break
            const_args.append(copy.deepcopy(arg))
        if not evaluatable:
            continue
        n += 1
        inst = f"__ctfe_desc_{n}"
        attr_name = stmt.targets[0].id
        driver_stmts.append(
            ast.Assign(
                targets=[ast.Name(id=inst, ctx=ast.Store())],
                value=ast.Call(
                    func=ast.Name(id=desc_cls.name, ctx=ast.Load()),
                    args=const_args,
                    keywords=[],
                ),
            )
        )
        driver_stmts.append(
            ast.Expr(
                value=ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id=inst, ctx=ast.Load()),
                        attr="__set_name__",
                        ctx=ast.Load(),
                    ),
                    args=[ast.Constant(value=0), ast.Constant(value=attr_name)],
                    keywords=[],
                )
            )
        )
        needed_classes[desc_cls.name] = desc_cls
    if not driver_stmts:
        return None
    driver = ast.FunctionDef(
        name=f"__ctfe_setname_drive_{cls.name}",
        args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]),
        body=driver_stmts,
        decorator_list=[],
        returns=ast.Constant(value=None),
    )
    probe = ast.Module(
        body=[copy.deepcopy(initializers[name]) for name in initializers]
        + [copy.deepcopy(c) for c in needed_classes.values()]
        + [driver],
        type_ignores=[],
    )
    ast.fix_missing_locations(probe)
    try:
        probe_src = ast.unparse(probe)
    except Exception:
        return None
    try:
        from pyscriptc.lower import lower_source

        lowered = lower_source(probe_src, "<ctfe-setname>")
    except Exception:
        return None
    fns = {
        tacc(f, "name"): ([tacc(p, "name") for p in tacc(f, "params")], tacc(f, "body"))
        for f in tacc(lowered, "functions")
    }
    # The methods ride the classes table, not the functions list: flatten
    # them under the cls.Class.method mangling the lowering emits at
    # call sites, so the executor's ordinary function dispatch reaches
    # them.
    for probe_cls in tget(lowered, "classes", []):
        for method in tget(probe_cls, "methods", []):
            mangled = f"cls.{tacc(probe_cls, 'name')}.{tacc(method, 'name')}"
            fns[mangled] = ([tacc(p, "name") for p in tacc(method, "params")], tacc(method, "body"))
    if driver.name not in fns:
        return None
    globals_table: dict[str, Any] = {name: copy.deepcopy(live[name]) for name in tables}
    result = execute_function(driver.name, [], fns, globals_table)
    if result is MISSING:
        return None
    written: dict[str, dict] = {}
    for name, seeded in globals_table.items():
        if seeded == live[name]:
            continue
        _initial, shape = tables[name]
        key_shape, val_shape = shape
        for key, value in seeded.items():
            if key in live[name] and live[name][key] == value:
                continue
            if not _value_matches(key, key_shape) or not _value_matches(value, val_shape):
                return None
            if _materialize_ast(key) is None or _materialize_ast(value) is None:
                return None
        written[name] = seeded
    for name, table in written.items():
        live[name].clear()
        live[name].update(table)
    return written


def fold_class_decorators(tree: ast.Module) -> None:
    """Fold statically-applied class decorators in one module AST, in place.

    Each fold replaces the decorator with the module-init mutation
    statements the decorator body would have run, computed by compile-time
    execution. Classes outside the v1 shape keep their decorator list
    untouched — the lowering's ordinary erasure handles them.
    """
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    if not functions:
        return
    # The module's constant-initialized, annotated dict tables: the only
    # globals the fold seeds and type-checks against.
    tables: dict[str, tuple[Any, Any]] = {}
    initializers: dict[str, ast.stmt] = {}
    for node in tree.body:
        target: ast.Name | None = None
        value_node: ast.expr | None = None
        anno: ast.expr | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            target = node.target
            value_node = node.value
            anno = node.annotation
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target = node.targets[0]
            value_node = node.value
        if target is None or value_node is None or anno is None:
            continue
        shape = _annotation_shape(anno)
        if shape is None:
            continue
        initial = _constant_container(value_node)
        if initial is MISSING or not isinstance(initial, dict):
            continue
        tables[target.id] = (initial, shape)
        initializers[target.id] = node
    if not tables:
        return

    # The execution state accumulates across the module in program order:
    # one live copy per table, seeded from the initializer constants.
    live: dict[str, dict] = {name: copy.deepcopy(initial) for name, (initial, _shape) in tables.items()}
    baked: dict[str, dict] = {}
    folded_names: set[str] = set()
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            # The `__set_name__` registration fold: class-body attributes
            # whose construction is compile-time-visible execute their
            # protocol at compile time, and the registration effects bake
            # into the tables exactly the way the decorator fold's do.
            written_desc = _fold_set_name(node, classes, tables, initializers, live)
            if written_desc is not None:
                for name, table in written_desc.items():
                    baked[name] = copy.deepcopy(table)
        if not isinstance(node, ast.ClassDef) or len(node.decorator_list) != 1:
            continue
        deco = node.decorator_list[0]
        fn: ast.FunctionDef | None = None
        applied_name: str | None = None
        if isinstance(deco, ast.Name):
            fn = functions.get(deco.id)
            applied_name = deco.id
        elif isinstance(deco, ast.Call) and isinstance(deco.func, ast.Name):
            factory = functions.get(deco.func.id)
            if factory is not None:
                fn = _factory_decorator(factory, deco)
                applied_name = deco.func.id if fn is not None else None
        if fn is None or applied_name is None:
            continue
        written = _fold_one(fn, node, tables, initializers, live, functions)
        if written is None:
            continue
        node.decorator_list = []
        folded_names.add(applied_name)
        for name, table in written.items():
            tset(baked, name, copy.deepcopy(table))
    # A decorator the fold applied is compile-time-only machinery: its
    # parameter can never carry a type the subset lowers (the class object
    # is no runtime value), so the definition itself leaves the module.
    # Runtime uses of the name were never compilable either — the fence
    # they meet now is the same refusal they met before the fold existed.
    if folded_names:
        tree.body = [
            node for node in tree.body if not (isinstance(node, ast.FunctionDef) and node.name in folded_names)
        ]
    # Bake the accumulated state into the initializer displays. Within the
    # subset no observer can read the intermediate module-init states —
    # module-level mutation statements do not lower at all — so the final
    # compile-time state IS the first observable state, exactly matching
    # CPython's post-init table.
    for name, table in baked.items():
        display = _materialize_ast(table)
        if display is None:
            continue
        target_node = initializers[name]
        if isinstance(target_node, ast.AnnAssign) and target_node.value is not None:
            target_node.value = display
        elif isinstance(target_node, ast.Assign):
            target_node.value = display


class _SubstituteNames(ast.NodeTransformer):
    """Replace factory parameter reads with the call-site constants.

    The closure the factory would build at runtime has no compile-time
    representation, but the constant arguments do — substituting them
    into the inner body answers the same body the closure would have
    evaluated, which is all the fold needs.
    """

    def __init__(self, mapping: dict[str, ast.expr]) -> None:
        self.mapping = mapping

    def visit_Name(self, node: ast.Name) -> ast.expr:
        if node.id in self.mapping and isinstance(node.ctx, ast.Load):
            return ast.copy_location(copy.deepcopy(self.mapping[node.id]), node)
        return node


def _factory_shape(fn: ast.FunctionDef) -> tuple[ast.FunctionDef, list[str]] | None:
    """The inner decorator and the factory's parameter names when the
    factory is in the v1 shape: the body is exactly one inner def plus a
    bare return of its name (a docstring may lead), and the inner takes
    exactly one parameter. Anything richer — conditional construction,
    closures over factory locals, parametrized helper composition — keeps
    the erasure."""
    body = [
        stmt
        for stmt in fn.body
        if not (
            isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)
        )
    ]
    if len(body) != 2:
        return None
    inner, ret = body
    if not isinstance(inner, ast.FunctionDef):
        return None
    if not (isinstance(ret, ast.Return) and isinstance(ret.value, ast.Name) and ret.value.id == inner.name):
        return None
    if fn.args.kwarg or fn.args.vararg or fn.args.kwonlyargs or not fn.args.args:
        return None
    return inner, [arg.arg for arg in fn.args.args]


def _factory_decorator(
    factory: ast.FunctionDef,
    call: ast.Call,
) -> ast.FunctionDef | None:
    """The inner decorator with the call-site constants substituted for
    the factory parameters, or None when the call is outside the v1
    shape — non-constant arguments, keywords, arity mismatches."""
    shape = _factory_shape(factory)
    if shape is None:
        return None
    inner, params = shape
    if call.keywords or len(call.args) != len(params):
        return None
    mapping: dict[str, ast.expr] = {}
    for param, arg in zip(params, call.args, strict=True):
        value = _constant_container(arg)
        if value is MISSING:
            return None
        expr = _materialize_ast(value)
        if expr is None:
            return None
        tset(mapping, param, expr)
    substituted = copy.deepcopy(inner)
    _SubstituteNames(mapping).visit(substituted)
    return substituted


def _called_helpers(fn: ast.FunctionDef, functions: dict[str, ast.FunctionDef]) -> list[ast.FunctionDef]:
    """The transitive closure of module-level functions the body calls.

    Helpers ride the probe verbatim so the executor resolves the calls
    through the ordinary lowering; a helper outside the evaluatable shape
    simply fails the probe lowering or the execution, which is the
    ordinary refusal path. Cycles terminate on the seen set.
    """
    helpers: list[ast.FunctionDef] = []
    seen: set[str] = {fn.name}
    frontier = [fn]
    while frontier:
        current = frontier.pop()
        for node in ast.walk(current):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            name = node.func.id
            if name in seen or name not in functions:
                continue
            seen.add(name)
            helper = functions[name]
            helpers.append(helper)
            frontier.append(helper)
    return helpers


def _fold_one(
    fn: ast.FunctionDef,
    cls: ast.ClassDef,
    tables: dict[str, tuple[Any, Any]],
    initializers: dict[str, ast.stmt],
    live: dict[str, dict],
    functions: dict[str, ast.FunctionDef],
) -> dict[str, dict] | None:
    """One class decorator executed against the live table state.

    Answers the tables the execution wrote (their full cumulative state)
    or None when any step refuses. The execution runs on an isolated copy
    so a late refusal — a type mismatch the diff only shows afterwards —
    leaves the live state untouched for the next class.
    """
    param = _foldable_function(fn)
    if param is None:
        return None
    scanner = _ClsUseScanner(param)
    scanner.visit(fn)
    if scanner.bad or not scanner.has_return or not scanner.returns_identity:
        return None
    helpers = _called_helpers(fn, functions)
    # Helpers carry the same purity fences as the decorator body: a
    # global/nonlocal write the fold cannot account for would silently
    # drop, and the write-target scan covers helper bodies too — a table
    # write inside a helper mutates the same globals table.
    for helper in helpers:
        if any(isinstance(node, (ast.Global, ast.Nonlocal, ast.Delete)) for node in ast.walk(helper)):
            return None
    if not all(_write_targets_only(body_fn, set(tables)) for body_fn in [fn, *helpers]):
        return None
    rewritten = copy.deepcopy(fn)
    rewritten.name = f"__ctfe_fold_{fn.name}_{cls.name}"
    rewritten.args.args = []
    rewritten.decorator_list = []
    rewritten.returns = ast.Constant(value=None)
    _Rewrite(param, cls.name, cls.name).visit(rewritten)
    # The probe module: the table initializers verbatim (so the global
    # declarations carry their types), the helper definitions verbatim,
    # plus the rewritten body.
    probe = ast.Module(
        body=[copy.deepcopy(initializers[name]) for name in initializers]
        + [copy.deepcopy(helper) for helper in helpers]
        + [rewritten],
        type_ignores=[],
    )
    ast.fix_missing_locations(probe)
    try:
        probe_src = ast.unparse(probe)
    except Exception:
        return None
    try:
        # A local import cycle guard: lower_source re-enters this pass,
        # but the probe carries no class definitions, so it is a no-op.
        from pyscriptc.lower import lower_source

        lowered = lower_source(probe_src, "<ctfe-decfold>")
    except Exception:
        return None
    fns = {
        tacc(f, "name"): ([tacc(p, "name") for p in tacc(f, "params")], tacc(f, "body"))
        for f in tacc(lowered, "functions")
    }
    if rewritten.name not in fns:
        return None
    globals_table: dict[str, Any] = {name: copy.deepcopy(live[name]) for name in tables}
    result = execute_function(rewritten.name, [], fns, globals_table)
    if result is MISSING:
        return None
    written: dict[str, dict] = {}
    for name, seeded in globals_table.items():
        if seeded == live[name]:
            continue
        _initial, shape = tables[name]
        key_shape, val_shape = shape
        for key, value in seeded.items():
            if thas(live[name], key) and tacc(live[name], key) == value:
                continue
            if not _value_matches(key, key_shape) or not _value_matches(value, val_shape):
                return None
            if _materialize_ast(key) is None or _materialize_ast(value) is None:
                return None
        tset(written, name, seeded)
    # Commit: the live state accumulates in program order across every
    # folded class in the module.
    for name, table in written.items():
        live[name].clear()
        live[name].update(table)
    return written
