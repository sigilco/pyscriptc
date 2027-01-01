"""Iterator builtins and the helpers that build lazy iterator state."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.ir import types_equal
from pyscriptc.lower._core import _const_bool
from pyscriptc.reflection import kwargs_call_note
from pyscriptc.restlower._shared import (
    _asg,
    _cmp,
    _expr_stmt,
    _field,
    _flag,
    _if_stmt,
    _incr,
    _int,
    _len_of,
    _mk_span,
    _nm,
    _node_id,
    _node_type,
    _node_type_kind,
    _pin,
    _raise_stmt,
    _set_field,
    _span_to,
    _sub,
    _t_leaf,
    _t_list,
    _type_kind,
    _type_name,
)
from pyscriptc.tacc import tacc, tget, tset
from pyscriptc.tirserde import dict_to_node


def _try_stop(body: list[dict[str, Any]], handler_body: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any]:
    """The try/except-StopIteration node the next() default paths spell."""

    return _ir.try_stmt(
        [dict_to_node(stmt) for stmt in body],
        [_ir.Handler(["StopIteration"], [8], [dict_to_node(stmt) for stmt in handler_body])],
        _mk_span(span),
    )


def _elem_list(lo: Any, node: ast.Call, source: dict[str, Any], span: dict[str, Any], hint: str) -> dict[str, Any]:
    """Materialize a non-list iterable into a list through the same `for`
    lowering a comprehension uses (str, bytes, files, dict keys elsewhere);
    non-iterables fence inside `_for` with the usual message."""

    held = _pin(lo, source, span, hint)
    var = lo._temp(hint)
    comp = ast.ListComp(
        elt=ast.Name(id=var, ctx=ast.Load()),
        generators=[
            ast.comprehension(
                target=ast.Name(id=var, ctx=ast.Store()),
                iter=ast.Name(id=_node_id(held), ctx=ast.Load()),
                ifs=[],
                is_async=False,
            )
        ],
    )
    return lo._comp(_span_to(node, comp), span, None)


def _mk_iter(lo: Any, seq: dict[str, Any], node: ast.AST, span: dict[str, Any]) -> dict[str, Any]:
    """Wrap a materialized `list[T]` in an iterator record {seq, idx}: the
    cursor `next()`/`for`/`list()` advance. R24's eager model — the elements
    are computed up front; the record only tracks position."""

    it_t = lo._iter_type(tacc(_node_type(seq), "elem"), node)
    itn = lo._temp("it")
    tset(lo.locals, itn, it_t)
    # The shell constructor retains the sequence itself, so the iterator
    # keeps its source alive for its own lifetime exactly like CPython's
    # iterator objects; the borrow table knows ps_iter_new borrows.
    made = lo._abi_call("builtins", "iter", [seq], it_t, "ps_iter_new", span)
    lo.prelude.append(_asg(itn, made, span))
    return _nm(itn, it_t, span)


def _it_seq(lo: Any, itn: dict[str, Any], seq_t: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The shell's sequence, borrowed: the cursor never owns it separately."""
    return lo._abi_call("builtins", "iter.seq", [itn], seq_t, "ps_iter_seq", span)


def _it_idx(lo: Any, itn: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return lo._abi_call("builtins", "iter.idx", [itn], _t_leaf("int"), "ps_iter_idx", span)


def _it_set_idx(lo: Any, itn: dict[str, Any], val: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    call = lo._abi_call("builtins", "iter.set_idx", [itn, val], _t_leaf("none"), "ps_iter_set_idx", span)
    return _expr_stmt(call, span)


def _it_sink(lo: Any, itn: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """Move the cursor to the permanent end state after a failed next attempt.

    CPython's list iterator stays live while it merely reaches the end, so
    an append before the next attempt is still visible. Once a next attempt
    has found no element, the iterator sinks and later appends cannot revive
    it. The maximum index is that sink state: no real sequence length can
    reach it, and the shell keeps its source reference alive as before.
    """

    return _it_set_idx(lo, itn, _int((1 << 63) - 1, span), span)


def _iter(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`it = iter(xs)`: an iterator record {seq, idx} over the source. Eager
    model: dict/str/bytes/file sources materialize first, lists are shared,
    and `iter(it)` is the same cursor."""

    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "iter expects 1 argument(s)")
    source = lo._expr(node.args[0])
    src_t = _node_type(source)
    if _type_kind(src_t) == "iter":
        return source
    if _type_kind(src_t) == "class":
        called = lo._dunder_call(node, source, "__iter__", [], span)
        if called is not None:
            return called
    if _type_kind(src_t) == "list":
        seq = source
    elif _type_kind(src_t) == "dict":
        key_t = tacc(src_t, "key")
        if _type_kind(key_t) not in {"int", "str"}:
            lo.fail(node.args[0], "PS2002", "dict keys are int or str")
        # `iter(d)` is O(n) either way, so the materialized key list is the
        # right shape; only `next(iter(d))` without a drain takes the head
        # fast path below.
        seq = lo._abi_call("builtins", "dict.keys", [source], _t_list(key_t), "ps_dict_keys", span)
    else:
        seq = _elem_list(lo, node, source, span, "ivs")
    return _mk_iter(lo, seq, node, span)


def _dict_first_key(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any] | None:
    """`next(iter(d))` with no drain: the first key only. A plain
    `iter(d)` materializes all keys; peeking position 0 is O(1) in the
    map (one order rebuild at most) and skips the list entirely.
    Returns None for every other shape."""
    if not (
        isinstance(node.args[0], ast.Call)
        and isinstance(node.args[0].func, ast.Name)
        and node.args[0].func.id == "iter"
    ):
        return None
    inner = node.args[0]
    if len(inner.args) != 1:
        return None
    src = lo._expr(inner.args[0])
    src_t = _node_type(src)
    if _type_kind(src_t) != "dict":
        return None
    key_t = tacc(src_t, "key")
    if _type_kind(key_t) not in {"int", "str"}:
        return None
    opt_t = lo._opt_type(key_t, node)
    call = lo._abi_call("builtins", "dict.first_key", [src], opt_t, "ps_dict_first_key", span)
    box = lo._temp("dhead")
    tset(lo.locals, box, opt_t)
    lo.prelude.append(_asg(box, call, span))
    opt = _nm(box, opt_t, span)
    # Empty map: StopIteration exactly like the drained cursor; the tag
    # test catches it without a try block.
    tag = _field(opt, "_tag", _t_leaf("bool"), span)
    val = _field(opt, "_val", key_t, span)
    out = lo._temp("nx")
    tset(lo.locals, out, key_t)
    lo.prelude.extend(
        [
            _if_stmt(
                _cmp("==", tag, _const_bool(False, span), span),
                [_raise_stmt("StopIteration", None, span)],
                [],
                span,
            ),
            _asg(out, val, span),
        ]
    )
    return _nm(out, key_t, span)


def _next(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`next(it[, d])`: reads seq[idx] and advances the cursor; raises
    StopIteration once spent, or yields `d` for the 2-arg form."""

    lo._reject_keywords(node)
    if not 1 <= len(node.args) <= 2:
        lo.fail(node, "PS2003", "next takes an iterator and an optional default")
    if len(node.args) == 1:
        fast = _dict_first_key(lo, node, span)
        if fast is not None:
            return fast
    source = lo._expr(node.args[0])
    src_t = _node_type(source)
    if _type_kind(src_t) == "class" and not tget(lo.classes.get(_type_name(src_t), {}), "iterator"):
        # A user class with __next__ is an iterator itself; the 2-arg form
        # catches its StopIteration for the default. A default of a different
        # type than the element boxes the result into the tagged optional
        # (`next(g, None)`), like `Optional[T]`.
        called = lo._dunder_call(node, source, "__next__", [], span)
        if called is not None:
            if len(node.args) == 1:
                return called
            elem = _node_type(called)
            default = lo._expr(node.args[1])
            if types_equal(_node_type(default), elem):
                out = lo._temp("nx")
                tset(lo.locals, out, elem)
                lo.prelude.append(_try_stop([_asg(out, called, span)], [_asg(out, default, span)], span))
                return _nm(out, elem, span)
            if _node_type_kind(default) != "none":
                # No union in the IR: the default must be the element type or
                # None (`next(g, None)`), the common sentinel form.
                lo.fail(node.args[1], "PS1003", "next's default must match the element type or be None")
            opt_t = lo._opt_type(elem, node)
            # The `__next__` call must sit inside the try body, so the box is
            # allocated in the prelude and filled in the guarded statement.
            box = lo._opt_box(None, opt_t, span)
            box_id = _node_id(box)
            lo.prelude.append(
                _try_stop(
                    [
                        _set_field(_nm(box_id, opt_t, span), "_tag", _const_bool(True, span), span),
                        _set_field(_nm(box_id, opt_t, span), "_val", called, span),
                    ],
                    [_set_field(_nm(box_id, opt_t, span), "_tag", _const_bool(False, span), span)],
                    span,
                )
            )
            return _nm(box_id, opt_t, span)
    if _type_kind(src_t) != "iter":
        lo.fail(node.args[0], "PS2002", "next takes an iterator value")
    elem = tacc(src_t, "elem")
    itn = _pin(lo, source, span, "it")
    seq_t = _t_list(elem)
    seq_r = _it_seq(lo, itn, seq_t, span)
    idx_r = _it_idx(lo, itn, span)
    item = _sub(seq_r, idx_r, elem, span)
    advance = _it_set_idx(lo, itn, _incr(idx_r, 1, span), span)
    out = lo._temp("nx")
    tset(lo.locals, out, elem)
    if len(node.args) == 1:
        lo.prelude.extend(
            [
                _if_stmt(
                    _cmp(">=", idx_r, _len_of(seq_r, span), span),
                    [_it_sink(lo, itn, span), _raise_stmt("StopIteration", None, span)],
                    [],
                    span,
                ),
                _asg(out, item, span),
                advance,
            ]
        )
        return _nm(out, elem, span)
    default = lo._expr(node.args[1])
    lo._expect(node.args[1], _node_type(default), elem, "next")
    lo.prelude.append(
        _if_stmt(
            _cmp("<", idx_r, _len_of(seq_r, span), span),
            [_asg(out, item, span), advance],
            [_it_sink(lo, itn, span), _asg(out, default, span)],
            span,
        )
    )
    return _nm(out, elem, span)


def _fn_ref(lo: Any, fn: ast.expr, span: dict[str, Any], who: str) -> ast.expr:
    """map/filter's callable argument: names and attributes call directly;
    any other expression lowering to a func value is pinned so the
    synthesized element call can name it."""

    if isinstance(fn, (ast.Name, ast.Attribute)):
        return fn
    value = lo._expr(fn)
    if _node_type_kind(value) != "func":
        lo.fail(fn, "PS2003", f"{who} takes a function name or an inline lambda")
    temp = lo._temp("fn")
    tset(lo.locals, temp, _node_type(value))
    lo.prelude.append(_asg(temp, value, span))
    return ast.Name(id=temp, ctx=ast.Load())


def _lambda_params(lo: Any, lam: ast.Lambda, want: int, who: str) -> list[str]:
    args = lam.args
    plain = args.posonlyargs + args.args
    if args.vararg or args.kwarg or args.kwonlyargs or args.defaults or any(args.kw_defaults or []):
        lo.fail(lam, "PS2003", f"a {who} lambda takes plain positional parameters")
    if len(plain) != want:
        lo.fail(lam, "PS2003", f"a {who} lambda takes {want} parameter(s)")
    return [arg.arg for arg in plain]


def _map(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`map(f, xs...)` lowers to the comprehension `[f(x, ...) for x, ... in
    xs|zip(xs...)]` behind an iterator record — the elements materialize
    eagerly, and the result drains once, like CPython's `map`."""

    lo._reject_keywords(node)
    if len(node.args) < 2:
        lo.fail(node, "PS2003", "map takes a function and at least one iterable")
    fn = node.args[0]
    iters = list(node.args[1:])
    if isinstance(fn, ast.Lambda):
        names = _lambda_params(lo, fn, len(iters), "map")
        elt = fn.body
    else:
        names = [lo._temp("mv") for _ in iters]
        func = _fn_ref(lo, fn, span, "map")
        elt = ast.Call(func=func, args=[ast.Name(id=n, ctx=ast.Load()) for n in names], keywords=[])
    target = (
        ast.Name(id=names[0], ctx=ast.Store())
        if len(names) == 1
        else ast.Tuple(elts=[ast.Name(id=n, ctx=ast.Store()) for n in names], ctx=ast.Store())
    )
    iter_node = (
        iters[0] if len(iters) == 1 else ast.Call(func=ast.Name(id="zip", ctx=ast.Load()), args=iters, keywords=[])
    )
    comp = ast.ListComp(
        elt=elt,
        generators=[ast.comprehension(target=target, iter=iter_node, ifs=[], is_async=False)],
    )
    seq = lo._comp(_span_to(node, comp), span, None)
    return _mk_iter(lo, seq, node, span)


def _filter(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`filter(f, xs)` lowers to `[x for x in xs if f(x)]` behind an iterator
    record; `filter(None, xs)` keeps the truthy elements."""

    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "filter takes a function and an iterable")
    fn, xs = node.args
    if isinstance(fn, ast.Lambda):
        names = _lambda_params(lo, fn, 1, "filter")
        var = names[0]
        ifs = [fn.body]
    elif isinstance(fn, ast.Constant) and fn.value is None:
        var = lo._temp("fx")
        ifs = [ast.Name(id=var, ctx=ast.Load())]
    else:
        var = lo._temp("fx")
        func = _fn_ref(lo, fn, span, "filter")
        ifs = [ast.Call(func=func, args=[ast.Name(id=var, ctx=ast.Load())], keywords=[])]
    comp = ast.ListComp(
        elt=ast.Name(id=var, ctx=ast.Load()),
        generators=[ast.comprehension(target=ast.Name(id=var, ctx=ast.Store()), iter=xs, ifs=ifs, is_async=False)],
    )
    seq = lo._comp(_span_to(node, comp), span, None)
    return _mk_iter(lo, seq, node, span)


def _reversed(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`reversed(xs)` is an iterator over the step--1 sequence slice of the
    materialized elements (dict reverses the key list)."""

    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "reversed expects 1 argument(s)")
    source = lo._expr(node.args[0])
    src_t = _node_type(source)
    if _type_kind(src_t) == "list" and not _flag(src_t, "set"):
        seq = source
    elif _type_kind(src_t) == "dict":
        key_t = tacc(src_t, "key")
        if _type_kind(key_t) not in {"int", "str"}:
            lo.fail(node.args[0], "PS2002", "dict keys are int or str")
        seq = lo._abi_call("builtins", "dict.keys", [source], _t_list(key_t), "ps_dict_keys", span)
    elif _type_kind(src_t) in {"str", "bytes"}:
        seq = _elem_list(lo, node, source, span, "rvs")
    else:
        lo.fail(node.args[0], "PS2002", "reversed takes a sequence")
        raise AssertionError("unreachable")
    elem = tacc(_node_type(seq), "elem")
    if _type_kind(elem) == "bool":
        lo.fail(node, "PS2002", "list[bool] is not lowered")
    rev = lo._abi_call(
        "builtins",
        "reversed",
        [seq, _int(0, span), _int(0, span), _int(0, span), _int(0, span), _int(-1, span)],
        _t_list(elem),
        "ps_seq_slice",
        span,
    )
    return _mk_iter(lo, rev, node, span)


def _range_value(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`r = range(n)` as a value: the materialized list of the same items the
    `for i in range(n)` form yields."""

    lo._reject_keywords(node)
    var = lo._temp("rv")
    comp = ast.ListComp(
        elt=ast.Name(id=var, ctx=ast.Load()),
        generators=[ast.comprehension(target=ast.Name(id=var, ctx=ast.Store()), iter=node, ifs=[], is_async=False)],
    )
    return lo._comp(_span_to(node, comp), span, None)


def _enumerate_value(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`e = enumerate(xs)` as a value: an iterator record over the
    materialized (index, item) pairs the for-loop form yields."""

    for kw in node.keywords:
        if kw.arg is None:
            lo.fail(node, "PS2002", kwargs_call_note())
        if kw.arg != "start":
            lo.fail(node, "PS2003", f"enumerate keyword {kw.arg} is not lowered")
    if len(node.args) not in {1, 2}:
        lo.fail(node, "PS2003", "enumerate takes 1 or 2 arguments")
    if len(node.args) == 2 and any(kw.arg == "start" for kw in node.keywords):
        lo.fail(node, "PS2003", "enumerate start given more than once")
    index = lo._temp("ei")
    var = lo._temp("ev")
    comp = ast.ListComp(
        elt=ast.Tuple(
            elts=[ast.Name(id=index, ctx=ast.Load()), ast.Name(id=var, ctx=ast.Load())],
            ctx=ast.Load(),
        ),
        generators=[
            ast.comprehension(
                target=ast.Tuple(
                    elts=[ast.Name(id=index, ctx=ast.Store()), ast.Name(id=var, ctx=ast.Store())],
                    ctx=ast.Store(),
                ),
                iter=node,
                ifs=[],
                is_async=False,
            )
        ],
    )
    seq = lo._comp(_span_to(node, comp), span, None)
    return _mk_iter(lo, seq, node, span)


def _zip_value(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`z = zip(a, b)` as a value: an iterator record over the materialized
    pairs the for-loop form yields."""

    for keyword in node.keywords:
        # strict rides the desugared comprehension: the iteration machinery
        # of the materializing loop reads the same call node.
        if keyword.arg != "strict":
            lo._reject_keywords(node)
    names = [lo._temp("zv") for _ in node.args]
    comp = ast.ListComp(
        elt=ast.Tuple(elts=[ast.Name(id=n, ctx=ast.Load()) for n in names], ctx=ast.Load()),
        generators=[
            ast.comprehension(
                target=ast.Tuple(elts=[ast.Name(id=n, ctx=ast.Store()) for n in names], ctx=ast.Store()),
                iter=node,
                ifs=[],
                is_async=False,
            )
        ],
    )
    seq = lo._comp(_span_to(node, comp), span, None)
    return _mk_iter(lo, seq, node, span)
