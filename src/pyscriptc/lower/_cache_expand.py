"""The `functools.cache`/`lru_cache` compile-time synthesis.

A memoizing decorator does not need decorator application: the compiler
owns the memoization semantics and emits the cache itself. The pass is an
AST expansion ahead of every other lowering concern, so the memo table,
the lookup and the store ride the machinery ordinary Python already
lowers — dict globals, membership, recursion through the public name.

The expansion for one decorated function

    @cache
    def fib(n: int) -> int:
        ...

is the ordinary-python equivalent of what CPython's wrapper does:

    _cache_fib: dict[int, int] = {}

    def fib(n: int) -> int:
        if (n,) in _cache_fib:
            return _cache_fib[(n,)]
        result = _cacheimpl_fib(n)
        _cache_fib[(n,)] = result
        return result

    def _cacheimpl_fib(n: int) -> int:
        ...

The key is always a tuple — the zero-argument singleton (the DI idiom)
keys on the empty tuple, so one mechanism serves both shapes. Recursive
calls inside the body resolve through the public name, so they memoize
exactly like CPython's. Exceptions never cache: the store runs only
after the body returns, matching the reference semantics.

`lru_cache` in the bare and `maxsize=None` spellings is the same
unbounded memoization CPython documents. A finite `maxsize` fences in
this slice: eviction order is observable through re-computation effects,
so an unbounded compile would silently diverge.
"""

from __future__ import annotations

import ast


def _lru_size_of(name: str, dec: ast.expr) -> int | None:
    """The memoization maxsize one resolved functools decorator asks for.

    `0` marks the unbounded spelling (`@cache`, `@lru_cache(maxsize=None)`);
    a positive integer is a finite bound — the bare `@lru_cache` is
    CPython's 128. `typed` is accepted and dropped: the argument types are
    static in the subset, so the type-tag distinction the flag buys in
    CPython (1 against 1.0 in one key space) cannot occur. None when the
    spelling is not one the subset reads.
    """
    if name == "cache" and not isinstance(dec, ast.Call):
        return 0
    if name != "lru_cache":
        return None
    if not isinstance(dec, ast.Call):
        return 128
    if len(dec.args) == 1 and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, int):
        # `lru_cache(128)` positional: the bound, exactly like the
        # keyword spelling.
        return dec.args[0].value
    if dec.args:
        # The decorated-function form or a non-constant bound — not a
        # spelling the subset reads; the caller keeps its fence.
        return None
    maxsize: int = 128
    unknown = False
    for kw in dec.keywords:
        if kw.arg == "maxsize":
            if isinstance(kw.value, ast.Constant) and kw.value.value is None:
                maxsize = 0
            elif isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, int):
                maxsize = kw.value.value
            else:
                unknown = True
        elif kw.arg == "typed":
            continue
        else:
            unknown = True
    if unknown:
        return None
    return maxsize


def _key_tuple(fn: ast.FunctionDef) -> ast.expr:
    """The key expression the memo table indexes on.

    The zero-argument singleton keys on the constant `0` — one function,
    one slot, and the scalar key rides the dict machinery the subset
    lowers completely. A one-argument function keys on the argument
    itself, no tuple wrap: the tuple-keyed dict surface (pop, iteration)
    is partial in the subset, and the scalar needs none of it."""
    if not fn.args.args:
        return ast.Constant(value=0)
    return ast.Name(id=fn.args.args[0].arg, ctx=ast.Load())


def _key_type(fn: ast.FunctionDef) -> ast.expr:
    """The tuple annotation the memo table's key type spells."""
    elts = [arg.annotation for arg in fn.args.args]
    return ast.Subscript(
        value=ast.Name(id="tuple", ctx=ast.Load()),
        slice=ast.Tuple(elts=elts, ctx=ast.Load()) if len(elts) != 1 else ast.Tuple(elts=elts, ctx=ast.Load()),
        ctx=ast.Load(),
    )


def _functools_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    """The names that resolve to functools members in this module.

    The first set: bare names bound by `from functools import cache` (or
    aliased). The second: module aliases bound by `import functools` —
    attribute spellings resolve through them. A user function that happens
    to be named `cache` is not the functools member, and only resolution
    tells them apart: the expansion must never memoize a decorator the
    user wrote themselves.
    """
    members: set[str] = set()
    modules: set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "functools":
            for alias in stmt.names:
                if alias.name in {"cache", "lru_cache"}:
                    members.add(alias.asname or alias.name)
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.name == "functools":
                    modules.add(alias.asname or "functools")
    return members, modules


def expand_cache_decorators(tree: ast.Module) -> list[str]:
    """Rewrite every memoizing module-level def into the explicit form.

    Returns the names of the functions the pass expanded so the lowering
    can keep the fence set identical everywhere else. Only module-level
    functions expand in this slice; methods and nested defs keep their
    PS2006 fence. A decorator stack mixing the cache with anything else
    keeps the whole-stack fence as before.
    """
    expanded: list[str] = []
    new_body: list[ast.stmt] = []
    member_names, module_names = _functools_names(tree)

    def resolve_maxsize(fndef: ast.FunctionDef) -> int | None:
        for dec in fndef.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            if isinstance(target, ast.Name) and target.id in member_names:
                return _lru_size_of(target.id, dec)
            if (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id in module_names
            ):
                return _lru_size_of(target.attr, dec)
        return None

    for stmt in tree.body:
        maxsize = resolve_maxsize(stmt) if isinstance(stmt, ast.FunctionDef) else None
        if not isinstance(stmt, ast.FunctionDef) or maxsize is None:
            new_body.append(stmt)
            continue
        fn = stmt
        if len(fn.decorator_list) != 1:
            # A stack: the composition order is the semantics, and this
            # slice does not reorder it — the fence stays.
            new_body.append(fn)
            continue
        if fn.args.vararg or fn.args.kwarg or fn.args.kwonlyargs or fn.args.posonlyargs or len(fn.args.args) > 1:
            # Multi-argument keys need the tuple-keyed dict operations the
            # subset only partially lowers; the fence is the honest answer
            # until that surface completes.
            new_body.append(fn)
            continue
        if fn.returns is None:
            new_body.append(fn)
            continue
        name = fn.name
        impl_name = f"_cacheimpl_{name}"
        table_name = f"_cache_{name}"
        returns = fn.returns

        # The memo table: `dict[tuple[<param types>], <ret>] = {}` — a bare
        # assign the module scan treats as the container global it is.
        key_ann = fn.args.args[0].annotation if fn.args.args else ast.Name(id="int", ctx=ast.Load())
        table_ann = ast.Subscript(
            value=ast.Name(id="dict", ctx=ast.Load()),
            slice=ast.Tuple(elts=[key_ann, returns], ctx=ast.Load()),
            ctx=ast.Load(),
        )
        table_assign = ast.AnnAssign(
            target=ast.Name(id=table_name, ctx=ast.Store()),
            annotation=table_ann,
            value=ast.Dict(keys=[], values=[]),
            simple=1,
        )

        key_expr = _key_tuple(fn)
        contains = ast.Compare(
            left=key_expr,
            ops=[ast.In()],
            comparators=[ast.Name(id=table_name, ctx=ast.Load())],
        )
        lookup = ast.Return(
            value=ast.Subscript(
                value=ast.Name(id=table_name, ctx=ast.Load()),
                slice=_key_tuple(fn),
                ctx=ast.Load(),
            )
        )
        impl_call = ast.Call(
            func=ast.Name(id=impl_name, ctx=ast.Load()),
            args=[ast.Name(id=arg.arg, ctx=ast.Load()) for arg in fn.args.args],
            keywords=[],
        )
        store_result = ast.Assign(targets=[ast.Name(id="_cacheval", ctx=ast.Store())], value=impl_call)
        write = ast.Assign(
            targets=[
                ast.Subscript(
                    value=ast.Name(id=table_name, ctx=ast.Load()),
                    slice=_key_tuple(fn),
                    ctx=ast.Store(),
                )
            ],
            value=ast.Name(id="_cacheval", ctx=ast.Load()),
        )
        ret_result = ast.Return(value=ast.Name(id="_cacheval", ctx=ast.Load()))
        eviction: list[ast.stmt] = []
        hit_body: list[ast.stmt] = [lookup]
        if maxsize > 0:
            # The LRU order: a hit moves the key to the recency end, and a
            # store past the bound evicts the oldest entry. Both ride the
            # dict's insertion order — pop-then-reinsert renews the key,
            # and the first key the iteration yields is the oldest.
            hit_body = [
                ast.Assign(
                    targets=[ast.Name(id="_cachehit", ctx=ast.Store())],
                    value=ast.Call(
                        func=ast.Attribute(value=ast.Name(id=table_name, ctx=ast.Load()), attr="pop", ctx=ast.Load()),
                        args=[_key_tuple(fn)],
                        keywords=[],
                    ),
                ),
                ast.Assign(
                    targets=[
                        ast.Subscript(
                            value=ast.Name(id=table_name, ctx=ast.Load()),
                            slice=_key_tuple(fn),
                            ctx=ast.Store(),
                        )
                    ],
                    value=ast.Name(id="_cachehit", ctx=ast.Load()),
                ),
                ast.Return(value=ast.Name(id="_cachehit", ctx=ast.Load())),
            ]
            eviction = [
                ast.If(
                    test=ast.Compare(
                        left=ast.Call(
                            func=ast.Name(id="len", ctx=ast.Load()),
                            args=[ast.Name(id=table_name, ctx=ast.Load())],
                            keywords=[],
                        ),
                        ops=[ast.GtE()],
                        comparators=[ast.Constant(value=maxsize)],
                    ),
                    body=[
                        ast.Assign(targets=[ast.Name(id="_cacheold", ctx=ast.Store())], value=_key_tuple(fn)),
                        ast.For(
                            target=ast.Name(id="_cachek", ctx=ast.Store()),
                            iter=ast.Name(id=table_name, ctx=ast.Load()),
                            body=[
                                ast.Assign(
                                    targets=[ast.Name(id="_cacheold", ctx=ast.Store())],
                                    value=ast.Name(id="_cachek", ctx=ast.Load()),
                                ),
                                ast.Break(),
                            ],
                            orelse=[],
                        ),
                        ast.Expr(
                            value=ast.Call(
                                func=ast.Attribute(
                                    value=ast.Name(id=table_name, ctx=ast.Load()), attr="pop", ctx=ast.Load()
                                ),
                                args=[ast.Name(id="_cacheold", ctx=ast.Load())],
                                keywords=[],
                            )
                        ),
                    ],
                    orelse=[],
                )
            ]
        wrapper = ast.FunctionDef(
            name=name,
            args=ast.arguments(
                posonlyargs=[],
                args=[ast.arg(arg=a.arg, annotation=a.annotation) for a in fn.args.args],
                vararg=None,
                kwonlyargs=[],
                kw_defaults=[],
                kwarg=None,
                defaults=[],
            ),
            body=[
                ast.If(test=contains, body=hit_body, orelse=[]),
                store_result,
                *eviction,
                write,
                ret_result,
            ],
            decorator_list=[],
            returns=returns,
        )
        impl = ast.FunctionDef(
            name=impl_name,
            args=fn.args,
            body=fn.body,
            decorator_list=[],
            returns=fn.returns,
        )
        for node in (table_assign, wrapper, impl):
            ast.copy_location(node, fn)
            ast.fix_missing_locations(node)
        new_body.extend([table_assign, wrapper, impl])
        expanded.append(name)
    tree.body = new_body
    return expanded
