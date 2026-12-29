"""asyncio.run, asyncio.sleep and asyncio.gather on compiled coroutine frames.

The event loop is `runtime/ps_loop.c`: run-to-completion over frames whose
field 1 is the resume callable cell (see coro.py). `run` drives one frame and
reads its result; `sleep` arms a timer for the calling frame and suspends it
(the IR pass expands the marker); `gather` queues every frame and drives them
together, then collects the results in argument order.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.coro import GATHER_MARKER, SLEEP_MARKER, TASK_CLASS, WAIT_FOR_MARKER, enabled
from pyscriptc.ir import types_equal
from pyscriptc.restlower._shared import (
    _as_float,
    _asg,
    _call_builtin,
    _class,
    _class_elem,
    _const_bool,
    _const_int,
    _expr_stmt,
    _field,
    _if_stmt,
    _mk_span,
    _nm,
    _node_type,
    _set_field,
    _t_leaf,
    _t_list,
    _type_kind,
    _type_name,
)
from pyscriptc.tacc import tacc, tget, tset
from pyscriptc.tirserde import dict_to_node, dict_to_type


def _frame_of(lo: Any, node: ast.expr, what: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if not enabled():
        lo.fail(node, "PS2001", "coroutines are not lowered")
    value = lo._expr(node)
    typ = _node_type(value)
    name = _type_name(typ)
    if _type_kind(typ) != "class" or not name.startswith("coro."):
        lo.fail(node, "PS2002", f"{what} takes a coroutine, not another value")
    elem = None
    plan = lo._coro_plan_for_frame(name)
    if plan is not None:
        elem = plan.elem
    if elem is None:
        lo.fail(node, "PS2002", f"{what} takes a compiled coroutine call")
    return value, elem


def _run_stmt(lo: Any, span: dict[str, Any], symbol: str, args: list[dict[str, Any]]) -> None:
    call = lo._abi_call("asyncio", "run", args, _t_leaf("none"), symbol, span)
    lo.prelude.append(_expr_stmt(call, span))


def _asyncio_create_task(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: Any = None, attr: str = ""
) -> dict[str, Any]:
    """`asyncio.create_task(coro)`: wrap the coroutine frame in a task.

    The task is a runtime record that outlives a step, so the handle stays
    valid across a suspension. The task starts on the next loop iteration,
    never inline: that is CPython's `create_task` semantics. The handle's
    type is the `Task` class, parameterized by the coroutine's result type,
    so `await task` reads the right shape.
    """
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "asyncio.create_task expects 1 argument(s)")
    lo._reject_keywords(node)
    frame, elem = _frame_of(lo, node.args[0], "asyncio.create_task")
    # Pin the frame: the task wraps one frame object, not a fresh call.
    slot = lo._temp("tsk")
    frame_t = _node_type(frame)
    tset(lo.locals, slot, frame_t)
    lo.prelude.append(_asg(slot, frame, span))
    pinned = _nm(slot, frame_t, span)
    task_t = _class_elem(TASK_CLASS, elem)
    return lo._abi_call("asyncio", "create_task", [pinned], task_t, "ps_task_new", span)


def _asyncio_wait_for(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: Any = None, attr: str = ""
) -> dict[str, Any]:
    """`asyncio.wait_for(aw, timeout)`: run the awaitable under a deadline.

    The awaited coroutine runs as a task, so the deadline can fire while it
    is still running: the loop cancels the task and the awaiting frame
    raises TimeoutError. A task handle is accepted too (CPython's
    `wait_for` takes any awaitable), and the deadline then applies to the
    task the caller already has.
    """
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "asyncio.wait_for expects 2 argument(s)")
    lo._reject_keywords(node)
    delay = _as_float(lo, node, lo._expr(node.args[1]), span, "asyncio.wait_for")
    awaited = lo._expr(node.args[0])
    awaited_t = _node_type(awaited)
    if _type_kind(awaited_t) == "class" and _type_name(awaited_t) == TASK_CLASS:
        # A task handle: the deadline applies to the task the caller holds.
        task_t = awaited_t
        task_slot = lo._temp("wtk")
        tset(lo.locals, task_slot, task_t)
        lo.prelude.append(_asg(task_slot, awaited, span))
    else:
        frame, elem = _frame_of(lo, node.args[0], "asyncio.wait_for")
        # The task wraps one frame object: pin it so the task and the marker
        # name the same coroutine.
        frame_slot = lo._temp("wfr")
        frame_t = _node_type(frame)
        tset(lo.locals, frame_slot, frame_t)
        lo.prelude.append(_asg(frame_slot, frame, span))
        pinned = _nm(frame_slot, frame_t, span)
        task_t = _class_elem(TASK_CLASS, elem)
        task_slot = lo._temp("wtk")
        tset(lo.locals, task_slot, task_t)
        task = lo._abi_call("asyncio", "create_task", [pinned], task_t, "ps_task_new", span)
        lo.prelude.append(_asg(task_slot, task, span))
    task_name = _nm(task_slot, task_t, span)
    call = _call_builtin(WAIT_FOR_MARKER, [task_name, delay], tacc(task_t, "elem"), span)
    tset(call, "wait_for", True)
    return call


def _asyncio_timeout(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: Any = None, attr: str = "timeout"
) -> dict[str, Any]:
    """`asyncio.timeout(delay)` / `asyncio.timeout_at(when)` (issue #1813):
    the boxed deadline parameter. The object is inert until the context
    entry arms it — CPython's shape, where the constructor only records
    the deadline. The async-with dispatch lowers the body around it."""
    if len(node.args) != 1:
        lo.fail(node, "PS2003", f"asyncio.{attr} expects 1 argument(s)")
    lo._reject_keywords(node)
    delay = _as_float(lo, node, lo._expr(node.args[0]), span, f"asyncio.{attr}")
    symbol = "ps_timeout_new_at" if attr == "timeout_at" else "ps_timeout_new"
    return lo._abi_call("asyncio", attr, [delay], _class("AsyncTimeout"), symbol, span)


def _asyncio_run(lo: Any, node: ast.Call, span: dict[str, Any], expect: Any = None, attr: str = "") -> dict[str, Any]:
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "asyncio.run expects 1 argument(s)")
    frame, elem = _frame_of(lo, node.args[0], "asyncio.run")
    # One frame object drives the whole run: pin it so the loop call and the
    # result read cannot allocate two different coroutines.
    slot = lo._temp("run")
    frame_t = _node_type(frame)
    tset(lo.locals, slot, frame_t)
    lo.prelude.append(_asg(slot, frame, span))
    pinned = _nm(slot, frame_t, span)
    _run_stmt(lo, span, "ps_loop_run_root", [pinned])
    # A failure in the root frame is the run's outcome: the loop parks it
    # against the frame instead of reporting it unhandled, and this raise
    # re-throws it here — inside the caller's own try, exactly where
    # CPython's `asyncio.run` propagates it. A clean run parks nothing, so
    # the call falls through.
    _run_stmt(lo, span, "ps_await_raise", [pinned])
    return _field(pinned, ".ps_result", elem, span)


def _asyncio_sleep(lo: Any, node: ast.Call, span: dict[str, Any], expect: Any = None, attr: str = "") -> dict[str, Any]:
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "asyncio.sleep expects 1 argument(s)")
    if not enabled():
        lo.fail(node, "PS2001", "coroutines are not lowered")
    result_expr: dict[str, Any] | None = None
    for kw in node.keywords:
        if kw.arg != "result":
            lo.fail(node, "PS2003", f"asyncio.sleep got an unexpected keyword argument '{kw.arg}'")
        result_expr = lo._expr(kw.value)
    delay = _as_float(lo, node, lo._expr(node.args[0]), span, "asyncio.sleep")
    if lo._coro_current() is None:
        lo.fail(node, "PS2002", "asyncio.sleep is only lowered inside a coroutine")
    args = [delay]
    if result_expr is not None:
        # The value rides as a second marker argument: the frame expansion
        # pins it into the result local before the copy-out, so it survives
        # the suspension like any frame local. `sleep_result` carries the
        # type for the await machinery's temp.
        args.append(result_expr)
    call = _call_builtin(SLEEP_MARKER, args, _t_leaf("none"), span)
    if result_expr is not None:
        tset(call, "sleep_result", _node_type(result_expr))
    return call


def _asyncio_get_running_loop(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: Any = None, attr: str = ""
) -> dict[str, Any]:
    """`asyncio.get_running_loop()`: the opaque handle of the running loop.

    The runtime validates the calling thread. The handle is a per-run record,
    so a worker can hold it across the handoff but cannot resurrect it after
    the run closes.
    """
    lo._reject_keywords(node)
    if node.args:
        lo.fail(node, "PS2003", "asyncio.get_running_loop expects 0 argument(s)")
    return lo._abi_call("asyncio", "get_running_loop", [], _class("AsyncEventLoop"), "ps_loop_handle", span)


def _loop_method(lo: Any, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
    """The reverse bridge's loop method surface."""
    assert isinstance(node.func, ast.Attribute)
    attr = node.func.attr
    if attr == "is_closed":
        lo._reject_keywords(node)
        if node.args:
            lo.fail(node, "PS2003", "AbstractEventLoop.is_closed expects 0 argument(s)")
        return lo._abi_call("asyncio", "loop.is_closed", [receiver], _t_leaf("bool"), "ps_loop_is_closed", span)
    if attr != "call_soon_threadsafe":
        lo.fail(node, "PS2001", f"AbstractEventLoop.{attr} is not lowered")
    lo._reject_keywords(node)
    if not node.args:
        lo.fail(node, "PS2003", "AbstractEventLoop.call_soon_threadsafe expects at least 1 argument(s)")
    target = lo._expr(node.args[0])
    target_type = _node_type(target)
    if _type_kind(target_type) != "func":
        lo.fail(node.args[0], "PS1003", "call_soon_threadsafe callback is a callable")
    ret = tacc(target_type, "return")
    if _type_kind(ret) != "none":
        lo.fail(node.args[0], "PS2002", "call_soon_threadsafe callbacks return None")
    fields = [lo._expr(arg) for arg in node.args[1:]]
    want = tacc(target_type, "params")
    if len(fields) != len(want):
        lo.fail(node, "PS2003", f"call_soon_threadsafe callback expects {len(want)} argument(s)")
    for index, (field, expect_type) in enumerate(zip(fields, want, strict=True)):
        lo._expect(node.args[index + 1], _node_type(field), expect_type, f"call_soon_threadsafe argument {index + 1}")
        if _type_kind(expect_type) not in {"int", "float", "bool", "str", "bytes"}:
            lo.fail(
                node.args[index + 1],
                "PS2002",
                "call_soon_threadsafe arguments are narrowed to scalar, str and bytes values",
            )
    # The callback must be a void env-first call on the loop thread. Bind the
    # arguments into a partial-style closure exactly like a thread target;
    # because the remaining parameter list is empty and the return is None,
    # the runtime's `void (*)(void *)` invocation is the right ABI.
    bound = want[: len(fields)]
    env: list[_ir.EnvItem] = [_ir.EnvItem(dict_to_node(field), dict_to_type(_node_type(field))) for field in fields]
    env.append(_ir.EnvItem(dict_to_node(target), dict_to_type(target_type)))
    closure = _ir.closure(
        "ps.loopcb",
        env,
        _ir.t_func([], dict_to_type(ret)),
        _mk_span(span),
        stub=_ir.Stub([dict_to_type(param) for param in bound], [], dict_to_type(ret)),
    )
    call = lo._abi_call(
        "asyncio", "loop.call_soon_threadsafe", [receiver], _t_leaf("none"), "ps_loop_call_threadsafe", span
    )
    tset(call, "thread", {"closure": closure})
    return call


def _run_coroutine_threadsafe(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: Any = None, attr: str = ""
) -> dict[str, Any]:
    """`asyncio.run_coroutine_threadsafe(coro, loop)`.

    The producer thread evaluates the coroutine object and enqueues it. Only
    the loop thread turns it into a task. The future narrows cross-thread
    result ownership to scalar and str/bytes results; containers and class
    instances still need the ownership proof the memory model requires.
    """
    if len(node.args) > 2:
        lo.fail(node, "PS2003", "asyncio.run_coroutine_threadsafe expects 2 argument(s)")
    coro_arg: ast.expr | None = node.args[0] if node.args else None
    loop_arg: ast.expr | None = node.args[1] if len(node.args) > 1 else None
    for keyword in node.keywords:
        if keyword.arg == "coro" and coro_arg is None:
            coro_arg = keyword.value
        elif keyword.arg == "loop" and loop_arg is None:
            loop_arg = keyword.value
        else:
            lo.fail(node, "PS2003", "asyncio.run_coroutine_threadsafe expects 2 argument(s)")
    if coro_arg is None or loop_arg is None:
        lo.fail(node, "PS2003", "asyncio.run_coroutine_threadsafe expects 2 argument(s)")
    frame, elem = _frame_of(lo, coro_arg, "asyncio.run_coroutine_threadsafe")
    loop = lo._expr(loop_arg)
    loop_t = _node_type(loop)
    if _type_kind(loop_t) != "class" or tget(loop_t, "name") != "AsyncEventLoop":
        lo._expect(loop_arg, loop_t, _class("AsyncEventLoop"), "asyncio.run_coroutine_threadsafe loop")
    elem_kind = _type_kind(elem)
    if elem_kind not in {"none", "int", "float", "bool", "str", "bytes"}:
        lo.fail(
            coro_arg,
            "PS2002",
            "asyncio.run_coroutine_threadsafe results are narrowed to None, scalar, str and bytes values",
        )
    frame_slot = lo._temp("rct")
    frame_t = _node_type(frame)
    tset(lo.locals, frame_slot, frame_t)
    lo.prelude.append(_asg(frame_slot, frame, span))
    pinned_frame = _nm(frame_slot, frame_t, span)
    from pyscriptc.emit._ir import _elem_size

    result_size = _elem_size(elem) if elem_kind != "none" else 0
    retain = 1 if elem_kind in {"str", "bytes"} else 0
    future_t = _class_elem("ConcurrentFuture", elem)
    future = lo._abi_call(
        "asyncio",
        "run_coroutine_threadsafe.future",
        [_const_int(result_size, span), _const_int(retain, span)],
        future_t,
        "ps_cfuture_new",
        span,
    )
    future_slot = lo._temp("ctf")
    tset(lo.locals, future_slot, future_t)
    lo.prelude.append(_asg(future_slot, future, span))
    pinned_future = _nm(future_slot, future_t, span)
    submit = lo._abi_call(
        "asyncio",
        "run_coroutine_threadsafe",
        [loop, pinned_frame, pinned_future],
        _t_leaf("none"),
        "ps_loop_submit_coroutine",
        span,
    )
    lo.prelude.append(_expr_stmt(submit, span))
    return pinned_future


def _future_timeout_arg(lo: Any, node: ast.Call, what: str) -> ast.expr | None:
    """The one optional `timeout` argument of a concurrent future reader.

    CPython accepts it positionally or by keyword. Anything beyond that is
    outside the narrowed surface and keeps the ordinary arity fence."""
    timeout_arg: ast.expr | None = node.args[0] if node.args else None
    for keyword in node.keywords:
        if keyword.arg != "timeout" or timeout_arg is not None:
            lo.fail(node, "PS2003", f"Future.{what} expects at most 1 argument(s)")
        timeout_arg = keyword.value
    return timeout_arg


def _cfuture_method(lo: Any, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
    """The narrowed `concurrent.futures.Future` surface."""
    assert isinstance(node.func, ast.Attribute)
    attr = node.func.attr
    elem = tacc(_node_type(receiver), "elem")
    if attr in {"done", "cancelled", "cancel"}:
        lo._reject_keywords(node)
        if node.args:
            lo.fail(node, "PS2003", f"Future.{attr} expects 0 argument(s)")
        return lo._abi_call("asyncio", f"cfuture.{attr}", [receiver], _t_leaf("bool"), f"ps_cfuture_{attr}", span)
    if attr == "result":
        if len(node.args) > 1:
            lo.fail(node, "PS2003", "Future.result expects at most 1 argument(s)")
        timeout_arg = _future_timeout_arg(lo, node, "result")
        if timeout_arg is not None:
            timeout_node = lo._expr(timeout_arg)
            if _type_kind(_node_type(timeout_node)) == "none":
                return lo._abi_call("asyncio", "cfuture.result", [receiver], elem, "ps_cfuture_result_wait", span)
            timeout = _as_float(lo, node, timeout_node, span, "Future.result")
            return lo._abi_call("asyncio", "cfuture.result", [receiver, timeout], elem, "ps_cfuture_result", span)
        return lo._abi_call("asyncio", "cfuture.result", [receiver], elem, "ps_cfuture_result_wait", span)
    if attr == "exception":
        if len(node.args) > 1:
            lo.fail(node, "PS2003", "Future.exception expects at most 1 argument(s)")
        timeout_arg = _future_timeout_arg(lo, node, "exception")
        exc_t = {"kind": "exc"}
        opt_t = lo._opt_type(exc_t, node)
        res = lo._opt_box(None, opt_t, span)
        dest = tacc(res, "id")
        if timeout_arg is not None:
            timeout_node = lo._expr(timeout_arg)
            if _type_kind(_node_type(timeout_node)) == "none":
                hit = lo._abi_call(
                    "asyncio", "cfuture.exception", [receiver], _t_leaf("bool"), "ps_cfuture_exception_wait_all", span
                )
            else:
                timeout = _as_float(lo, node, timeout_node, span, "Future.exception")
                hit = lo._abi_call(
                    "asyncio",
                    "cfuture.exception",
                    [receiver, timeout],
                    _t_leaf("bool"),
                    "ps_cfuture_exception_wait",
                    span,
                )
        else:
            hit = lo._abi_call(
                "asyncio", "cfuture.exception", [receiver], _t_leaf("bool"), "ps_cfuture_exception_wait_all", span
            )
        value = lo._abi_call(
            "asyncio", "cfuture.exception.value", [receiver], exc_t, "ps_cfuture_exception_value", span
        )
        box = _nm(dest, opt_t, span)
        lo.prelude.append(
            _if_stmt(
                hit,
                [
                    _set_field(box, "_tag", _const_bool(True, span), span),
                    _set_field(_nm(dest, opt_t, span), "_val", value, span),
                ],
                [],
                span,
            )
        )
        return res
    lo.fail(node, "PS2001", f"Future.{attr} is not lowered")
    raise AssertionError("unreachable")


def _task_method(lo: Any, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
    """Method dispatch for a task handle: `done()`, `result()`, `cancel()` and
    `cancelled()`."""
    assert isinstance(node.func, ast.Attribute)
    attr = node.func.attr
    elem = tacc(_node_type(receiver), "elem")

    if attr == "done":
        lo._reject_keywords(node)
        if node.args:
            lo.fail(node, "PS2003", "Task.done expects 0 argument(s)")
        return lo._abi_call("asyncio", "task.done", [receiver], _t_leaf("bool"), "ps_task_done", span)
    if attr == "result":
        lo._reject_keywords(node)
        if node.args:
            lo.fail(node, "PS2003", "Task.result expects 0 argument(s)")
        # Same symbol as the await's read: the emitter hands back the value
        # out of the task's frame, at the element size `elem` carries.
        return lo._abi_call("asyncio", "task.result", [receiver], elem, "ps_task_result", span)
    if attr == "cancel":
        lo._reject_keywords(node)
        if node.args:
            lo.fail(node, "PS2003", "Task.cancel expects 0 argument(s)")
        # CPython's cancel returns True when the cancel landed (the task was
        # not already done), False otherwise.
        return lo._abi_call("asyncio", "task.cancel", [receiver], _t_leaf("bool"), "ps_task_cancel", span)
    if attr == "cancelled":
        lo._reject_keywords(node)
        if node.args:
            lo.fail(node, "PS2003", "Task.cancelled expects 0 argument(s)")
        return lo._abi_call("asyncio", "task.cancelled", [receiver], _t_leaf("bool"), "ps_task_cancelled", span)
    lo.fail(node, "PS2001", f"Task.{attr} is not lowered")
    raise AssertionError("unreachable")


def _asyncio_gather(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: Any = None, attr: str = ""
) -> dict[str, Any]:
    """`await asyncio.gather(c1, ...)`: the children run as tasks on the
    shared loop and the awaiting frame parks on all of them (issue #1812).

    The gather never drives the loop itself: the frames are ordinary tasks
    the running loop already owns, so a task created before the gather keeps
    its handle across it, and the awaiter is a real suspension — cancel
    delivery, deadlines and timeouts compose through it exactly the way
    they compose through `await task`.
    """
    if not node.args:
        lo.fail(node, "PS2003", "asyncio.gather expects at least 1 argument(s)")
    if lo._coro_current() is None:
        # CPython's gather outside a running loop raises RuntimeError on the
        # spot; the compositional lowering needs a frame to park, so the
        # module-level shape fences rather than diverging.
        lo.fail(node, "PS2002", "asyncio.gather is only lowered inside a coroutine")
    # `return_exceptions=True` changes what CPython's gather answers (the
    # exceptions land in the list instead of propagating), so accepting the
    # keyword and dropping it would answer a list of results where CPython
    # answers a list with exceptions in it. The runtime has no exception
    # slot in the result cells, so the keyword fences. The default
    # (`False`, the behavior the subset lowers) is accepted.
    for keyword in node.keywords:
        if keyword.arg == "return_exceptions":
            if not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False):
                lo.fail(keyword.value, "PS2003", "asyncio.gather return_exceptions is not lowered")
            node.keywords = [kw for kw in node.keywords if kw.arg != "return_exceptions"]
    lo._reject_keywords(node)
    tasks: list[dict[str, Any]] = []
    elem: dict[str, Any] | None = None
    for arg in node.args:
        frame, frame_elem = _frame_of(lo, arg, "asyncio.gather")
        if elem is None:
            elem = frame_elem
        elif not types_equal(elem, frame_elem):
            lo.fail(arg, "PS2002", "asyncio.gather takes coroutines of one result type")
        # Pin the frame so the task wraps one coroutine object, and pin the
        # task so the arm calls and the result reads name the same child.
        frame_slot = lo._temp("gfr")
        frame_t = _node_type(frame)
        tset(lo.locals, frame_slot, frame_t)
        lo.prelude.append(_asg(frame_slot, frame, span))
        task_t = _class_elem(TASK_CLASS, frame_elem)
        task_slot = lo._temp("gtk")
        tset(lo.locals, task_slot, task_t)
        task = lo._abi_call("asyncio", "create_task", [_nm(frame_slot, frame_t, span)], task_t, "ps_task_new", span)
        lo.prelude.append(_asg(task_slot, task, span))
        tasks.append(_nm(task_slot, task_t, span))
    assert elem is not None
    # The marker carries the operand tasks; the coro pass expands it into
    # the park-and-scan suspension. The awaited value is the list of the
    # per-child result temps the continuation assigns (issue #1278 keeps
    # the argument order), and the checker reads the same list.
    call = _call_builtin(GATHER_MARKER, tasks, _t_list(elem), span)
    tset(call, "gather", True)
    return call
