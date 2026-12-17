"""itertools call lowering."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._iterators import _elem_list, _fn_ref, _lambda_params, _mk_iter
from pyscriptc.tacc import tacc, thas, tget, tisnode, titems, tset
from pyscriptc.restlower._shared import (
    _asg,
    _bin,
    _cmp,
    _emit,
    _field,
    _if_stmt,
    _incr,
    _int,
    _len_of,
    _nm,
    _node_id,
    _node_type,
    _node_type_kind,
    _pin,
    _raise_stmt,
    _same,
    _set_field,
    _span_to,
    _t_leaf,
    _t_list,
    _tname,
    _type_kind,
    _type_name,
)


def _pool(lo: Any, node: ast.AST, source: dict[str, Any], span: dict[str, Any], hint: str) -> dict[str, Any]:
    """Materialize an iterable argument into a named `list[T]`: iterator
    records drain to the end like `list(it)`, and other kinds go through the
    `for` lowering (str, bytes, dict keys, files)."""
    typ = _node_type(source)
    name = _tname(lo, hint)
    if _type_kind(typ) == "class" and tget(lo.classes.get(_type_name(typ), {}), "iterator"):
        list_t = _t_list(tacc(typ, "elem"))
        int_t = _t_leaf("int")
        itn = _pin(lo, source, span, hint)
        seq_r = _field(itn, "seq", list_t, span)
        tset(lo.locals, name, list_t)
        lo.prelude.extend(
            [
                _asg(
                    name,
                    lo._abi_call(
                        "builtins",
                        "list",
                        [
                            seq_r,
                            _field(itn, "idx", int_t, span),
                            _int(0, span),
                            _int(1, span),
                            _int(0, span),
                            _int(1, span),
                        ],
                        list_t,
                        "ps_seq_slice",
                        span,
                    ),
                    span,
                ),
                _set_field(itn, "idx", _len_of(seq_r, span), span),
            ]
        )
        return _nm(name, list_t, span)
    seq = _elem_list(lo, node, source, span, hint) if _type_kind(typ) != "list" else source
    tset(lo.locals, name, _node_type(seq))
    lo.prelude.append(_asg(name, seq, span))
    return _nm(name, _node_type(seq), span)


def _fn_call(
    lo: Any, fn: ast.expr, args: list[str], typs: list[dict[str, Any]], span: dict[str, Any], who: str
) -> tuple[list[str], str, list[str], dict[str, dict[str, Any] | None]]:
    """`(pre, text, post, saves)` — generated lines for `fn(*args)` in the
    sorted-block style: an inline lambda binds its own parameter names first,
    colliding locals are saved and restored, and `text` is the application."""
    if not isinstance(fn, ast.Lambda):
        ref = _fn_ref(lo, fn, span, who)
        return [], f"{ast.unparse(ref)}({', '.join(args)})", [], {}
    names = _lambda_params(lo, fn, len(args), who)
    pre, post, saves = [], [], {}
    for name, typ in zip(names, typs, strict=True):
        saved = lo.locals.get(name)
        tset(saves, name, saved)
        if saved is not None:
            keep = _tname(lo, "fkeep")
            tset(lo.locals, keep, saved)
            pre.append(f"{keep} = {name}")
            post.append(f"{name} = {keep}")
        tset(lo.locals, name, typ)
    pre += [f"{name} = {arg}" for name, arg in zip(names, args, strict=True)]
    return pre, ast.unparse(fn.body), post, saves


def _fn_restore(lo: Any, saves: dict[str, dict[str, Any] | None]) -> None:
    # Fresh parameter names stay bound like a `for` target does, so their
    # generated assigns get a slot in the function's locals; only a
    # pre-existing local's declared type is restored here (its value is
    # restored by the generated `post` lines).
    for name, saved in saves.items():
        if saved is not None:
            tset(lo.locals, name, saved)


def _islice(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`islice(xs, a, b, s)` is the `xs[a:b:s]` slice of the materialized
    elements; on an iterator record it consumes exactly `stop` from the
    cursor, like CPython's bounded pull."""
    lo._reject_keywords(node)
    if len(node.args) not in {2, 3, 4}:
        lo.fail(node, "PS2003", "itertools.islice expects 2 to 4 argument(s)")
    bounds = [lo._expr(arg) for arg in node.args[1:]]
    for arg in bounds:
        if _node_type_kind(arg) != "int":
            lo.fail(node, "PS1003", "itertools.islice bounds are int")
    start = _int(0, span) if len(bounds) == 1 else bounds[0]
    stop = bounds[0] if len(bounds) == 1 else bounds[1]
    step = bounds[2] if len(bounds) == 3 else _int(1, span)
    # CPython raises ValueError on negative bounds or a non-positive step.
    for val, floor in ((start, 0), (stop, 0), (step, 1)):
        lo.prelude.append(
            _if_stmt(
                _cmp("<", val, _int(floor, span), span),
                [_raise_stmt("ValueError", None, span)],
                [],
                span,
            )
        )
    source = lo._expr(node.args[0])
    typ = _node_type(source)
    if _type_kind(typ) == "class" and tget(lo.classes.get(_type_name(typ), {}), "iterator"):
        itn = _pin(lo, source, span, "sl")
        elem = tacc(typ, "elem")
        int_t = _t_leaf("int")
        list_t = _t_list(elem)
        seq_r = _field(itn, "seq", list_t, span)
        idx_r = _field(itn, "idx", int_t, span)
        new_idx = _bin("+", idx_r, stop, int_t, span)
        sliced = lo._abi_call(
            "builtins",
            "list",
            [
                seq_r,
                _bin("+", _field(itn, "idx", int_t, span), start, int_t, span),
                new_idx,
                _int(1, span),
                _int(1, span),
                step,
            ],
            list_t,
            "ps_seq_slice",
            span,
        )
        sliced_pin = _pin(lo, sliced, span, "sls")
        lo.prelude.append(
            _if_stmt(
                _cmp("<=", new_idx, _len_of(seq_r, span), span),
                [_set_field(itn, "idx", new_idx, span)],
                [_set_field(itn, "idx", _len_of(seq_r, span), span)],
                span,
            )
        )
        return _mk_iter(lo, sliced_pin, node, span)
    seq = _pool(lo, node, source, span, "sl")
    sliced = lo._abi_call(
        "builtins",
        "list",
        [seq, start, stop, _int(1, span), _int(1, span), step],
        _node_type(seq),
        "ps_seq_slice",
        span,
    )
    return _mk_iter(lo, sliced, node, span)


def _product(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`product(a, b, ...)` is the nested-comprehension cross product over
    materialized pools; `repeat=k` repeats the same pools, like CPython."""
    repeat = 1
    for kw in node.keywords:
        if kw.arg == "repeat":
            if not isinstance(kw.value, ast.Constant) or not isinstance(kw.value.value, int) or kw.value.value < 1:
                lo.fail(kw, "PS2003", "itertools.product repeat= is a literal positive int")
            repeat = kw.value.value
        else:
            lo._reject_keywords(node)
    pools = [_pool(lo, node, lo._expr(arg), span, "pl") for arg in node.args]
    pools *= repeat
    if len(pools) < 2:
        lo.fail(node, "PS2003", "itertools.product takes at least two iterables")
    names = [lo._temp("pv") for _ in pools]
    comp = ast.ListComp(
        elt=ast.Tuple(elts=[ast.Name(id=n, ctx=ast.Load()) for n in names], ctx=ast.Load()),
        generators=[
            ast.comprehension(
                target=ast.Name(id=n, ctx=ast.Store()),
                iter=ast.Name(id=_node_id(p), ctx=ast.Load()),
                ifs=[],
                is_async=False,
            )
            for n, p in zip(names, pools, strict=True)
        ],
    )
    return _mk_iter(lo, lo._comp(_span_to(node, comp), span, None), node, span)


def _combinations(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`combinations(xs, r)` is the nested-comprehension over index ranges
    `i0 < i1 < ...` of the materialized pool."""
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "itertools.combinations takes a pool and a count")
    count = node.args[1]
    if not isinstance(count, ast.Constant) or not isinstance(count.value, int) or count.value < 2:
        lo.fail(count, "PS2003", "itertools.combinations count is a literal int of 2 or more")
    r = count.value
    pool = _pool(lo, node, lo._expr(node.args[0]), span, "cb")
    n = _tname(lo, "cbn")
    tset(lo.locals, n, _t_leaf("int"))
    lo.prelude.append(_asg(n, _len_of(pool, span), span))
    idxs = [lo._temp("ci") for _ in range(r)]
    gens = []
    for k in range(r):
        args = [ast.Name(id=n, ctx=ast.Load())]
        if k:
            args.insert(
                0, ast.BinOp(left=ast.Name(id=idxs[k - 1], ctx=ast.Load()), op=ast.Add(), right=ast.Constant(value=1))
            )
        gens.append(
            ast.comprehension(
                target=ast.Name(id=idxs[k], ctx=ast.Store()),
                iter=ast.Call(func=ast.Name(id="range", ctx=ast.Load()), args=args, keywords=[]),
                ifs=[],
                is_async=False,
            )
        )
    comp = ast.ListComp(
        elt=ast.Tuple(
            elts=[
                ast.Subscript(
                    value=ast.Name(id=_node_id(pool), ctx=ast.Load()),
                    slice=ast.Name(id=i, ctx=ast.Load()),
                    ctx=ast.Load(),
                )
                for i in idxs
            ],
            ctx=ast.Load(),
        ),
        generators=gens,
    )
    return _mk_iter(lo, lo._comp(_span_to(node, comp), span, None), node, span)


def _accumulate(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`accumulate(xs[, f])` yields running folds: the first element as-is,
    then `acc = f(acc, x)` (or `acc + x` with no function)."""
    lo._reject_keywords(node)
    if len(node.args) not in {1, 2}:
        lo.fail(node, "PS2003", "itertools.accumulate takes an iterable and an optional function")
    pool = _pool(lo, node, lo._expr(node.args[0]), span, "ac")
    pid = _node_id(pool)
    elem = tacc(_node_type(pool), "elem")
    out, acc, i, n = (_tname(lo, h) for h in ("aco", "acc", "aci", "acn"))
    tset(lo.locals, out, _t_list(elem))
    tset(lo.locals, acc, elem)
    tset(lo.locals, i, _t_leaf("int"))
    tset(lo.locals, n, _t_leaf("int"))
    if len(node.args) == 2:
        pre, step, post, saves = _fn_call(lo, node.args[1], [acc, f"{pid}[{i}]"], [elem, elem], span, "accumulate")
        step_lines = [*pre, f"{acc} = {step}"]
    else:
        post, saves = [], {}
        step_lines = [f"{acc} = {acc} + {pid}[{i}]"]
    _emit(
        lo,
        node,
        [
            f"{out} = []",
            f"{n} = len({pid})",
            f"{i} = 0",
            f"while {i} < {n}:",
            f"    if {i} == 0:",
            f"        {acc} = {pid}[{i}]",
            "    else:",
            *[f"        {line}" for line in step_lines],
            f"    {out}.append({acc})",
            f"    {i} = {i} + 1",
            *post,
        ],
        span,
    )
    _fn_restore(lo, saves)
    return _mk_iter(lo, _nm(out, lo.locals[out], span), node, span)


def _ziplongest(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`zip_longest(a, b, ...)` pads the shorter pools: `fillvalue=None`
    makes every field the tagged `T | None`; an explicit fillvalue must
    match every element type and the fields stay unwrapped."""
    fill = None
    for kw in node.keywords:
        if kw.arg == "fillvalue":
            fill = kw.value
        else:
            lo._reject_keywords(node)
    if len(node.args) < 2:
        lo.fail(node, "PS2003", "itertools.zip_longest takes at least two iterables")
    pools = [_pool(lo, node, lo._expr(arg), span, "zl") for arg in node.args]
    pids = [_node_id(p) for p in pools]
    elems = [tacc(_node_type(p), "elem") for p in pools]
    fill_expr = lo._expr(fill) if fill is not None else None
    if fill_expr is None or _node_type_kind(fill_expr) == "none":
        fields = [lo._opt_type(e, node) for e in elems]
        fill_src = "None"
    else:
        for e in elems:
            if not _same(_node_type(fill_expr), e):
                lo.fail(node, "PS1003", "itertools.zip_longest fillvalue matches the element types")
        fields = elems
        fill_src = _tname(lo, "zlf")
        tset(lo.locals, fill_src, _node_type(fill_expr))
        lo.prelude.append(_asg(fill_src, fill_expr, span))
    tup_t = lo._tuple_type(fields, node)
    out, i, n = (_tname(lo, h) for h in ("zlo", "zli", "zln"))
    tset(lo.locals, out, _t_list(tup_t))
    tset(lo.locals, i, _t_leaf("int"))
    tset(lo.locals, n, _t_leaf("int"))
    lens, vals, lines = [], [], []
    for k in range(len(pools)):
        ln, va = _tname(lo, f"zk{k}"), _tname(lo, f"zv{k}")
        tset(lo.locals, ln, _t_leaf("int"))
        tset(lo.locals, va, fields[k])
        lines.append(f"{ln} = len({pids[k]})")
        lens.append(ln)
        vals.append(va)
    lines.append(f"{n} = {lens[0]}")
    for ln in lens[1:]:
        lines.append(f"if {ln} > {n}: {n} = {ln}")
    lines += [f"{out} = []", f"{i} = 0", f"while {i} < {n}:"]
    for k in range(len(pools)):
        lines += [
            f"    if {i} < {lens[k]}:",
            f"        {vals[k]} = {pids[k]}[{i}]",
            "    else:",
            f"        {vals[k]} = {fill_src}",
        ]
    lines += [f"    {out}.append(({', '.join(vals)}))", f"    {i} = {i} + 1"]
    _emit(lo, node, lines, span)
    return _mk_iter(lo, _nm(out, lo.locals[out], span), node, span)


def _takewhile(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`takewhile(p, xs)` keeps the leading run while `p(x)` holds; an
    iterator source's cursor consumes through the first failure, like
    CPython's lazy pull."""
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "itertools.takewhile takes a predicate and an iterable")
    source = lo._expr(node.args[1])
    typ = _node_type(source)
    int_t = _t_leaf("int")
    itn = None
    if _type_kind(typ) == "class" and tget(lo.classes.get(_type_name(typ), {}), "iterator"):
        itn = _pin(lo, source, span, "tw")
        elem = tacc(typ, "elem")
        list_t = _t_list(elem)
        seq_r = _field(itn, "seq", list_t, span)
        pool = _tname(lo, "twp")
        tset(lo.locals, pool, list_t)
        lo.prelude.append(
            _asg(
                pool,
                lo._abi_call(
                    "builtins",
                    "list",
                    [
                        seq_r,
                        _field(itn, "idx", int_t, span),
                        _int(0, span),
                        _int(1, span),
                        _int(0, span),
                        _int(1, span),
                    ],
                    list_t,
                    "ps_seq_slice",
                    span,
                ),
                span,
            )
        )
    else:
        pool_nm = _pool(lo, node, source, span, "twp")
        pool = _node_id(pool_nm)
        elem = tacc(_node_type(pool_nm), "elem")
    out, i, n, v = (_tname(lo, h) for h in ("two", "twi", "twn", "twv"))
    tset(lo.locals, out, _t_list(elem))
    tset(lo.locals, i, int_t)
    tset(lo.locals, n, int_t)
    tset(lo.locals, v, elem)
    pre, test, post, saves = _fn_call(lo, node.args[0], [v], [elem], span, "takewhile")
    _emit(
        lo,
        node,
        [
            f"{out} = []",
            f"{n} = len({pool})",
            f"{i} = 0",
            f"while {i} < {n}:",
            f"    {v} = {pool}[{i}]",
            *[f"    {line}" for line in pre],
            f"    if {test}:",
            f"        {out}.append({v})",
            f"        {i} = {i} + 1",
            "    else:",
            "        break",
            *post,
        ],
        span,
    )
    _fn_restore(lo, saves)
    if itn is not None:
        lo.prelude.extend(
            [
                _set_field(
                    itn,
                    "idx",
                    _bin("+", _field(itn, "idx", int_t, span), _nm(i, int_t, span), int_t, span),
                    span,
                ),
                _if_stmt(
                    _cmp("<", _nm(i, int_t, span), _nm(n, int_t, span), span),
                    [_set_field(itn, "idx", _incr(_field(itn, "idx", int_t, span), 1, span), span)],
                    [],
                    span,
                ),
            ]
        )
    return _mk_iter(lo, _nm(out, lo.locals[out], span), node, span)


def _dropwhile(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`dropwhile(p, xs)` skips the leading run while `p(x)` holds, then
    keeps the rest. An iterator source is drained to the end: the eager
    model materializes the tail up front."""

    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "itertools.dropwhile takes a predicate and an iterable")
    source = lo._expr(node.args[1])
    typ = _node_type(source)
    int_t = _t_leaf("int")
    itn = None
    if _type_kind(typ) == "class" and tget(lo.classes.get(_type_name(typ), {}), "iterator"):
        itn = _pin(lo, source, span, "dw")
        elem = tacc(typ, "elem")
        list_t = _t_list(elem)
        seq_r = _field(itn, "seq", list_t, span)
        pool = _tname(lo, "dwp")
        tset(lo.locals, pool, list_t)
        lo.prelude.append(
            _asg(
                pool,
                lo._abi_call(
                    "builtins",
                    "list",
                    [
                        seq_r,
                        _field(itn, "idx", int_t, span),
                        _int(0, span),
                        _int(1, span),
                        _int(0, span),
                        _int(1, span),
                    ],
                    list_t,
                    "ps_seq_slice",
                    span,
                ),
                span,
            )
        )
    else:
        pool_nm = _pool(lo, node, source, span, "dwp")
        pool = _node_id(pool_nm)
        elem = tacc(_node_type(pool_nm), "elem")
    out, i, n, v, skip = (_tname(lo, h) for h in ("dwo", "dwi", "dwn", "dwv", "dws"))
    tset(lo.locals, out, _t_list(elem))
    tset(lo.locals, i, int_t)
    tset(lo.locals, n, int_t)
    tset(lo.locals, v, elem)
    tset(lo.locals, skip, int_t)
    pre, test, post, saves = _fn_call(lo, node.args[0], [v], [elem], span, "dropwhile")
    _emit(
        lo,
        node,
        [
            f"{out} = []",
            f"{n} = len({pool})",
            f"{i} = 0",
            f"{skip} = 1",
            f"while {i} < {n}:",
            f"    {v} = {pool}[{i}]",
            *[f"    {line}" for line in pre],
            f"    if {skip} == 1:",
            f"        if {test}:",
            f"            {i} = {i} + 1",
            "        else:",
            f"            {skip} = 0",
            f"            {out}.append({v})",
            f"            {i} = {i} + 1",
            "    else:",
            f"        {out}.append({v})",
            f"        {i} = {i} + 1",
            *post,
        ],
        span,
    )
    _fn_restore(lo, saves)
    if itn is not None:
        seq_full = _field(itn, "seq", _t_list(elem), span)
        lo.prelude.append(_set_field(itn, "idx", _len_of(seq_full, span), span))
    return _mk_iter(lo, _nm(out, lo.locals[out], span), node, span)


def _pairwise(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`pairwise(xs)` is `(xs[i], xs[i+1])` for each adjacent pair."""

    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "itertools.pairwise takes one iterable")
    pool = _pool(lo, node, lo._expr(node.args[0]), span, "pw")
    n = _tname(lo, "pwn")
    tset(lo.locals, n, _t_leaf("int"))
    lo.prelude.append(_asg(n, _len_of(pool, span), span))
    i = lo._temp("pwi")
    stop = ast.BinOp(left=ast.Name(id=n, ctx=ast.Load()), op=ast.Sub(), right=ast.Constant(value=1))
    comp = ast.ListComp(
        elt=ast.Tuple(
            elts=[
                ast.Subscript(
                    value=ast.Name(id=_node_id(pool), ctx=ast.Load()),
                    slice=ast.Name(id=i, ctx=ast.Load()),
                    ctx=ast.Load(),
                ),
                ast.Subscript(
                    value=ast.Name(id=_node_id(pool), ctx=ast.Load()),
                    slice=ast.BinOp(left=ast.Name(id=i, ctx=ast.Load()), op=ast.Add(), right=ast.Constant(value=1)),
                    ctx=ast.Load(),
                ),
            ],
            ctx=ast.Load(),
        ),
        generators=[
            ast.comprehension(
                target=ast.Name(id=i, ctx=ast.Store()),
                iter=ast.Call(func=ast.Name(id="range", ctx=ast.Load()), args=[stop], keywords=[]),
                ifs=[],
                is_async=False,
            )
        ],
    )
    return _mk_iter(lo, lo._comp(_span_to(node, comp), span, None), node, span)


def _batched(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`batched(xs, n)` is an iterator of lists of length `n` (a short tail
    when the length is not a multiple). CPython yields tuples; lists stand
    in so a leftover of one element still has an IR type."""

    for kw in node.keywords:
        lo.fail(kw, "PS2003", "itertools.batched keywords are not lowered")
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "itertools.batched takes an iterable and a count")
    count = node.args[1]
    if not isinstance(count, ast.Constant) or not isinstance(count.value, int) or count.value < 1:
        lo.fail(count, "PS2003", "itertools.batched count is a literal positive int")
    size = count.value
    pool = _pool(lo, node, lo._expr(node.args[0]), span, "bt")
    elem = tacc(_node_type(pool), "elem")
    batch_t = _t_list(elem)
    out, i, n, j, b, v = (_tname(lo, h) for h in ("bto", "bti", "btn", "btj", "btb", "btv"))
    tset(lo.locals, out, _t_list(batch_t))
    tset(lo.locals, i, _t_leaf("int"))
    tset(lo.locals, n, _t_leaf("int"))
    tset(lo.locals, j, _t_leaf("int"))
    tset(lo.locals, b, batch_t)
    tset(lo.locals, v, elem)
    _emit(
        lo,
        node,
        [
            f"{out} = []",
            f"{n} = len({_node_id(pool)})",
            f"{i} = 0",
            f"while {i} < {n}:",
            f"    {b} = []",
            f"    {j} = 0",
            f"    while {j} < {size}:",
            f"        if {i} < {n}:",
            f"            {v} = {_node_id(pool)}[{i}]",
            f"            {b}.append({v})",
            f"            {i} = {i} + 1",
            f"            {j} = {j} + 1",
            "        else:",
            "            break",
            f"    {out}.append({b})",
        ],
        span,
    )
    return _mk_iter(lo, _nm(out, lo.locals[out], span), node, span)


def _compress(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`compress(data, selectors)` keeps `data[i]` where `selectors[i]` is true."""

    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "itertools.compress takes data and selectors")
    data = _pool(lo, node, lo._expr(node.args[0]), span, "cd")
    selectors = _pool(lo, node, lo._expr(node.args[1]), span, "cs")
    elem = tacc(_node_type(data), "elem")
    sel_t = _type_kind(tacc(_node_type(selectors), "elem"))
    if sel_t not in {"int", "bool"}:
        lo.fail(node, "PS1003", "itertools.compress selectors are list[int] or list[bool]")
    out, i, n, m, v, s = (_tname(lo, h) for h in ("cso", "csi", "csn", "csm", "csv", "css"))
    tset(lo.locals, out, _t_list(elem))
    tset(lo.locals, i, _t_leaf("int"))
    tset(lo.locals, n, _t_leaf("int"))
    tset(lo.locals, m, _t_leaf("int"))
    tset(lo.locals, v, elem)
    tset(lo.locals, s, tacc(_node_type(selectors), "elem"))
    _emit(
        lo,
        node,
        [
            f"{out} = []",
            f"{n} = len({_node_id(data)})",
            f"{m} = len({_node_id(selectors)})",
            f"{i} = 0",
            f"while {i} < {n}:",
            f"    if {i} < {m}:",
            f"        {s} = {_node_id(selectors)}[{i}]",
            f"        if {s}:",
            f"            {v} = {_node_id(data)}[{i}]",
            f"            {out}.append({v})",
            f"        {i} = {i} + 1",
            "    else:",
            "        break",
        ],
        span,
    )
    return _mk_iter(lo, _nm(out, lo.locals[out], span), node, span)


def _tee(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`tee(xs)` / `tee(xs, 2)` returns two eager copies of the materialized
    source. CPython's pair is lazy iterators; the copies are lists."""

    for kw in node.keywords:
        lo.fail(kw, "PS2003", "itertools.tee keywords are not lowered")
    if len(node.args) == 2:
        count = node.args[1]
        if not isinstance(count, ast.Constant) or count.value != 2:
            lo.fail(count, "PS2003", "itertools.tee n is 2")
    elif len(node.args) != 1:
        lo.fail(node, "PS2003", "itertools.tee takes an iterable and optional n=2")
    pool = _pool(lo, node, lo._expr(node.args[0]), span, "te")
    elem = tacc(_node_type(pool), "elem")
    list_t = _t_list(elem)
    left, right, i, bound, v = (_tname(lo, h) for h in ("tel", "ter", "tei", "ten", "tev"))
    tset(lo.locals, left, list_t)
    tset(lo.locals, right, list_t)
    tset(lo.locals, i, _t_leaf("int"))
    tset(lo.locals, bound, _t_leaf("int"))
    tset(lo.locals, v, elem)
    _emit(
        lo,
        node,
        [
            f"{left} = []",
            f"{right} = []",
            f"{bound} = len({_node_id(pool)})",
            f"{i} = 0",
            f"while {i} < {bound}:",
            f"    {v} = {_node_id(pool)}[{i}]",
            f"    {left}.append({v})",
            f"    {right}.append({v})",
            f"    {i} = {i} + 1",
        ],
        span,
    )
    return lo._materialize_tuple([_nm(left, list_t, span), _nm(right, list_t, span)], span, node)


def _permutations(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`permutations(xs, r)` is the nested-comprehension over distinct
    indices of the materialized pool; `r` is a literal of 2 or more."""

    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "itertools.permutations takes a pool and a count")
    count = node.args[1]
    if not isinstance(count, ast.Constant) or not isinstance(count.value, int) or count.value < 2:
        lo.fail(count, "PS2003", "itertools.permutations count is a literal int of 2 or more")
    r = count.value
    pool = _pool(lo, node, lo._expr(node.args[0]), span, "pm")
    n = _tname(lo, "pmn")
    tset(lo.locals, n, _t_leaf("int"))
    lo.prelude.append(_asg(n, _len_of(pool, span), span))
    idxs = [lo._temp("pi") for _ in range(r)]
    gens = []
    for k in range(r):
        ifs = []
        if k == r - 1:
            for a in range(r):
                for b in range(a + 1, r):
                    ifs.append(
                        ast.Compare(
                            left=ast.Name(id=idxs[a], ctx=ast.Load()),
                            ops=[ast.NotEq()],
                            comparators=[ast.Name(id=idxs[b], ctx=ast.Load())],
                        )
                    )
        gens.append(
            ast.comprehension(
                target=ast.Name(id=idxs[k], ctx=ast.Store()),
                iter=ast.Call(
                    func=ast.Name(id="range", ctx=ast.Load()),
                    args=[ast.Name(id=n, ctx=ast.Load())],
                    keywords=[],
                ),
                ifs=ifs,
                is_async=False,
            )
        )
    comp = ast.ListComp(
        elt=ast.Tuple(
            elts=[
                ast.Subscript(
                    value=ast.Name(id=_node_id(pool), ctx=ast.Load()),
                    slice=ast.Name(id=i, ctx=ast.Load()),
                    ctx=ast.Load(),
                )
                for i in idxs
            ],
            ctx=ast.Load(),
        ),
        generators=gens,
    )
    return _mk_iter(lo, lo._comp(_span_to(node, comp), span, None), node, span)


def _groupby(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`groupby(xs[, key])` yields `(key, group)` pairs where the group is
    the materialized run of equal keys — a list standing in for CPython's
    grouper iterator."""
    lo._reject_keywords(node)
    if len(node.args) not in {1, 2}:
        lo.fail(node, "PS2003", "itertools.groupby takes an iterable and an optional key function")
    pool = _pool(lo, node, lo._expr(node.args[0]), span, "gb")
    pid = _node_id(pool)
    elem = tacc(_node_type(pool), "elem")
    v = _tname(lo, "gbv")
    if len(node.args) == 2:
        key = node.args[1]
        if isinstance(key, ast.Lambda):
            names = _lambda_params(lo, key, 1, "groupby")
            saved = lo.locals.get(names[0])
            lo.locals[names[0]] = elem
            pre_len = len(lo.prelude)
            probe = lo._expr(key.body)
            del lo.prelude[pre_len:]
            if saved is None:
                del lo.locals[names[0]]
            else:
                lo.locals[names[0]] = saved
            key_t = _node_type(probe)
        else:
            ftype = _node_type(lo._expr(key))
            if _type_kind(ftype) != "func":
                lo.fail(key, "PS2003", "itertools.groupby key is a function name or an inline lambda")
            key_t = tacc(ftype, "return")
        pre, ktext, post, saves = _fn_call(lo, key, [v], [elem], span, "groupby")
    else:
        key_t = elem
        pre, post, saves = [], [], {}
        ktext = v
    list_t = _t_list(elem)
    tup_t = lo._tuple_type([key_t, list_t], node)
    g, out, i, n, k = (_tname(lo, h) for h in ("gbg", "gbo", "gbi", "gbn", "gbk"))
    tset(lo.locals, out, _t_list(tup_t))
    tset(lo.locals, g, list_t)
    tset(lo.locals, k, key_t)
    tset(lo.locals, v, elem)
    tset(lo.locals, i, _t_leaf("int"))
    tset(lo.locals, n, _t_leaf("int"))
    _emit(
        lo,
        node,
        [
            f"{out} = []",
            f"{n} = len({pid})",
            f"{i} = 0",
            f"while {i} < {n}:",
            f"    {v} = {pid}[{i}]",
            *[f"    {line}" for line in pre],
            f"    {k} = {ktext}",
            f"    {g} = []",
            f"    while {i} < {n}:",
            f"        {v} = {pid}[{i}]",
            *[f"        {line}" for line in pre],
            f"        if ({ktext}) == {k}:",
            f"            {g}.append({v})",
            f"            {i} = {i} + 1",
            "        else:",
            "            break",
            f"    {out}.append(({k}, {g}))",
            *post,
        ],
        span,
    )
    _fn_restore(lo, saves)
    return _mk_iter(lo, _nm(out, lo.locals[out], span), node, span)


def _filterfalse(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`filterfalse(f, xs)` keeps the elements where `f(x)` is false."""

    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "itertools.filterfalse takes a predicate and an iterable")
    fn, xs = node.args
    if isinstance(fn, ast.Lambda):
        names = _lambda_params(lo, fn, 1, "filterfalse")
        var = names[0]
        test = ast.UnaryOp(op=ast.Not(), operand=fn.body)
    elif isinstance(fn, ast.Constant) and fn.value is None:
        var = lo._temp("ffx")
        test = ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=var, ctx=ast.Load()))
    else:
        var = lo._temp("ffx")
        func = _fn_ref(lo, fn, span, "filterfalse")
        call = ast.Call(func=func, args=[ast.Name(id=var, ctx=ast.Load())], keywords=[])
        test = ast.UnaryOp(op=ast.Not(), operand=call)
    comp = ast.ListComp(
        elt=ast.Name(id=var, ctx=ast.Load()),
        generators=[ast.comprehension(target=ast.Name(id=var, ctx=ast.Store()), iter=xs, ifs=[test], is_async=False)],
    )
    seq = lo._comp(_span_to(node, comp), span, None)
    return _mk_iter(lo, seq, node, span)


def _chain(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`chain(a, b, ...)` concatenates the iterables in order."""

    lo._reject_keywords(node)
    if not node.args:
        lo.fail(node, "PS2003", "itertools.chain takes at least one iterable")
    parts: list[ast.expr] = []
    for arg in node.args:
        var = lo._temp("ch")
        parts.append(
            ast.ListComp(
                elt=ast.Name(id=var, ctx=ast.Load()),
                generators=[
                    ast.comprehension(target=ast.Name(id=var, ctx=ast.Store()), iter=arg, ifs=[], is_async=False)
                ],
            )
        )
    comp = ast.ListComp(
        elt=ast.Name(id=lo._temp("ch"), ctx=ast.Load()),
        generators=[],
    )
    # The concatenation is a `+` chain over the materialized parts.
    value: ast.expr = parts[0]
    for part in parts[1:]:
        value = ast.BinOp(left=value, op=ast.Add(), right=part)
    _span_to(node, comp)
    seq = lo._expr(value, None)
    return _mk_iter(lo, seq, node, span)


def _chain_from_iterable(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`chain.from_iterable(xs)` flattens one level of `xs`."""

    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "itertools.chain.from_iterable takes one iterable of iterables")
    outer = lo._temp("cfi")
    inner = lo._temp("cfj")
    comp = ast.ListComp(
        elt=ast.Name(id=inner, ctx=ast.Load()),
        generators=[
            ast.comprehension(
                target=ast.Name(id=outer, ctx=ast.Store()),
                iter=node.args[0],
                ifs=[],
                is_async=False,
            ),
            ast.comprehension(
                target=ast.Name(id=inner, ctx=ast.Store()),
                iter=ast.Name(id=outer, ctx=ast.Load()),
                ifs=[],
                is_async=False,
            ),
        ],
    )
    seq = lo._comp(_span_to(node, comp), span, None)
    return _mk_iter(lo, seq, node, span)


def _starmap(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`starmap(f, pairs)` calls `f(*pair)` for every pair.

    Starred calls are not lowered, so the pair's fields are unpacked into
    plain arguments. The arity comes from the callable: a lambda names its
    parameters, a function reference reads its signature.
    """

    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "itertools.starmap takes a function and an iterable of pairs")
    fn, pairs = node.args
    if isinstance(fn, ast.Lambda):
        args = fn.args
        plain = args.posonlyargs + args.args
        if args.vararg or args.kwarg or args.kwonlyargs or args.defaults or any(args.kw_defaults or []):
            lo.fail(fn, "PS2003", "a starmap lambda takes plain positional parameters")
        names = [arg.arg for arg in plain]
        call: ast.expr = fn.body
    else:
        arity = _fn_arity(lo, fn, span)
        names = [lo._temp("sm") for _ in range(arity)]
        func = _fn_ref(lo, fn, span, "starmap")
        call = ast.Call(func=func, args=[ast.Name(id=n, ctx=ast.Load()) for n in names], keywords=[])
    target = (
        ast.Name(id=names[0], ctx=ast.Store())
        if len(names) == 1
        else ast.Tuple(elts=[ast.Name(id=n, ctx=ast.Store()) for n in names], ctx=ast.Store())
    )
    comp = ast.ListComp(
        elt=call,
        generators=[ast.comprehension(target=target, iter=pairs, ifs=[], is_async=False)],
    )
    seq = lo._comp(_span_to(node, comp), span, None)
    return _mk_iter(lo, seq, node, span)


def _fn_arity(lo: Any, fn: ast.expr, span: dict[str, Any]) -> int:
    """The parameter count of a callable reference."""

    name = None
    if isinstance(fn, ast.Name):
        name = fn.id
    elif isinstance(fn, ast.Attribute):
        name = fn.attr
    if name is not None:
        sig = lo.sigs.get(name)
        if sig is not None:
            return len(sig[0])
    lo.fail(fn, "PS2002", "itertools.starmap needs a callable of known arity")
    raise AssertionError("unreachable")


def _itertools(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    """`itertools` calls that materialize eagerly under the R24 iterator
    model: each returns a cursor record over a computed list, so `for`,
    `next`, and `list` drain it like `map`/`zip`. The infinite `count` and
    `cycle` stay fenced — the eager model has no lazy pull to bound them;
    `repeat(x, n)` covers the bounded spelling."""
    if attr == "islice":
        return _islice(lo, node, span)
    if attr == "product":
        return _product(lo, node, span)
    if attr == "combinations":
        return _combinations(lo, node, span)
    if attr == "accumulate":
        return _accumulate(lo, node, span)
    if attr == "filterfalse":
        return _filterfalse(lo, node, span)
    if attr == "chain":
        return _chain(lo, node, span)
    if attr == "chain.from_iterable":
        return _chain_from_iterable(lo, node, span)
    if attr == "starmap":
        return _starmap(lo, node, span)
    if attr == "zip_longest":
        return _ziplongest(lo, node, span)
    if attr == "takewhile":
        return _takewhile(lo, node, span)
    if attr == "dropwhile":
        return _dropwhile(lo, node, span)
    if attr == "pairwise":
        return _pairwise(lo, node, span)
    if attr == "batched":
        return _batched(lo, node, span)
    if attr == "compress":
        return _compress(lo, node, span)
    if attr == "tee":
        return _tee(lo, node, span)
    if attr == "permutations":
        return _permutations(lo, node, span)
    if attr == "groupby":
        return _groupby(lo, node, span)
    lo.fail(node, "PS2001", f"itertools.{attr} is not in the lowered subset of itertools")
    raise AssertionError("unreachable")
