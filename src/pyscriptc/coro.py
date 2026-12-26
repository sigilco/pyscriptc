"""Resumable functions: generators and `async def` coroutines.

Design: `.agents/docs/design/coroutine-lowering.md` and the async design
notes (stackless state
machines in existing IR, no new IR kinds). Two halves live here:

- `CoroMixin`: lower-time hooks mixed into `Lowerer`. A module-level
  generator gets an outward signature that returns its frame class
  (`gen.<name>`, with `__iter__`/`__next__`), so `for x in g()` lowers through
  the existing `_for_dunder` path. Its body lowers as a `None` function in
  which each `yield v` statement becomes a suspend marker: an `expr` statement
  calling the builtin `__ps_yield__`.
- `lower_resumables`: the IR-to-IR pass. It turns each marked function into a
  frame class plus a wrapper that allocates the frame. The resume method
  copies frame fields into locals, re-enters the structured body through
  guards (`if`/`while` re-entry without re-evaluating their conditions), and
  copies locals back to the frame at each suspension. The output uses only
  existing IR kinds, so `llvm.py` and every IR hash of a
  program without generators are unchanged.

A coroutine is the second `_Kind`: the marker is `__ps_await__`, the resume
method is `resume(self) -> int` (0 pending, 1 done) and the frame carries a
`result` field; the guard transform is shared.

Await protocol. `await g()` lowers to a marker call `__ps_await__(child)`
whose argument is the awaited frame. The IR pass rewrites the marker into
the poll loop: the parent stores the child frame in a local, calls
`child.resume()`, and suspends with status 0 while the child is pending. On
resume the parent re-polls the same child and, once it reports done, reads
the child's `result` field into the awaited value. A coroutine body ends with
`return v`, which the pass turns into `self.result = v; return 1`.

The event loop lives in the C runtime (`runtime/ps_loop.c`): a task list, a
run-to-completion driver and a monotonic clock. `asyncio.run(coro)` wraps the
root frame in a task and drives it; `asyncio.gather` wraps several frames in
tasks and drives them together, so the children interleave exactly like
CPython's.

Scope today: module-level generators annotated `Iterator[T]`, `Iterable[T]` or
`Generator[T]`/`Generator[T, S, R]`, module-level `async def` coroutines with
a return annotation, `yield v` and `yield from <iterable>` as statements, a
bare `yield` (the element type has to accept None), `return v` in a generator
(the value rides in the frame; CPython's `StopIteration.value` is not read
back), yields under `if`/`while`/`for`, yields inside `with` (the block
desugars into a `try` and the suspension skips the `__exit__` half),
`await <coroutine call>` as a statement or the whole value of an assignment,
`asyncio.run`, `asyncio.sleep` and `asyncio.gather`. `@contextmanager` (module level, on a
method, and in package units) lowers to a `cm.<name>` wrapper whose
`__enter__`/`__exit__` drive the generator frame. A suspension inside
`try`/`except`/`else`/`finally` lowers: the guard transform re-enters the
try, the `finally` is guarded by the suspension, and an `except` body that
suspends keeps the exception it caught in the frame (`ps_exc_restore` puts it
back on the resume). An `await` inside a `with` lowers too: the `with`
desugars into a `try`, and the guard transform handles that shape. A child
coroutine that raises after a suspension reaches its awaiter: the loop parks
the exception against the child frame and the awaiter re-raises it at its
own await point, so a `try` around the await sees it. Not yet: nested or
generic resumables, `contextmanager` used as a call, `yield from`
expressions (send delegation).

Async generators lower: an `async def` with yields annotated
`AsyncIterator[T]`/`AsyncIterable[T]`/`AsyncGenerator[T, None]` is the
hybrid frame — awaits park like a coroutine's, a yield answers the round's
`await gen.__anext__()` with the value in `.ps_result` through the consume
protocol (`.ps_yready`), and completion raises StopAsyncIteration into the
consumer's await. Not yet for them: methods on classes, asend/athrow/aclose,
cross-unit frames.
`PYSC_CORO=0` turns the lowering off (generators and coroutines fence as
before).
"""

from __future__ import annotations

import ast
import copy
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc._irnode import Handler, IrNode, Span
from pyscriptc.builtins import EXCEPTIONS, RESERVED_EXCEPTIONS
from pyscriptc.errors import span_of
from pyscriptc.tacc import tacc, tget, thas, titems, tset
from pyscriptc.tirserde import dict_to_node, dict_to_span, dict_to_type, node_to_dict

YIELD_MARKER = "__ps_yield__"
AWAIT_MARKER = "__ps_await__"
# `await task` on a task handle (asyncio.create_task): the loop parks the
# frame on the task's waiter list instead of polling a child frame.
AWAIT_TASK_MARKER = "__ps_await_task__"
# `await asyncio.wait_for(coro, delay)`: the coro runs as a task under a
# deadline; on expiry the awaiting frame raises TimeoutError.
WAIT_FOR_MARKER = "__ps_wait_for__"
# `await asyncio.gather(c1, ...)`: the operands are tasks the awaiting
# frame parks on; the scan expansion reads every argument (issue #1812).
GATHER_MARKER = "__ps_gather__"
# `await lock.acquire()`, `await event.wait()`, `await queue.get()`: the
# primitive parks the running task when it cannot serve the call right
# away, and the loop re-queues that task when the primitive releases it.
PRIM_MARKER = "__ps_await_prim__"
# `await asyncio.to_thread(fn, ...)`: the callable runs on a worker thread
# and the awaiting frame parks until the worker marks the call done.
THREAD_MARKER = "__ps_await_thread__"
# `await proc.wait()` on an asyncio subprocess: the frame parks until the
# loop's pump reaps the child, then reads the exit code out of the record.
PROC_MARKER = "__ps_await_proc__"
SLEEP_MARKER = "__ps_sleep__"
RETURN_MARKER = "__ps_return__"
STATE = ".ps_state"
RESULT = ".ps_result"
YREADY = ".ps_yready"
# The value a generator's `return v` carries. CPython hands it to the
# `yield from` that drains the generator as `StopIteration.value`; the
# statement-form `yield from` this subset lowers discards it, so the value
# rides in the frame until then.
STOP = ".ps_stop"
TASK = ".ps_task"
SELF = ".ps_self"
RESUME = ".ps_rs"
SEND = ".ps_send"
GEN = ".ps_gen"
VALUE = ".ps_val"
# The exception code a `throw`/`close` injects at the next resume (G2b,
# issue #438). 0 spells "no injection". The resume raises the code inside
# its own body, so the generator's live `try` outline catches it the way
# CPython's frame does, and a code nothing catches propagates out of the
# `throw`/`close` call site.
THROW = ".ps_throw"
# CPython's sentinel: a generator that catches GeneratorExit and yields
# again raises RuntimeError("generator raised StopIteration" is the close
# variant's wording is "generator ignored GeneratorExit").
GENEXIT_IGNORED = "generator ignored GeneratorExit"
# The task handle class (asyncio.create_task). A class type with `elem`: the
# coroutine's result type, so `task.result()` reads the right shape.
TASK_CLASS = "Task"
AWAIT_RESULT_PREFIX = ".ps_awv_"
DONE = -1
PENDING = 0
COMPLETE = 1
# The poll's third outcome: the child raised. The loop parks the exception
# against the child frame and the awaiter re-raises it in its own body.
FAILED = 2

# A hybrid frame's yield answers ROUND, not COMPLETE: the round produced its
# value but the frame lives on. The distinction is what lets the loop assert
# the zombie-class invariant — a COMPLETE report must mean the terminal
# state, which only holds if round completions never report it (#1746).
ROUND = 4
# The task await's fourth outcome: the task was cancelled, so the awaiting
# frame raises CancelledError instead of reading a result. It is distinct
# from FAILED so one park call can carry both.
CANCELLED = 3
# The exception a suspended `except` body keeps in its frame. Python holds one
# exception per generator frame, so the frame carries it across the
# suspension and the runtime puts it back on the resume.
EXC = ".ps_exc"

_INT = {"kind": "int"}
_BOOL = {"kind": "bool"}
_NONE = {"kind": "none"}
_FLOAT = {"kind": "float"}
# The exception a generator frame keeps across a suspension.
_EXC = {"kind": "exc"}
# The runtime symbol each cooperative primitive operation parks on. The
# operation rides on the marker, so the pass picks the symbol from it.
_PRIM_SYMBOLS: dict[str, str] = {
    "lock_acquire": "ps_alock_acquire",
    "event_wait": "ps_aevent_wait",
    "sem_acquire": "ps_asem_acquire",
    "queue_get": "ps_aqueue_take",
    # The stream read (issue #1281): the socket has bytes or the task
    # parks on the descriptor. The bytes themselves come out of the
    # record on the reader call the lowerer emits after the marker.
    "stream_read": "ps_stream_park",
    # The open_connection connect (#177): the handshake is non-blocking,
    # so the park waits the descriptor writable and the refusal surfaces
    # as the connect's own errno-classed raise.
    "stream_connect": "ps_stream_connect_park",
    # The server accept (issue #1281, slice 2): the listen socket has a
    # peer or the task parks on the listen descriptor. The peer comes out
    # of the record on the accepted call the lowerer emits after the
    # marker, and the callback call is the compiled code after that.
    "server_accept": "ps_server_park",
}
# The resume shim's outward type: every coroutine's callable cell carries it.
_RESUME_FUNC = {"kind": "func", "params": [{"kind": "class", "name": "@frame"}], "return": {"kind": "int"}}
_GENERATOR_FORMS = {"Iterator", "Iterable", "Generator"}
_ASYNC_GENERATOR_FORMS = {"AsyncIterator", "AsyncIterable", "AsyncGenerator"}


class CoroError(Exception):
    """A resumable body shape the pass does not lower yet (becomes a PS2002 fence)."""

    def __init__(self, message: str, span: dict[str, Any]) -> None:
        super().__init__(message)
        self.message = message
        self.span = span


@dataclass
class FramePlan:
    """What the lowerer decided for one resumable function."""

    kind: str  # "generator", "coroutine" or "contextmanager"
    function: str
    frame: str
    elem: dict[str, Any]  # yield element (generator) or return value (coroutine)
    params: list[dict[str, Any]] = field(default_factory=list)
    ir_name: str = ""  # the wrapper's IR name (`pkg.mod.g` in a package unit)
    send: dict[str, Any] = field(default_factory=lambda: dict(_NONE))  # the Generator[T, S, R] send type
    manager: str = ""  # `@contextmanager` wrapper class (`cm.<name>`), "" for a plain generator
    ret: dict[str, Any] = field(default_factory=lambda: dict(_NONE))  # the Generator[T, S, R] return type
    lifted: bool = False  # G3b: the plan drives a nested def's env-first closure, not a module function


def enabled() -> bool:
    return tget(os.environ, "PYSC_CORO", "1") != "0"


def is_generator(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in _own_nodes(fn.body))


def is_contextmanager(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True when the function carries a sync `@contextmanager` decorator.

    The decorator is recognised by name only: `contextmanager` or
    `contextlib.contextmanager`. The lowerer checks the import binding, so
    a local function named `contextmanager` is not mistaken for the stdlib
    one.
    """
    if isinstance(fn, ast.AsyncFunctionDef):
        return False
    for dec in fn.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "contextmanager":
            return True
        if isinstance(dec, ast.Attribute) and dec.attr == "contextmanager":
            return True
    return False


def _own_nodes(body: list[ast.stmt]) -> Iterator[ast.AST]:
    """Every node of a function body, not descending into nested scopes."""
    stack: list[ast.AST] = list(reversed(body))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _tag_owners(tree: ast.Module) -> None:
    """Record, on every nested def, whether its owner chain holds a class.

    `_lift_nested` reads the tags: a generator def whose immediate owner is a
    class body plans through the generator-method path; one owned by a
    function (with no class in between and no enclosing resumable) is the
    G3b lift. Only the nested-in-function shape lifts; a generator def
    inside a class inside a function plans in its class scope first (the
    same method table a class-level method uses), and a deeper nesting
    keeps the standing fence. Tags ride attributes the pass clears after
    the signature pass, so no compiled artifact carries them.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for stmt in node.body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    stmt._g3b_owners = ("class",)  # type: ignore[attr-defined]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            has_class = any(isinstance(item, ast.ClassDef) for item in _own_nodes(node.body))
            for stmt in node.body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    stmt._g3b_owners = ("class",) if has_class else ("fn",)  # type: ignore[attr-defined]


def _lift_nested(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, coro_kind: str
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    """The nested resumable to plan in the enclosing module's scope, or None.

    A generator `def` nested inside a non-resumable enclosing function is the
    G3b lift: the nested body keeps its own AST (parameters, annotations,
    decorators), the plan is keyed `outer.inner` (the same key shape a
    generator method uses), and `_coro_plan_lifted` synthesizes the
    environment-first wrapper that allocates the frame and hands out the
    captured names through the closure env. A generator method (the owner is
    a class body) and a module function plan in their own scope paths, so
    only the nested-in-function shape reaches here.
    """
    if fn.decorator_list:
        return None
    parents = getattr(fn, "_g3b_owners", None)
    if not parents:
        return None
    # The immediate owner is a class body: the method path plans it.
    if parents[-1] == "class":
        return None
    if not (is_generator(fn) or isinstance(fn, ast.AsyncFunctionDef)):
        return None
    return fn


def _shape_error(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[ast.AST, str] | None:
    """The first body construct outside today's resumable scope, or None.

    A `with` block is not a fence any more: every `with` the lowerer
    supports desugars into a `try` before the guard transform sees it, and
    the suspension inside that try skips the `__exit__` half (the emitter's
    flow code 2), so the guard transform handles the shape unchanged.
    `in_with` still tracks the one shape the desugar cannot carry: a
    `return` inside a `with`.
    """

    coroutine = isinstance(fn, ast.AsyncFunctionDef)

    def visit(stmts: list[ast.stmt], in_try: bool, in_with: bool) -> tuple[ast.AST, str] | None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if isinstance(stmt, ast.ClassDef):
                    return stmt, "a nested def or class in a resumable is not lowered yet"
                # G3b: a generator def nested inside a plain function lifts
                # to the enclosing module's scope (the plan path), and its
                # own shape check runs when the pass plans it. A nested def
                # inside a *resumable* (this fn carries yield and the nested
                # one is a plain def) is still outside the scope: the body
                # is re-entered through the frame, and a plain nested def
                # binds there today only through the closure path the
                # resumable body does not lower. A generator def inside a
                # resumable keeps the fence for the same reason: the
                # resumable's body is re-entered through its frame, and the
                # nested generator's closure env has no home there yet.
                if getattr(stmt, "_g3b_owners", None) == ("fn",) and is_generator(stmt) and not is_generator(fn):
                    continue
                return stmt, "a nested def or class in a resumable is not lowered yet"
            if isinstance(stmt, ast.Return):
                if in_try or in_with:
                    return stmt, "return inside try or with in a resumable is not lowered yet"
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, (ast.Yield, ast.YieldFrom)):
                inner = [stmt.value.value] if stmt.value.value is not None else []
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)) and isinstance(stmt.value, ast.Yield):
                # `x = yield v` / `x: T = yield v`: send support. Only the
                # plain single-name form; anything else stays fenced below.
                target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
                if not isinstance(target, ast.Name):
                    return stmt, "yield as an expression (send) is not lowered yet"
                inner = [stmt.value.value] if stmt.value.value is not None else []
            else:
                inner = [child for child in ast.iter_child_nodes(stmt) if isinstance(child, ast.expr)]
            for expr in inner:
                for node in ast.walk(expr):
                    if isinstance(node, (ast.Yield, ast.YieldFrom)):
                        return node, "yield as an expression (send) is not lowered yet"
                    if isinstance(node, ast.Await):
                        if not coroutine:
                            return node, "await outside an async function is not lowered"
                    if isinstance(node, ast.Lambda):
                        return node, "a lambda in a resumable is not lowered yet"
            nested_try = in_try or isinstance(stmt, (ast.Try, ast.TryStar))
            nested_with = in_with or isinstance(stmt, (ast.With, ast.AsyncWith))
            for name in ("body", "orelse", "finalbody"):
                block = getattr(stmt, name, None)
                if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
                    found = visit(block, nested_try, nested_with)
                    if found:
                        return found
            for handler in getattr(stmt, "handlers", []) or []:
                found = visit(handler.body, True, nested_with)
                if found:
                    return found
            for case in getattr(stmt, "cases", []) or []:
                found = visit(case.body, in_try, in_with)
                if found:
                    return found
        return None

    return visit(fn.body, False, False)


class CoroMixin:
    """Lower-time hooks. `Lowerer.module` calls `_coro_signature`,
    `_coro_body_sig` and `_coro_finish`; `_stmt_core` is extended here."""

    def _is_coro_contextmanager(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        """True when the function carries the stdlib `@contextmanager`.

        The name alone is not enough: a local function named
        `contextmanager` is not the stdlib one. The lowerer's
        `_is_contextmanager_deco` resolves the import binding, so it is
        the check that counts; the name-only helper is the fallback for
        the plain AST use.
        """
        check = getattr(self, "_is_contextmanager_deco", None)
        if check is not None:
            return bool(check(fn))
        return is_contextmanager(fn)

    def _coro_plans(self) -> dict[str, FramePlan]:
        return self.__dict__.setdefault("_coro_plan_table", {})

    def _coro_signature(
        self, fn: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        """The outward signature of a module-level resumable, or None for any
        other function (the caller then uses `_signature` as before).

        A decorated generator (`@deco def g(...)` where `deco` is neither the
        stdlib `@contextmanager` nor an erased/synthesis decorator) keeps the
        G3b plan path: the frame plan registers and the outward signature is
        the closure's func type (params to `Iterator[elem]`), so the deferred
        decorator pass applies the pass-through wrap to the frame-returning
        closure exactly the way it wraps a plain function. A decorated
        coroutine, or a generator under a decorator the wrap pass cannot
        type, falls through: the caller's own paths fence or erase it.
        """
        if not enabled():
            return None
        coroutine = isinstance(fn, ast.AsyncFunctionDef)
        if fn.decorator_list and not self._is_coro_contextmanager(fn):
            # A non-`contextmanager` decorator on a resumable: G3b plans a
            # generator through the pass-through decorator path (the wrap
            # pass applies to the frame-returning closure); a decorated
            # coroutine and a reserved decorator (`property` and friends)
            # keep the caller's paths.
            if coroutine or len(fn.decorator_list) > 1 or self._decorator_is_reserved(fn) or not is_generator(fn):
                return None
            _, _elem, params = self._coro_plan_module(fn)
            # The outward type is the plain generator's: the closure value
            # the global binds returns the frame, and the decorator wrap
            # proves its parameter against that shape (the pass-through
            # narrowing in `_apply_decorator`).
            plan = self._coro_plans()[fn.name]
            return (params, {"kind": "class", "name": plan.frame})
        if self.cataloguing and not (is_generator(fn) or isinstance(fn, ast.AsyncFunctionDef)):
            return None
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or not (
            is_generator(fn) or isinstance(fn, ast.AsyncFunctionDef)
        ):
            return None
        coroutine = isinstance(fn, ast.AsyncFunctionDef)
        async_gen = coroutine and is_generator(fn)
        if async_gen:
            elem, send = self._coro_async_gen_elem(fn)
            ret = dict(_NONE)
        elif coroutine:
            elem = self._coro_result(fn)
            send = dict(_NONE)
            ret = dict(_NONE)
        else:
            elem, send, ret = self._coro_types(fn)
        shape = _shape_error(fn)
        if shape is not None:
            self.fail(shape[0], "PS2002", shape[1])
        plain = copy.copy(fn)
        plain.decorator_list = []
        plain.returns = ast.Constant(value=None)
        params, _ = self._signature(plain, None, "method")
        from pyscriptc.lower._core import _has_typevar

        if _has_typevar(elem) or any(_has_typevar(tacc(param, "type")) for param in params):
            self.fail(fn, "PS2002", "a generic resumable is not lowered yet")
        frame = f"{'coro' if coroutine else 'gen'}.{fn.name}"
        frame_t = {"kind": "class", "name": frame}
        self_t = [{"name": "self", "type": frame_t}]
        if async_gen:
            methods = {
                "resume": (self_t, _INT),
                "__aiter__": (self_t, frame_t),
                "__anext__": (self_t, frame_t),
                "_ps_aclose": (self_t, frame_t),
                **(
                    {"asend": (self_t + [{"name": ".ps_value", "type": send}], frame_t)}
                    if tget(send, "kind") != "none"
                    else {}
                ),
            }
        elif coroutine:
            methods = {"resume": (self_t, _INT)}
        else:
            methods = {
                "__iter__": (self_t, frame_t),
                "__next__": (self_t, elem),
                "close": (self_t, _NONE),
                # G2b (issue #438): `throw(code)` resumes the frame with the
                # exception code pending. The code is an int (the call site
                # resolves the exception class to its code).
                "throw": (self_t + [{"name": ".ps_code", "type": _INT}], elem),
            }
            if tget(send, "kind") != "none":
                tset(methods, "send", (self_t + [{"name": ".ps_value", "type": send}], elem))
        tset(
            self.classes,
            frame,
            {
                "fields": [],
                "own_fields": [],
                "methods": methods,
                "method_kind": {},
                "method_owner": {},
                "base": None,
                "coro": "async_generator" if async_gen else "coroutine" if coroutine else "generator",
                "coro_elem": copy.deepcopy(elem),
            },
        )
        self.known_classes.add(frame)
        manager = ""
        outward = frame_t
        if self._is_coro_contextmanager(fn):
            # `@contextmanager`: the function returns a context manager, not
            # the generator frame. The wrapper allocates the frame, hands it
            # to a `cm.<name>` object, and the `with` statement drives that
            # object through `__enter__`/`__exit__`.
            manager = f"cm.{fn.name}"
            outward = {"kind": "class", "name": manager}
            opt_str = self._opt_type({"kind": "str"}, fn)
            opt_exc = self._opt_type({"kind": "exc"}, fn)
            tset(
                self.classes,
                manager,
                {
                    "fields": [],
                    "own_fields": [],
                    "methods": {
                        "__enter__": (self_t, elem),
                        "__exit__": (
                            self_t
                            + [
                                {"name": ".ps_exc_type", "type": opt_str},
                                {"name": ".ps_exc_value", "type": opt_exc},
                                {"name": ".ps_exc_tb", "type": opt_str},
                            ],
                            _BOOL,
                        ),
                    },
                    "method_kind": {},
                    "method_owner": {},
                    "base": None,
                    "coro": "contextmanager",
                },
            )
            self.known_classes.add(manager)
        self._coro_plans()[fn.name] = FramePlan(
            "async_generator" if async_gen else "coroutine" if coroutine else "generator",
            fn.name,
            frame,
            elem,
            params,
            self._ir_name(fn.name),
            send,
            manager,
            ret,
        )
        return params, outward

    def _coro_result(self, fn: ast.AsyncFunctionDef) -> dict[str, Any]:
        """A coroutine's result type is its return annotation."""
        if fn.returns is None:
            self.fail(fn, "PS1001", f"{fn.name} needs a return annotation")
        return self._annotation(fn.returns)

    def _coro_async_gen_elem(self, fn: ast.AsyncFunctionDef) -> dict[str, Any]:
        """The yield element and send type of an async generator:
        `AsyncIterator[T]`/`AsyncIterable[T]` yield T and send None;
        `AsyncGenerator[T, S]` yields T and sends S."""
        ann = fn.returns
        if ann is None or not isinstance(ann, ast.Subscript):
            self.fail(
                fn,
                "PS1001",
                f"the async generator {fn.name} needs an annotation: "
                "AsyncIterator[T], AsyncIterable[T] or AsyncGenerator[T, S]",
            )
        form = self._typing_alias(ann.value)
        if form not in _ASYNC_GENERATOR_FORMS:
            self.fail(
                ann,
                "PS1001",
                "the async generator annotation must be AsyncIterator[T], AsyncIterable[T] or AsyncGenerator[T, S]",
            )
        args = list(ann.slice.elts) if isinstance(ann.slice, ast.Tuple) else [ann.slice]
        send: dict[str, Any] = dict(_NONE)
        if form == "AsyncGenerator":
            if len(args) != 2:
                self.fail(ann, "PS1001", "AsyncGenerator is AsyncGenerator[T, S]")
            if not (isinstance(args[1], ast.Constant) and args[1].value is None):
                send = self._annotation(args[1])
        elif len(args) != 1:
            self.fail(ann, "PS1001", f"{form}[T] takes one type")
        return self._annotation(args[0]), send

    def _coro_elem(self, fn: ast.FunctionDef) -> dict[str, Any]:
        return self._coro_types(fn)[0]

    def _coro_types(self, fn: ast.FunctionDef) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """The yield element, send and return types of a generator.

        `Iterator[T]` and `Iterable[T]` send None and return None; a
        `Generator[T]` is `Generator[T, None, None]`; a `Generator[T, S, R]`
        sends S and returns R. The return type R is the value a `return v`
        in the generator body carries into the frame's stop value.
        """
        ann = fn.returns
        if ann is None:
            # No annotation: the yield peek proves the element type when the
            # body allows it (`Iterator[elem]`, send and return None). No
            # proof keeps the fence.
            elem = self._infer_yield_type(fn)
            if elem is None:
                self.fail(fn, "PS1001", f"{fn.name} needs a return annotation")
            return elem, dict(_NONE), dict(_NONE)
        form = self._typing_alias(ann.value) if isinstance(ann, ast.Subscript) else None
        if form not in _GENERATOR_FORMS:
            self.fail(ann, "PS1001", "a generator is annotated Iterator[T], Iterable[T] or Generator[T, S, R]")
        args = list(ann.slice.elts) if isinstance(ann.slice, ast.Tuple) else [ann.slice]
        send: dict[str, Any] = dict(_NONE)
        ret: dict[str, Any] = dict(_NONE)
        if form == "Generator":
            if len(args) not in {1, 3}:
                self.fail(ann, "PS1001", "Generator is Generator[T] or Generator[T, S, R]")
            if len(args) == 3:
                if not (isinstance(args[1], ast.Constant) and args[1].value is None):
                    send = self._annotation(args[1])
                if not (isinstance(args[2], ast.Constant) and args[2].value is None):
                    ret = self._annotation(args[2])
        elif len(args) != 1:
            self.fail(ann, "PS1001", f"{form}[T] takes one type")
        return self._annotation(args[0]), send, ret

    def _coro_body_sig(self, name: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Signature the body lowers under: a resumable body returns None."""
        plan = self._coro_plans().get(name)
        tset(self.__dict__, "_coro_active", plan)
        params, ret = self.sigs[name]
        return (params, dict(_NONE)) if plan is not None else (params, ret)

    def _coro_method_signature(
        self, fn: ast.FunctionDef | ast.AsyncFunctionDef, class_name: str
    ) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        """The outward signature of a resumable method, or None for a plain method.

        A generator method returns its frame class: `C.items()` yields a
        `gen.C.items` frame, and the caller consumes it through the same
        `__iter__`/`__next__` path a module-level generator uses. A coroutine
        method (`async def`) returns its `coro.C.<name>` frame the same way;
        the caller awaits it (issue #178, stage A). With `@contextmanager`
        the outward type is the `cm.<C>.<m>` wrapper.
        """
        coroutine = isinstance(fn, ast.AsyncFunctionDef)
        if fn.decorator_list and (coroutine or not self._is_coro_contextmanager(fn)):
            return None
        if not enabled() or not (is_generator(fn) or coroutine):
            return None
        async_gen = coroutine and is_generator(fn)
        if async_gen:
            elem, send = self._coro_async_gen_elem(fn)
            ret = dict(_NONE)
        elif coroutine:
            elem = self._coro_result(fn)
            send = dict(_NONE)
            ret = dict(_NONE)
        else:
            elem, send, ret = self._coro_types(fn)
        shape = _shape_error(fn)
        if shape is not None:
            self.fail(shape[0], "PS2002", shape[1])
        plain = copy.copy(fn)
        plain.decorator_list = []
        plain.returns = ast.Constant(value=None)
        params, _ = self._signature(plain, class_name, "method")
        from pyscriptc.lower._core import _has_typevar

        if _has_typevar(elem) or any(_has_typevar(tacc(param, "type")) for param in params):
            self.fail(fn, "PS2002", "a generic resumable is not lowered yet")
        prefix = "coro" if coroutine else "gen"
        frame = f"{prefix}.{class_name}.{fn.name}"
        frame_t = {"kind": "class", "name": frame}
        self_t = [{"name": "self", "type": frame_t}]
        if async_gen:
            method_sigs = {
                "resume": (self_t, _INT),
                "__aiter__": (self_t, frame_t),
                "__anext__": (self_t, frame_t),
                "_ps_aclose": (self_t, frame_t),
                **(
                    {"asend": (self_t + [{"name": ".ps_value", "type": send}], frame_t)}
                    if tget(send, "kind") != "none"
                    else {}
                ),
            }
        elif coroutine:
            method_sigs: dict[str, Any] = {"resume": (self_t, _INT)}
        else:
            method_sigs = {
                "__iter__": (self_t, frame_t),
                "__next__": (self_t, elem),
                "close": (self_t, _NONE),
                # G2b (issue #438): `throw(code)` resumes the frame with the
                # exception code pending.
                "throw": (self_t + [{"name": ".ps_code", "type": _INT}], elem),
                **(
                    {"send": (self_t + [{"name": ".ps_value", "type": send}], elem)}
                    if tget(send, "kind") != "none"
                    else {}
                ),
            }
        tset(
            self.classes,
            frame,
            {
                "fields": [],
                "own_fields": [],
                "methods": method_sigs,
                "method_kind": {},
                "method_owner": {},
                "base": None,
                "coro": "async_generator" if async_gen else "coroutine" if coroutine else "generator",
                "coro_elem": copy.deepcopy(elem),
            },
        )
        self.known_classes.add(frame)
        key = f"{class_name}.{fn.name}"
        manager = ""
        outward = frame_t
        if not coroutine and self._is_coro_contextmanager(fn):
            manager = f"cm.{frame}"
            outward = {"kind": "class", "name": manager}
            opt_str = self._opt_type({"kind": "str"}, fn)
            opt_exc = self._opt_type({"kind": "exc"}, fn)
            tset(
                self.classes,
                manager,
                {
                    "fields": [],
                    "own_fields": [],
                    "methods": {
                        "__enter__": (self_t, elem),
                        "__exit__": (
                            self_t
                            + [
                                {"name": ".ps_exc_type", "type": opt_str},
                                {"name": ".ps_exc_value", "type": opt_exc},
                                {"name": ".ps_exc_tb", "type": opt_str},
                            ],
                            _BOOL,
                        ),
                    },
                    "method_kind": {},
                    "method_owner": {},
                    "base": None,
                    "coro": "contextmanager",
                },
            )
            self.known_classes.add(manager)
        tset(
            self._coro_plans(),
            key,
            FramePlan(
                "async_generator" if async_gen else "coroutine" if coroutine else "generator",
                key,
                frame,
                elem,
                params,
                "",
                send,
                manager,
                ret,
            ),
        )
        return params, outward

    def _coro_method_body_sig(
        self, class_name: str, method: str, params: list[dict[str, Any]], ret: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """The signature a generator method's body lowers under.

        The body returns None (the frame carries the values), so the method
        signature's frame type is replaced by None for the body.
        """
        plan = self._coro_plans().get(f"{class_name}.{method}")
        tset(self.__dict__, "_coro_active", plan)
        return (params, dict(_NONE)) if plan is not None else (params, ret)

    def _coro_plan_lifted(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        """Plan a generator def nested inside a plain enclosing function (G3b).

        The nested def gets the same treatment a module-level resumable gets:
        its element/send/return types come from its own annotation, its frame
        class is synthesized in the enclosing module's class table (named
        `gen.<outer>.<inner>`, the dotted shape a generator method uses), and
        the plan is keyed `outer.inner`. The difference is the wrapper: the
        lowered record is the closure body the enclosing function binds
        (`env`-first), so `inner` reads as a callable value that allocates
        the frame and returns it. The captured names ride the closure env;
        the IR pass stores every env entry into the frame it allocates, so
        the resume body reads them as frame locals. A plain def (no yield)
        returns False: the existing nested-def path lowers it unchanged.
        """
        if not enabled() or isinstance(fn, ast.AsyncFunctionDef) or not is_generator(fn):
            return False
        owner = self.function or ""
        key = f"{owner}.{fn.name}"
        if thas(self._coro_plans(), key):
            return False
        elem, send, ret = self._coro_types(fn)
        shape = _shape_error(fn)
        if shape is not None:
            self.fail(shape[0], "PS2002", shape[1])
        plain = copy.copy(fn)
        plain.returns = ast.Constant(value=None)
        plain.decorator_list = []
        params, _ = self._signature(plain, None, "method")
        from pyscriptc.lower._core import _has_typevar

        if _has_typevar(elem) or any(_has_typevar(tacc(param, "type")) for param in params):
            self.fail(fn, "PS2002", "a generic resumable is not lowered yet")
        frame = f"gen.{key}"
        frame_t = {"kind": "class", "name": frame}
        self_t = [{"name": "self", "type": frame_t}]
        methods: dict[str, Any] = {
            "__iter__": (self_t, frame_t),
            "__next__": (self_t, elem),
            "close": (self_t, _NONE),
            # G2b (issue #438): `throw(code)` resumes the frame with the
            # exception code pending.
            "throw": (self_t + [{"name": ".ps_code", "type": _INT}], elem),
        }
        if tget(send, "kind") != "none":
            tset(methods, "send", (self_t + [{"name": ".ps_value", "type": send}], elem))
        tset(
            self.classes,
            frame,
            {
                "fields": [],
                "own_fields": [],
                "methods": methods,
                "method_kind": {},
                "method_owner": {},
                "base": None,
                "coro": "generator",
                "coro_elem": copy.deepcopy(elem),
            },
        )
        self.known_classes.add(frame)
        tset(
            self._coro_plans(),
            key,
            FramePlan(
                "generator",
                key,
                frame,
                elem,
                params,
                "",
                send,
                "",
                ret,
                True,
            ),
        )
        return True

    def _coro_lifted_body_sig(
        self, key: str, params: list[dict[str, Any]], ret: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        """The signature a lifted generator's closure body lowers under.

        The body returns None (the frame carries the values) and takes the
        closure env as its leading parameter, so the callable-value call
        sites bind it as `Callable[..., Iterator[elem]]`. The plain path
        answers None and the caller lowers the body unchanged.
        """
        plan = self._coro_plans().get(key)
        if plan is None:
            return None
        tset(self.__dict__, "_coro_active", plan)
        if self._coro_current() is None:
            return None
        return ([{"name": ".ps_env", "type": dict(_NONE)}, *params], dict(_NONE))

    def _coro_plan_module(
        self, fn: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
        """Plan a module-level pass-through-decorated generator (G3b).

        The frame class, the plan table entry and the body signature are the
        plain generator's (the decorator never touches the body); the
        caller's outward signature is the closure func type the wrap pass
        applies to. The return is (function name, element type, body
        params).
        """
        if not enabled() or isinstance(fn, ast.AsyncFunctionDef) or not is_generator(fn):
            self.fail(fn, "PS2002", "yield is not lowered")
        elem, send, ret = self._coro_types(fn)
        shape = _shape_error(fn)
        if shape is not None:
            self.fail(shape[0], "PS2002", shape[1])
        plain = copy.copy(fn)
        plain.decorator_list = []
        plain.returns = ast.Constant(value=None)
        params, _ = self._signature(plain, None, "method")
        from pyscriptc.lower._core import _has_typevar

        if _has_typevar(elem) or any(_has_typevar(tacc(param, "type")) for param in params):
            self.fail(fn, "PS2002", "a generic resumable is not lowered yet")
        frame = f"gen.{fn.name}"
        frame_t = {"kind": "class", "name": frame}
        self_t = [{"name": "self", "type": frame_t}]
        methods: dict[str, Any] = {
            "__iter__": (self_t, frame_t),
            "__next__": (self_t, elem),
            "close": (self_t, _NONE),
            # G2b (issue #438): `throw(code)` resumes the frame with the
            # exception code pending.
            "throw": (self_t + [{"name": ".ps_code", "type": _INT}], elem),
        }
        if tget(send, "kind") != "none":
            tset(methods, "send", (self_t + [{"name": ".ps_value", "type": send}], elem))
        tset(
            self.classes,
            frame,
            {
                "fields": [],
                "own_fields": [],
                "methods": methods,
                "method_kind": {},
                "method_owner": {},
                "base": None,
                "coro": "generator",
                "coro_elem": copy.deepcopy(elem),
            },
        )
        self.known_classes.add(frame)
        self._coro_plans()[fn.name] = FramePlan(
            "generator",
            fn.name,
            frame,
            elem,
            params,
            self._ir_name(fn.name),
            send,
            "",
            ret,
        )
        return fn.name, elem, params

    def _decorator_is_reserved(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        """True when any decorator in the stack is one the generator path
        must not claim: `property`/`classmethod` (module fences), the
        erased typing names, or a behavior-synthesizing stdlib member.

        Those keep the caller's standing paths (a fence, or the advisory
        erase of divergence 54). A plain pass-through decorator (a user
        function typed as a callable, or a stdlib member outside the
        synthesis set) is claimable.
        """
        for dec in fn.decorator_list:
            if self._erased_deco_name(dec) is not None or self._shadow_deco_name(dec) is not None:
                return True
            if self._is_method_synthesis_deco(dec):
                return True
            target = dec.func if isinstance(dec, ast.Call) and not dec.args and not dec.keywords else dec
            if isinstance(target, ast.Name) and target.id in {"property", "classmethod", "staticmethod"}:
                return True
        return False

    def _coro_current(self) -> FramePlan | None:
        plan = tget(self.__dict__, "_coro_active")
        if plan is None or self.function != plan.function:
            return None
        return plan

    def _aclose_desugar(self, stmt: ast.stmt) -> ast.stmt | None:
        """`await gen.aclose()` as the bare statement: rewrite to the throw
        desugar. aclose IS athrow(GeneratorExit) plus the swallow rules the
        frame cannot express itself, because the exception an uncaught
        GeneratorExit raises leaves the resume through the shared outline
        machinery — interception there is what double-runs the generator's
        `finally`. The caller side is where CPython's contract lives anyway:

            try:
                await gen.athrow(GeneratorExit)
                raise RuntimeError("async generator ignored GeneratorExit")
            except GeneratorExit:
                pass
            except StopAsyncIteration:
                pass

        Each oracle case lands exactly: an uncaught GeneratorExit propagates
        out of the resume into the await and the first handler swallows it;
        a catch-and-return finishes the frame, whose completion raises
        StopAsyncIteration at the await and the second handler swallows it;
        a catch-and-yield makes the await produce the value, so control
        reaches the RuntimeError; a different exception matches neither
        handler and propagates. An exhausted frame never takes the throw at
        all — its resume finishes with StopAsyncIteration straight out of the
        prologue — and a never-started one raises the code out of the
        prologue edge, both swallowed.

        Only the bare-statement form rewrites: anything else (the value is
        None in CPython, so an assignment is pointless but legal) fences.
        """
        if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Await)):
            return None
        inner = stmt.value.value
        if not (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and inner.func.attr == "aclose"):
            return None
        if inner.args or inner.keywords:
            self.fail(inner, "PS2003", "aclose takes no arguments")
        receiver = inner.func.value

        def at(node: ast.AST) -> ast.AST:
            return ast.copy_location(node, stmt)

        # The receiver is referenced exactly once in the desugar, so it
        # needs no temp binding: the athrow call is the only read.
        throw_call = at(
            ast.Expr(
                value=at(
                    ast.Await(
                        value=at(
                            ast.Call(
                                func=at(ast.Attribute(value=receiver, attr="_ps_aclose", ctx=ast.Load())),
                                args=[],
                                keywords=[],
                            )
                        )
                    )
                )
            )
        )
        raise_rt = at(
            ast.Raise(
                exc=at(
                    ast.Call(
                        func=at(ast.Name(id="RuntimeError", ctx=ast.Load())),
                        args=[at(ast.Constant(value="async generator ignored GeneratorExit"))],
                        keywords=[],
                    )
                )
            )
        )
        ge_name = at(ast.Name(id="GeneratorExit", ctx=ast.Load()))
        sai_name = at(ast.Name(id="StopAsyncIteration", ctx=ast.Load()))
        swallow_ge = at(ast.ExceptHandler(type=ge_name, body=[at(ast.Pass())]))
        swallow_sai = at(ast.ExceptHandler(type=sai_name, body=[at(ast.Pass())]))
        try_stmt = at(ast.Try(body=[throw_call, raise_rt], handlers=[swallow_ge, swallow_sai], orelse=[], finalbody=[]))
        # The bind runs as its own statement first; the caller splices both
        # through the normal walker by wrapping them in a synthetic block.
        ast.fix_missing_locations(try_stmt)
        return try_stmt

    def _stmt_core(self, stmt: ast.stmt) -> list[dict[str, Any]]:
        plan = self._coro_current()
        if plan is not None:
            aclose = self._aclose_desugar(stmt)
            if aclose is not None:
                return self._stmt(aclose)
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Yield):
                return self._coro_yield(stmt, stmt.value, plan)
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.YieldFrom):
                return self._coro_yield_from(stmt, stmt.value)
            if (
                isinstance(stmt, (ast.Assign, ast.AnnAssign))
                and isinstance(stmt.value, ast.Yield)
                and plan.kind in {"generator", "async_generator"}
            ):
                # `x = yield v` / `x: T = yield v`: the sent value arrives in
                # a frame local the marker names; the assignment reads it
                # after the marker.
                target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
                assert isinstance(target, ast.Name)
                recv = self._coro_recv_temp(plan.send)
                marker = ast.Expr(value=stmt.value)
                ast.copy_location(marker, stmt)
                marker.end_lineno, marker.end_col_offset = stmt.end_lineno, stmt.end_col_offset
                stmts = self._coro_yield(marker, stmt.value, plan, recv)
                span = span_of(stmt, self.filename)
                typ = self.locals.get(target.id) or plan.send
                if isinstance(stmt, ast.AnnAssign):
                    typ = self._annotation(stmt.annotation)
                    self.locals[target.id] = typ
                elif target.id not in self.locals:
                    # A bare first-binding `x = yield v` registers its local
                    # the way the annotated form does: the value arriving is
                    # the send, so the target pins the send type (or its own
                    # None read when the generator never sends). Without the
                    # registration the emitter dies on the missing slot
                    # (issue #1800).
                    self.locals[target.id] = typ
                if tget(plan.send, "kind") != "none":
                    # The recv temp holds the send type (`Generator[T, S, R]`
                    # sends S), so the target's own type has to accept it. A
                    # `Generator[T, None, None]` never delivers a value: the
                    # recv temp reads as the None singleton and the target's
                    # own type stands.
                    self._expect(stmt, plan.send, typ, "the sent value")
                    stmts.append(_assign(target.id, _name(recv, plan.send, span), span))
                else:
                    stmts.append(_assign(target.id, _name(recv, typ, span), span))
                return stmts
            if isinstance(stmt, ast.Return):
                span = span_of(stmt, self.filename)
                if stmt.value is not None and plan.kind in {"coroutine", "generator"}:
                    # The value travels in the frame: a coroutine in its
                    # `result` field, a generator in its `stop` field. The
                    # body itself returns None.
                    want = plan.elem if plan.kind == "coroutine" else plan.ret
                    value = self._expr(stmt.value, want)
                    self._expect(stmt.value, tacc(value, "type"), want, "return")
                    call = _call_node({"kind": "builtin", "name": RETURN_MARKER}, [value], dict(_NONE), span)
                    return [_return_node(call, span)]
                return [_return_node(_const(None, _NONE, span), span)]
        return super()._stmt_core(stmt)

    def _coro_recv_temp(self, send_t: dict[str, Any]) -> str:
        """A frame local holding the value a `send()` delivers at one yield."""
        recvs: list[str] = self.__dict__.setdefault("_coro_recvs", [])
        name = f".ps_recv_{len(recvs) + 1}"
        recvs.append(name)
        # The temp is a frame local either way: with a send type it holds
        # what `send()` stored, with None it holds the None singleton
        # `next()` delivers.
        tset(self.locals, name, send_t)
        return name

    def _coro_yield(
        self, stmt: ast.Expr, node: ast.Yield, plan: FramePlan, recv: str | None = None
    ) -> list[dict[str, Any]]:
        span = span_of(stmt, self.filename)
        if node.value is None:
            # A bare `yield` hands None to the consumer, exactly like CPython.
            # The element type has to accept None: `Iterator[None]` is None
            # itself, an optional element boxes the None (tag false), and a
            # non-optional element keeps the fence.
            if tget(plan.elem, "kind") == "none":
                value = _const(None, dict(_NONE), span)
            elif tget(plan.elem, "optional"):
                value = self._opt_box(None, plan.elem, span)
            else:
                self.fail(node, "PS2002", "a bare yield needs an Optional element type")
        else:
            value = self._expr(node.value, plan.elem)
            self._expect(node, tacc(value, "type"), plan.elem, "yield")
        call = _call_node({"kind": "builtin", "name": YIELD_MARKER}, [value], dict(_NONE), span)
        if recv is not None:
            # Dict-only marker keys: the typed call has no slot for them, so
            # they ride on the dict the boundary conversion produced.
            tset(call, "recv", recv)
            tset(call, "recvType", node_to_dict(plan.send))
        return [_expr_node(call, span)]

    def _coro_yield_from(self, stmt: ast.Expr, node: ast.YieldFrom) -> list[dict[str, Any]]:
        """`yield from it` (no send delegation) is `for t in it: yield t`."""
        temp = self._temp("yf")
        target = ast.Name(id=temp, ctx=ast.Store())
        inner = ast.Expr(value=ast.Yield(value=ast.Name(id=temp, ctx=ast.Load())))
        loop = ast.For(target=target, iter=node.value, body=[inner], orelse=[], type_comment=None)
        for item in (target, inner, inner.value, inner.value.value, loop):
            ast.copy_location(item, stmt)
            item.end_lineno, item.end_col_offset = stmt.end_lineno, stmt.end_col_offset
        return self._stmt(loop)

    # --- await ------------------------------------------------------------

    def _coro_await_type(self, node: ast.Await) -> dict[str, Any]:
        """The result type of `await <expr>`: the awaited coroutine's result."""
        value = self._expr(node.value)
        kind = tget(tacc(value, "type"), "kind")
        if kind != "class" or not str(tget(tacc(value, "type"), "name", "")).startswith("coro."):
            self.fail(node, "PS2002", "await takes a coroutine call, not another value")
        plan = self._coro_plan_for_frame(tacc(tacc(value, "type"), "name"))
        if plan is not None:
            return plan.elem
        aiter = self._aiter_protocol_elem(tacc(value, "type"))
        if aiter is not None:
            return aiter
        self.fail(node, "PS2002", "await takes a coroutine call, not another value")

    def _aiter_protocol_elem(self, typ: dict[str, Any]) -> dict[str, Any] | None:
        """The yield element of a synthetic `AsyncIterator[T]` protocol type.

        A frame held through the annotation has no plan in this unit — the
        plan belongs to the generator's own site — but the protocol type
        carries the element the consumer may read, and the pinned frame
        prefix makes the read sound for whichever frame crosses the boundary.
        """
        if tget(typ, "kind") != "class":
            return None
        info = self.classes.get(str(tget(typ, "name", "")))
        if info is None or not tget(info, "aiter"):
            return None
        return tget(info, "elem")

    def _coro_plan_for_frame(self, frame: str) -> FramePlan | None:
        """The plan for a frame class: the local plan table first, then the
        export table (a frame another package unit defined, stage B)."""
        for plan in self._coro_plans().values():
            if plan.frame == frame:
                return plan
        return self._coro_plan_from_exports(frame)

    def _coro_plan_from_exports(self, frame: str) -> FramePlan | None:
        """Build a plan for a foreign frame from the export table.

        The export table carries what the await needs: the frame class shape
        (the imported class info names `resume` as its only method and `coro`
        as its kind) and `coro_elem`, the coroutine's result type. The
        consumer reads the same shape the defining module emitted; only the
        poll side runs here, so `params` and `ir_name` stay empty.
        """
        for exports in self._export_table().values():
            item = exports.get(frame)
            if item is None or tget(item, "kind") != "class":
                continue
            info = tget(item, "info") or {}
            if tget(info, "coro") != "coroutine" or tget(info, "coro_elem") is None:
                continue
            plan = FramePlan("coroutine", "", frame, tacc(info, "coro_elem"))
            self._coro_plans()[f"@foreign.{frame}"] = plan
            return plan
        return None

    def _expr_any(self, node: ast.expr, expect: dict[str, Any] | None = None) -> dict[str, Any]:
        if isinstance(node, ast.Await) and self._coro_current() is not None:
            return self._coro_await(node)
        return super()._expr_any(node, expect)

    def _coro_await(self, node: ast.Await) -> dict[str, Any]:
        """`await child()` lowers to a poll loop over the child's frame.

        The awaited value is a coroutine frame (`coro.<name>`), so the await
        keeps that frame in a local and polls it with `resume()`. The poll is
        the parent's suspension point: while the child is pending the parent
        suspends with status 0 and re-polls the same child on resume.

        `await` of anything else (today `asyncio.gather`, whose prelude
        already drove its tasks on the run loop) is a plain value: the pass
        keeps the poll machinery out and the await reads straight through.
        """
        plan = self._coro_current()
        assert plan is not None
        span = span_of(node, self.filename)
        child = self._expr(node.value)
        child_t = tacc(child, "type")
        if tget(child_t, "kind") == "class" and str(tget(child_t, "name", "")).startswith("coro."):
            child_plan = self._coro_plan_for_frame(tacc(child_t, "name"))
            child_elem = child_plan.elem if child_plan is not None else self._aiter_protocol_elem(child_t)
            if child_elem is None:
                self.fail(node, "PS2002", "await takes a compiled coroutine call")
            # The child frame lives in a local: the parent's copy-out at the
            # suspension keeps it alive across the resume.
            slot = self._temp("aw")
            tset(self.locals, slot, child_t)
            result = _await_result_name(slot)
            tset(self.locals, result, child_elem)
            self.prelude.append(_assign(slot, child, span))
            marker = _call_node(
                {"kind": "builtin", "name": AWAIT_MARKER}, [_name(slot, child_t, span)], dict(_NONE), span
            )
            if isinstance(node.value, ast.Call):
                # Slice (e) of the step-3 layout program: `await worker(...)`
                # borns the frame inline, so the slot is the only reference
                # the frame ever has - the consume can end it. An aliased
                # await (`c = worker(3); await c`) keeps the frame alive in
                # the user's mental model and stays out.
                tset(marker, "owned", "1")
            self.prelude.append(_expr_node(marker, span))
            # The awaited value: the child's result field once it completes.
            return _name(result, child_elem, span)
        if tget(child_t, "kind") == "class" and tget(child_t, "name") == TASK_CLASS:
            # `await task`: the awaited value is a task handle, not a frame.
            # The task keeps the result, so the await reads it out of the
            # task once the task completes.
            slot = self._temp("awt")
            tset(self.locals, slot, child_t)
            result = _await_result_name(slot)
            tset(self.locals, result, tacc(child_t, "elem"))
            self.prelude.append(_assign(slot, child, span))
            marker = _call_node(
                {"kind": "builtin", "name": AWAIT_TASK_MARKER}, [_name(slot, child_t, span)], dict(_NONE), span
            )
            self.prelude.append(_expr_node(marker, span))
            return _name(result, tacc(child_t, "elem"), span)
        if tget(child, "gather"):
            # `await asyncio.gather(c1, ...)`: the restlower already made a
            # task per coroutine. Re-pin them into the frame's own locals so
            # the copy-out keeps every operand across the suspension, then
            # expand the park-and-scan marker. The awaited value is the
            # list of the per-child results in argument order (issue #1812).
            list_t = tacc(child, "type")
            slots: list[tuple[str, dict[str, Any]]] = []
            for task in tacc(child, "args"):
                task_t = tacc(task, "type")
                slot = self._temp("awg")
                tset(self.locals, slot, task_t)
                self.prelude.append(_assign(slot, task, span))
                slots.append((slot, task_t))
            result = _await_result_name(slots[0][0])
            tset(self.locals, result, list_t)
            marker = _call_node(
                {"kind": "builtin", "name": GATHER_MARKER},
                [_name(slot, task_t, span) for slot, task_t in slots],
                dict(_NONE),
                span,
            )
            self.prelude.append(_expr_node(marker, span))
            return _name(result, list_t, span)
        if tget(child, "wait_for"):
            # `await asyncio.wait_for(coro, delay)`: the call already made the
            # task; the await is the deadline suspension. The marker call
            # carries the task and the delay, and the awaited value is the
            # result the task produced.
            task, delay = tacc(child, "args")
            task_t = tacc(task, "type")
            slot = self._temp("awf")
            tset(self.locals, slot, task_t)
            result = _await_result_name(slot)
            tset(self.locals, result, tacc(task_t, "elem"))
            self.prelude.append(_assign(slot, task, span))
            marker = _call_node(
                {"kind": "builtin", "name": WAIT_FOR_MARKER},
                [_name(slot, task_t, span), delay],
                dict(_NONE),
                span,
            )
            self.prelude.append(_expr_node(marker, span))
            return _name(result, tacc(task_t, "elem"), span)
        if (
            (isinstance(child, dict) or hasattr(child, "kind"))
            and tget(child, "kind") == "call"
            and tget(tacc(child, "callee"), "kind") == "builtin"
            and tget(tacc(child, "callee"), "name") == SLEEP_MARKER
        ):
            # `await asyncio.sleep(...)`: the marker expands as its own
            # statement (the prelude placement), and the await's value is
            # the result temp for the `result=` form — pinned into the local
            # before the copy-out, so the suspension never touches it — or
            # plain None, which is all CPython's sleep ever answers without
            # it. This also covers the awaited-but-assigned shape, where the
            # bare-statement marker detection never fires.
            if tget(child, "sleep_result") is not None:
                result_t = tacc(child, "sleep_result")
                slot = self._temp("slr")
                tset(self.locals, slot, result_t)
                # The key must land before `_expr_node` wraps the call: the
                # wrap round-trips through the typed conversion, which copies.
                tset(child, "sleep_slot", slot)
                self.prelude.append(_expr_node(child, span))
                return _name(slot, result_t, span)
            self.prelude.append(_expr_node(child, span))
            return _const(None, dict(_NONE), span)
        return child

    def _coro_finish(self, module: dict[str, Any]) -> dict[str, Any]:
        """Run the IR pass; a module without resumables is returned as is.

        The pass walks the module as the lowerer left it: planned bodies
        convert to typed nodes per statement (`_walk_node`), and the
        adapter's convert-out (`coro_module`) restores the dict IR emit
        reads once, over the pass output only. A module without
        resumables never enters the pass and returns unchanged.
        """
        plans = self._coro_plans()
        tset(self.__dict__, "_coro_active", None)
        if not plans:
            return module
        from pyscriptc.lower._coro_adapter import coro_module

        return coro_module(lower_resumables(module, plans))


# --- IR pass ---------------------------------------------------------------
#
# Record accessors. The pass still walks dict records (the module, its
# functions, classes and methods stay dicts until the module records type,
# the R-3 inventory); every read of one of those records goes through a
# named accessor instead of the raw dict key, so the walk is the typed
# shape while the records it walks are not yet.


def _module_functions(module: dict[str, Any]) -> list[dict[str, Any]]:
    """The function records a module carries. The module walk reads the
    record through this accessor instead of the raw dict key."""

    functions: list[dict[str, Any]] = tacc(module, "functions")
    return functions


def _module_classes(module: dict[str, Any]) -> list[dict[str, Any]]:
    """The class records a module carries. The module walk reads the record
    through this accessor instead of the raw dict key."""

    classes: list[dict[str, Any]] = tacc(module, "classes")
    return classes


def _module_fences(module: dict[str, Any]) -> list[dict[str, Any]]:
    """The fence records a module carries. The module walk reads the record
    through this accessor instead of the raw dict key."""

    fences: list[dict[str, Any]] = tacc(module, "fences")
    return fences


def _module_rewritten(
    module: dict[str, Any],
    functions: list[dict[str, Any]],
    classes: list[dict[str, Any]],
    fences: list[dict[str, Any]],
) -> dict[str, Any]:
    """The module with its functions, classes and fences swapped for the
    rewritten lists. The reassembly reads the record through this accessor
    instead of a keyed splat."""

    return {**module, "functions": functions, "classes": classes, "fences": fences}


def _record_name(record: dict[str, Any]) -> str:
    """The name a function, class or method record carries. A consumer
    reads the record through this accessor instead of the raw dict key."""

    name: str = tacc(record, "name")
    return name


def _record_span(record: dict[str, Any]) -> dict[str, Any]:
    """The span a function, class or method record carries. A consumer
    reads the record through this accessor instead of the raw dict key."""

    span: dict[str, Any] = tacc(record, "span")
    return span


def _class_methods(cls: dict[str, Any]) -> list[dict[str, Any]]:
    """The method records a class record carries. The method walk reads the
    record through this accessor instead of the raw dict key."""

    methods: list[dict[str, Any]] = tacc(cls, "methods")
    return methods


def _class_with_methods(cls: dict[str, Any], methods: list[dict[str, Any]]) -> dict[str, Any]:
    """The class record with its methods swapped for the rewritten list.
    The reassembly reads the record through this accessor instead of a
    keyed splat."""

    return {**cls, "methods": methods}


# Node accessors. The statement classifiers and the guard walk read
# statement and expression nodes the same way the front door reads records:
# through named accessors instead of the raw dict key. Each accessor takes
# the typed `IrNode` the walk converted the planned body into, or the dict
# a node the typed schema does not cover stayed as, so the classification
# and dispatch are one shape over both spellings.


def _node_kind(node: Any) -> str:
    """The kind tag a statement or expression node carries. A dispatch
    reads the node through this accessor instead of the raw dict key; a
    typed node answers with its `kind` attribute."""

    if isinstance(node, IrNode):
        return node.kind
    kind: str = tacc(node, "kind")
    return kind


def _maybe_node_kind(node: Any) -> str | None:
    """The kind tag a node carries, or None when the node spells none. A
    guarded dispatch reads the node through this accessor instead of the
    raw dict key."""

    if isinstance(node, IrNode):
        return node.kind
    if not thas(node, "kind"):
        return None
    kind: str = tacc(node, "kind")
    return kind


def _node_expr(node: Any) -> Any:
    """The child expression an `expr` statement carries. The marker probe
    reads the node through this accessor instead of the raw dict key."""

    if isinstance(node, IrNode):
        return node.expr
    expr: dict[str, Any] = tacc(node, "expr")
    return expr


def _node_callee(node: Any) -> Any:
    """The callee record a call node carries. The marker probe reads the
    node through this accessor instead of the raw dict key."""

    if isinstance(node, IrNode):
        return node.callee
    callee: dict[str, Any] = tacc(node, "callee")
    return callee


def _call_str(node: dict[str, Any], key: str, default: str = "") -> str:
    """A dict-only string key on a marker call (`prim_op`, `recv`): the
    typed call record has no slot for it, so the key is only ever spelled
    on the kept whole-dict call and a typed call answers with the
    default. Callers pass the marker call as `Any`; a typed `IrNode` is
    not a dict and takes the default."""

    if isinstance(node, dict):
        return tget(node, key, default)
    value = tget(node, key, default)
    return value if isinstance(value, str) else default


def _call_type(node: dict[str, Any], key: str) -> dict[str, Any]:
    """A dict-only type key on a marker call (`prim_elem`, `thread_elem`,
    `recvType`): the kept whole-dict call carries the type dict, a typed
    call answers with the none type. The dict is transient — every
    consumer converts it through `dict_to_type` — so the shared `_NONE`
    spelling is safe."""

    if thas(node, key):
        typ: dict[str, Any] = tacc(node, key)
        if typ:
            return node_to_dict(typ) if not isinstance(typ, dict) else typ
    return _NONE


def _callee_kind(callee: Any) -> str:
    """The kind tag a callee record carries: builtin, module, method,
    class or value."""

    if isinstance(callee, IrNode):
        return callee.kind
    kind: str = tacc(callee, "kind")
    return kind


def _callee_name(callee: Any) -> str:
    """The name a builtin, module or method callee record carries."""

    if isinstance(callee, IrNode):
        return callee.name
    name: str = tacc(callee, "name")
    return name


def _node_cond(node: Any) -> Any:
    """The condition an `if` or `while` node carries."""

    if isinstance(node, IrNode):
        return node.cond
    cond: dict[str, Any] = tacc(node, "cond")
    return cond


def _node_value(node: Any) -> Any:
    """The value a `return` node carries, or None when it carries none."""

    if isinstance(node, IrNode):
        return node.value
    return tget(node, "value")


def _node_span(node: Any) -> dict[str, Any]:
    """The span a node carries, spelled as the dict the IR builders take.
    A typed node's `Span` record converts back; a dict passes through."""

    span = node.span if isinstance(node, IrNode) else tget(node, "span")
    if isinstance(span, Span):
        return {
            "file": span.file,
            "line": span.line,
            "col": span.col,
            "endLine": span.endLine,
            "endCol": span.endCol,
        }
    return span


def _walk_node(stmt: Any) -> Any:
    """One statement as the guard walk reads it.

    A dict becomes the typed node `dict_to_node` spells; an `IrNode`
    passes through. A dict whose kind the typed schema does not cover (or
    a call carrying dict-only marker keys, which `dict_to_node` keeps
    whole) stays a dict, so the walk's dict fallback still reaches it.
    """

    if isinstance(stmt, dict):
        try:
            node = dict_to_node(stmt)
        except TypeError:
            return stmt
        return node if isinstance(node, (IrNode, dict)) else stmt
    return stmt


def _node_then(node: Any) -> list[Any]:
    """The then-body statements an `if` node carries."""

    if isinstance(node, IrNode):
        return node.then or []
    then: list[dict[str, Any]] = tacc(node, "then")
    return then


def _node_else(node: Any) -> list[Any]:
    """The else-body statements an `if` node carries."""

    if isinstance(node, IrNode):
        return node.else_ or []
    else_body: list[dict[str, Any]] = tacc(node, "else")
    return else_body


def _node_body(node: Any) -> list[Any]:
    """The body statements a compound node (`while`, `try`) carries."""

    if isinstance(node, IrNode):
        return node.body or []
    body: list[dict[str, Any]] = tacc(node, "body")
    return body


def _node_orelse(node: Any) -> list[Any]:
    """The orelse statements a `try` node carries, or [] when it omits
    them."""

    if isinstance(node, IrNode):
        return node.orelse or []
    if not thas(node, "orelse"):
        return []
    orelse: list[dict[str, Any]] = tacc(node, "orelse")
    return orelse


def _node_finalbody(node: Any) -> list[Any]:
    """The finalbody statements a `try` node carries, or [] when it omits
    them."""

    if isinstance(node, IrNode):
        return node.finalbody or []
    if not thas(node, "finalbody"):
        return []
    finalbody: list[dict[str, Any]] = tacc(node, "finalbody")
    return finalbody


def _node_handlers(node: Any) -> list[Any]:
    """The except-handler records a `try` node carries."""

    if isinstance(node, IrNode):
        return node.handlers or []
    handlers: list[dict[str, Any]] = tacc(node, "handlers")
    return handlers


def _opt_node_handlers(node: Any) -> list[Any]:
    """The except-handler records a node carries, or [] when it omits
    them (the kind probe reads any node, not only `try`)."""

    if isinstance(node, IrNode):
        return node.handlers or []
    if not thas(node, "handlers"):
        return []
    handlers: list[dict[str, Any]] = tacc(node, "handlers")
    return handlers


def _handler_body(handler: Any) -> list[Any]:
    """The body statements an except-handler record carries."""

    if isinstance(handler, Handler):
        return handler.body
    body: list[dict[str, Any]] = tacc(handler, "body")
    return body


def _nested_blocks(node: Any) -> list[list[Any]]:
    """Every statement block a node may carry (the then/else arms, the
    loop and try bodies, orelse and finalbody), each present only when the
    node spells it as a statement list. The kind probe reads the nested
    blocks through this accessor instead of probing raw keys."""

    blocks: list[list[Any]] = []
    if isinstance(node, IrNode):
        for block in (node.then, node.else_, node.body, node.orelse, node.finalbody):
            if isinstance(block, list):
                blocks.append(block)
        return blocks
    for key in ("then", "else", "body", "orelse", "finalbody"):
        block = tget(node, key)
        if isinstance(block, list):
            blocks.append(block)
    return blocks


def lower_resumables(module: dict[str, Any], plans: dict[str, FramePlan]) -> dict[str, Any]:
    """Rewrite every planned function into a frame class and a wrapper."""
    functions: list[dict[str, Any]] = []
    classes = list(_module_classes(module))
    fences = list(_module_fences(module))
    for fn in _module_functions(module):
        name = _record_name(fn)
        plan = plans.get(name) or _plan_by_ir_name(plans, name)
        if plan is None:
            functions.append(fn)
            continue
        try:
            if plan.lifted:
                # G3b: a lifted nested generator's own record IS the
                # env-first closure body; the frame rebuild swaps it for the
                # frame's resume body and the synthesized wrapper replaces
                # the record in place (the closure's env entries ride the
                # wrapper, so the island-plan fence the plain build raises
                # never applies to a lifted nested generator).
                fn.pop("boxed", None)
                wrapper, frame, _forwarder = _Frame(fn, plan, _KINDS[plan.kind], plans).build()
                tset(wrapper, "name", name)
                tset(wrapper, "env", tget(fn, "env", []))
                functions.append(wrapper)
                classes.append(frame)
                continue
            wrapper, frame, forwarder = _Frame(fn, plan, _KINDS[plan.kind], plans).build()
        except CoroError as exc:
            fences.append({"code": "PS2002", "message": exc.message, "function": name, "span": exc.span})
            if plan.lifted:
                functions.append(fn)
            continue
        functions.append(wrapper)
        if forwarder is not None:
            functions.append(forwarder)
        classes.append(frame)
        if plan.manager:
            classes.append(_manager_class(plan, _record_span(fn)))
    classes, method_functions = _lower_method_resumables(classes, plans, fences)
    functions.extend(method_functions)
    return _module_rewritten(module, functions, classes, fences)


def _lower_method_resumables(
    classes: list[dict[str, Any]], plans: dict[str, FramePlan], fences: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Rewrite resumable methods the same way module functions rewrite.

    A planned method's body record is the resume body: the pass swaps in the
    frame-allocating wrapper as the method and appends the frame class. The
    plan is keyed `Class.method`, the same qualified name the body lowered
    under. Both kinds rewrite here; a coroutine method's forwarder comes
    back so the run loop can drive it like a function frame.
    """
    out: list[dict[str, Any]] = []
    method_functions: list[dict[str, Any]] = []
    for cls in classes:
        methods: list[dict[str, Any]] = []
        cls_name = _record_name(cls)
        for method in _class_methods(cls):
            method_name = _record_name(method)
            plan = plans.get(f"{cls_name}.{method_name}")
            if (
                plan is None
                or plan.frame
                != f"{'coro' if plan.kind in {'coroutine', 'async_generator'} else 'gen'}.{cls_name}.{method_name}"
            ):
                methods.append(method)
                continue
            try:
                wrapper, frame, forwarder = _Frame(method, plan, _KINDS[plan.kind], plans).build()
            except CoroError as exc:
                fences.append({"code": "PS2002", "message": exc.message, "function": method_name, "span": exc.span})
                methods.append(method)
                continue
            methods.append(wrapper)
            out.append(frame)
            if forwarder is not None:
                # A coroutine method's resume cell names this module-level
                # forwarder, the same symbol shape a module-level coroutine
                # uses (`coro.<name>.resume`), so ps_loop.c stays uniform.
                method_functions.append(forwarder)
            if plan.manager:
                out.append(_manager_class(plan, _record_span(method)))
        out.append(_class_with_methods(cls, methods))
    return out, method_functions


def _plan_by_ir_name(plans: dict[str, FramePlan], ir_name: str) -> FramePlan | None:
    """The plan whose wrapper carries this IR name.

    A package unit's functions are named `pkg.mod.g` in the IR, while the
    plan is keyed by the source name `g`.
    """
    for plan in plans.values():
        if plan.ir_name and plan.ir_name == ir_name:
            return plan
    return None


def _manager_class(plan: FramePlan, span: dict[str, Any]) -> dict[str, Any]:
    """The `cm.<name>` class behind `@contextmanager`.

    Fields: the generator frame and the value the first `__next__` yielded.
    `__enter__` drives the generator to its first yield and hands the value
    out; `__exit__` finishes the generator — with the exception marked into
    the frame when the `with` body raised (the generator can never catch it,
    a yield inside try is fenced, so re-raising is the exact outcome), and
    StopIteration caught when the body returns normally.
    """
    self_t = {"kind": "class", "name": plan.manager}
    gen_t = {"kind": "class", "name": plan.frame}
    # The generator frame lives in the manager's `.ps_gen` field; both
    # methods read it out of `self` before driving it.
    gen_self = _attr_expr(_name(SELF, self_t, span), GEN, gen_t, span)
    next_call = {"kind": "function", "name": f"cls.{plan.frame}.__next__"}
    enter_step = _call_node(next_call, [gen_self], plan.elem, span)
    enter = {
        "name": "__enter__",
        "params": [{"name": SELF, "type": self_t}],
        "returnType": plan.elem,
        "locals": [{"name": SELF, "type": self_t}, {"name": VALUE, "type": plan.elem}],
        "body": [
            _try_node(
                [
                    _assign(VALUE, enter_step, span),
                    _attr_set(_name(SELF, self_t, span), VALUE, _name(VALUE, plan.elem, span), span),
                    _return_node(_name(VALUE, plan.elem, span), span),
                ],
                # `__next__` returned: the generator finished without
                # yielding. CPython raises
                # RuntimeError("generator didn't yield").
                [
                    {
                        "exc": ["StopIteration"],
                        "body": [_raise_node("RuntimeError", span, message=_const_str("generator didn't yield", span))],
                    }
                ],
                span,
            ),
            _return_node(_name(VALUE, plan.elem, span), span),
        ],
        "span": span,
    }
    opt_str = {
        "kind": "class",
        "name": "opt_str",
        "label": "str | None",
        "optional": True,
        "elem": {"kind": "str"},
    }
    opt_exc = {
        "kind": "class",
        "name": "opt_exc",
        "label": "Exception | None",
        "optional": True,
        "elem": {"kind": "exc"},
    }
    exc_types = [
        {"name": SELF, "type": self_t},
        {"name": ".ps_exc_type", "type": opt_str},
        {"name": ".ps_exc_value", "type": opt_exc},
        {"name": ".ps_exc_tb", "type": opt_str},
    ]
    # The in-flight exception: the manager's `__exit__` third arg is the
    # tagged optional carrying it. `_with_cm` boxes None (clear tag) when
    # the body returned and the exception (set tag) when it raised.
    raised = _attr_expr(_name(".ps_exc_value", opt_exc, span), "_tag", _BOOL, span)
    # Exception path: mark the generator done (CPython's throw-then-close on
    # a generator that never catches) and return False so the `with`
    # re-raises the original exception.
    exit_body = [
        _if(
            raised,
            [
                _attr_set(gen_self, STATE, _const(DONE, _INT, span), span),
                _return_node(_const(False, _BOOL, span), span),
            ],
            [],
            span,
        ),
        _try_node(
            [
                _expr_node(_call_node(next_call, [gen_self], plan.elem, span), span),
                # `__next__` returned: the generator yielded a second time
                # instead of finishing. CPython raises
                # RuntimeError("generator didn't stop").
                _raise_node("RuntimeError", span, message=_const_str("generator didn't stop", span)),
            ],
            [{"exc": ["StopIteration"], "body": []}],
            span,
        ),
        _return_node(_const(False, _BOOL, span), span),
    ]
    exit_m = {
        "name": "__exit__",
        "params": exc_types,
        "returnType": _BOOL,
        "locals": [
            {"name": SELF, "type": self_t},
            {"name": ".ps_exc_type", "type": opt_str},
            {"name": ".ps_exc_value", "type": opt_exc},
            {"name": ".ps_exc_tb", "type": opt_str},
        ],
        "body": exit_body,
        "span": span,
    }
    return {
        "name": plan.manager,
        "fields": [
            {"name": GEN, "type": gen_t},
            {"name": VALUE, "type": plan.elem},
        ],
        "methods": [enter, exit_m],
        "span": span,
    }


class _Kind:
    """What a suspension and a completion mean for one resumable flavour."""

    marker: str
    # Capability flags: a plain generator only yields, a plain coroutine only
    # awaits, the async generator does both. The marker routing reads these
    # instead of the singular `marker` when both can appear in one body.
    yields: bool = False
    awaits: bool = False

    def methods(self, frame: _Frame, resume: dict[str, Any]) -> list[dict[str, Any]]:
        raise NotImplementedError

    def suspend(self, frame: _Frame, value: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        raise NotImplementedError

    def finish(self, frame: _Frame, span: dict[str, Any]) -> list[dict[str, Any]]:
        raise NotImplementedError

    def park(self, frame: _Frame, value: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """The suspension an await-point parks with. For a plain coroutine the
        park is the only suspension there is, so it is the suspend; the async
        generator overrides it because its yield-suspend means something
        different (produce a value) from its await-park (wait for the child)."""
        return self.suspend(frame, value, span)

    def prologue_entry(self, frame: _Frame, span: dict[str, Any]) -> list[dict[str, Any]]:
        """Extra prologue steps after the terminal-state check. Only the async
        generator needs one: the consume-protocol short-circuit."""
        return []


class _GeneratorKind(_Kind):
    """`__next__` returns the yielded value; completion raises StopIteration
    (code 8), which `_for_dunder` turns into the loop exit.

    `throw` and `close` (G2b, issue #438) drive the frame the way CPython
    does. `throw(E)` stores E's code on the frame and resumes: the resume
    re-enters at the live suspension point and raises the code inside the
    `try` outline the yield sits under, so the generator's own `except`
    handler sees it. A handler that catches it and yields again makes
    `throw` return that value; a code no handler matches propagates out of
    the call site. `close()` is `throw(GeneratorExit)` with CPython's
    swallow: the `finally` runs, an uncaught GeneratorExit is swallowed
    and `close` returns None, and a generator that catches GeneratorExit
    and yields again raises RuntimeError.

    The exception codes are the reserved ones (issue #162): GeneratorExit
    rides `PS_GENERATOR_EXIT`, the reserved code the runtime walks to the
    builtin GeneratorExit, so `except GeneratorExit` matches it.
    """

    marker = YIELD_MARKER
    yields = True

    def methods(self, frame: _Frame, resume: dict[str, Any]) -> list[dict[str, Any]]:
        span = frame.span
        this = frame.self_name(span)
        iter_m = {
            "name": "__iter__",
            "params": [{"name": SELF, "type": frame.frame_t}],
            "returnType": frame.frame_t,
            "locals": [{"name": SELF, "type": frame.frame_t}],
            "body": [_return_node(this, span)],
            "span": span,
        }
        next_m = {**resume, "name": "__next__", "returnType": frame.plan.elem}
        out = [iter_m, next_m, *self._throw_close(frame, resume, span)]
        if tget(frame.plan.send, "kind") != "none":
            # `send(v)`: store v into the frame, then resume. A value sent to
            # a generator that never ran is ignored (a documented divergence:
            # CPython raises TypeError, which this subset cannot express).
            send_t = frame.plan.send
            step = _call_node(
                {"kind": "function", "name": f"cls.{frame.plan.frame}.__next__"}, [this], frame.plan.elem, span
            )
            send_m = {
                "name": "send",
                "params": [{"name": SELF, "type": frame.frame_t}, {"name": ".ps_value", "type": send_t}],
                "returnType": frame.plan.elem,
                "locals": [
                    {"name": SELF, "type": frame.frame_t},
                    {"name": ".ps_value", "type": send_t},
                ],
                "body": [
                    frame.field_set(SEND, _name(".ps_value", send_t, span), span),
                    _return_node(step, span),
                ],
                "span": span,
            }
            out.append(send_m)
        return out

    def suspend(self, frame: _Frame, value: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        out: dict[str, Any] = _return_node(value, span)
        tset(out, "suspend", True)
        return [out]

    def finish(self, frame: _Frame, span: dict[str, Any]) -> list[dict[str, Any]]:
        # Terminal-state write, same as the coroutine finish: a completed
        # frame must read as done, not as suspended at its last point.
        return [
            frame.field_set(STATE, _const(DONE, _INT, span), span),
            _raise_node("StopIteration", span),
        ]

    # --- throw and close (G2b, issue #438) ---------------------------------

    def _throw_close(self, frame: _Frame, resume: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """The `throw` and `close` methods (G2b, issue #438).

        `throw(code)` stores the exception code on the frame and resumes:
        the resume re-enters at the live suspension point and raises the
        code inside the `try` outline the yield sits under, so the
        generator's own handler sees it. The value the resume returns (the
        generator yielded again after catching the exception) is the
        method's result, exactly as CPython's `throw` returns.

        `close()` is `throw(GeneratorExit)` with CPython's two rules: an
        uncaught GeneratorExit is swallowed (the method returns None), and
        a generator that catches GeneratorExit and yields again raises
        RuntimeError("generator ignored GeneratorExit").
        """
        this = frame.self_name(span)
        state = frame.field_get(STATE, _INT, span)
        done = _compare("==", state, _const(DONE, _INT, span), span)
        pending = _compare("==", state, _const(PENDING, _INT, span), span)
        next_call = _call_node(
            {"kind": "function", "name": f"cls.{frame.plan.frame}.__next__"}, [this], frame.plan.elem, span
        )
        # The resume call, with the code stored on the frame first.
        store = frame.field_set(THROW, _name(".ps_code", _INT, span), span)
        # `throw` on a closed generator: CPython raises the thrown
        # exception at the call site, so the code is raised directly.
        closed = _raise_code_node(_name(".ps_code", _INT, span), span)
        # `throw` on a generator that never ran: CPython raises the thrown
        # exception at the call site without running the body (the
        # suspension-point injection only reaches a started generator).
        fresh = _raise_code_node(_name(".ps_code", _INT, span), span)
        throw_body = [
            _if(done, [closed], [], span),
            _if(pending, [fresh], [], span),
            store,
            _return_node(next_call, span),
        ]
        throw_m = {
            "name": "throw",
            "params": [
                {"name": SELF, "type": frame.frame_t},
                {"name": ".ps_code", "type": _INT},
            ],
            "returnType": frame.plan.elem,
            "locals": [
                {"name": SELF, "type": frame.frame_t},
                {"name": ".ps_code", "type": _INT},
            ],
            "body": throw_body,
            "span": span,
        }
        # `close`: the GeneratorExit code, the resume, and CPython's rules.
        # The `try` around the resume swallows the GeneratorExit that
        # propagates out of the frame (the generator's `finally` already
        # ran inside it) and the StopIteration of a generator that caught
        # the GeneratorExit and finished; a generator that yields again
        # after catching it makes the resume *return*, so the flag says
        # "ignored" and the RuntimeError fires.
        #
        # The raise names the *bare builtin* GeneratorExit, not the reserved
        # close-protocol code the field carries: the handler dispatch reads
        # the raised record's code (`ps_exc_code`), and the injected code is
        # the reserved one, so a handler spelled `except GeneratorExit`
        # matches it. The `except` here spells the same name, so its code
        # must be the bare one for `ps_exc_isa` to take the reserved code to
        # its builtin parent (the isa walk the ps_rt.c reserved branch does).
        genexit = _const(tacc(EXCEPTIONS, "GeneratorExit"), _INT, span)
        ignored = ".ps_ignored"
        close_body = [
            _if(
                done,
                [_return_node(_const(None, _NONE, span), span)],
                [],
                span,
            ),
            # A generator that never ran has nothing to unwind: CPython's
            # close marks it closed without entering the body.
            _if(
                pending,
                [frame.field_set(STATE, _const(DONE, _INT, span), span), _return_node(_const(None, _NONE, span), span)],
                [],
                span,
            ),
            frame.field_set(THROW, genexit, span),
            _assign(ignored, _const(False, _BOOL, span), span),
            _try_node(
                [
                    _expr_node(next_call, span),
                    _assign(ignored, _const(True, _BOOL, span), span),
                ],
                [
                    {
                        "exc": ["GeneratorExit"],
                        "body": [],
                    },
                    {
                        "exc": ["StopIteration"],
                        "body": [],
                    },
                ],
                span,
            ),
            _if(
                _name(ignored, _BOOL, span),
                [_raise_node("RuntimeError", span, message=_const_str(GENEXIT_IGNORED, span))],
                [],
                span,
            ),
            _return_node(_const(None, _NONE, span), span),
        ]
        close_m = {
            "name": "close",
            "params": [{"name": SELF, "type": frame.frame_t}],
            "returnType": dict(_NONE),
            "locals": [
                {"name": SELF, "type": frame.frame_t},
                {"name": ignored, "type": _BOOL},
            ],
            "body": close_body,
            "span": span,
        }
        return [throw_m, close_m]


class _CoroutineKind(_Kind):
    """`resume(self) -> int` (0 pending, 1 done).

    `await <coro>` stores the child frame in a local, polls it with
    `child.resume()`, and suspends with status 0 while the child is pending.
    Completion sets the frame's `result` field and returns 1.
    """

    marker = AWAIT_MARKER
    awaits = True

    def methods(self, frame: _Frame, resume: dict[str, Any]) -> list[dict[str, Any]]:
        return [{**resume, "name": "resume", "returnType": _INT}]

    def suspend(self, frame: _Frame, value: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        out: dict[str, Any] = _return_node(_const(PENDING, _INT, span), span)
        tset(out, "suspend", True)
        return [out]

    def finish(self, frame: _Frame, span: dict[str, Any]) -> list[dict[str, Any]]:
        # The completion writes the terminal state: the suspension copy-out
        # writes the point id before the child is even polled, so a frame
        # whose await then completes inline (and whose body completes in the
        # same drive) would otherwise keep the point id — and a re-poll of
        # the completed frame (the loop woke the awaiter, which re-polls as
        # designed) would resume it mid-body as a zombie instead of hitting
        # the done early-exit (#1737).
        return [
            frame.field_set(STATE, _const(DONE, _INT, span), span),
            _return_node(_const(COMPLETE, _INT, span), span),
        ]


class _AsyncGeneratorKind(_Kind):
    """The hybrid frame: a coroutine-shaped driver whose body also yields.

    `async def` with yields is both machines at once: awaits park exactly the
    way a coroutine's do (status pending, the loop re-drives), while a yield
    produces one round's value — the frame stores it in `.ps_result` and
    answers COMPLETE for this drive, because the consumer's `await
    gen.__anext__()` is the poll that reads it. The yield is not terminal:
    the suspension point id stays in `.ps_state`, so the next `__anext__`
    drive re-enters at the yield. Completion (end of body or `return`) raises
    StopAsyncIteration: the await machinery treats it as a child failure and
    the consumer's async-for catches it as the loop exit, which is exactly
    CPython's protocol. A re-poll of the exhausted frame raises again (the
    prologue early-exit reaches `finish`), matching CPython.
    """

    marker = YIELD_MARKER
    yields = True
    awaits = True

    def methods(self, frame: _Frame, resume: dict[str, Any]) -> list[dict[str, Any]]:
        span = frame.span
        this = frame.self_name(span)
        aiter_m = {
            "name": "__aiter__",
            "params": [{"name": SELF, "type": frame.frame_t}],
            "returnType": frame.frame_t,
            "locals": [{"name": SELF, "type": frame.frame_t}],
            "body": [_return_node(this, span)],
            "span": span,
        }
        # `__anext__` answers the frame itself: the frame IS the awaitable.
        # Awaiting it polls `resume`, which drives the body to the next yield
        # (the value lands in `.ps_result`) or to completion (StopAsyncIteration).
        anext_m = {
            "name": "__anext__",
            "params": [{"name": SELF, "type": frame.frame_t}],
            "returnType": frame.frame_t,
            "locals": [{"name": SELF, "type": frame.frame_t}],
            "body": [_return_node(this, span)],
            "span": span,
        }
        # `athrow(code)`: store the exception code and answer the frame
        # itself — the awaitable. The consumer's `await gen.athrow(E)` drives
        # the resume exactly like an `__anext__` round, except the resume
        # raises the code at the live suspension point (the injection every
        # yield point emits) instead of advancing past it. The result type
        # matches `__anext__` for the same reason CPython's does: a handler
        # that catches and yields again makes the await produce that value.
        athrow_m = {
            "name": "athrow",
            "params": [{"name": SELF, "type": frame.frame_t}, {"name": ".ps_code", "type": _INT}],
            "returnType": frame.frame_t,
            "locals": [{"name": SELF, "type": frame.frame_t}, {"name": ".ps_code", "type": _INT}],
            "body": [
                # A throw delivered to an exhausted frame never enters a
                # body: CPython completes the await without raising. The
                # round-completion flag reproduces exactly that — the
                # prologue answers the round without driving, the await
                # reads the frame's (stale) result slot, and nothing
                # propagates. The value is meaningless on an edge that is
                # already a bug in user code; the completion semantics are
                # what callers observe.
                _if(
                    _compare("==", frame.field_get(STATE, _INT, span), _const(DONE, _INT, span), span),
                    [frame.field_set(YREADY, _const(1, _INT, span), span)],
                    [frame.field_set(THROW, _name(".ps_code", _INT, span), span)],
                    span,
                ),
                _return_node(this, span),
            ],
            "span": span,
        }
        out = [{**resume, "name": "resume", "returnType": _INT}, aiter_m, anext_m, athrow_m]
        if tget(frame.plan.send, "kind") != "none":
            # `asend(v)`: store the value into `.ps_send` and answer the frame
            # itself — the awaitable, same shape as `__anext__`. The consumer's
            # await drives the resume, and the live yield point reads the value
            # into the yield expression. An exhausted frame answers the round
            # through the prologue's finish (StopAsyncIteration), matching
            # CPython; a value sent before the first drive is a misuse CPython
            # answers with TypeError, which this subset does not reproduce.
            send_t = frame.plan.send
            asend_m = {
                "name": "asend",
                "params": [{"name": SELF, "type": frame.frame_t}, {"name": ".ps_value", "type": send_t}],
                "returnType": frame.frame_t,
                "locals": [{"name": SELF, "type": frame.frame_t}, {"name": ".ps_value", "type": send_t}],
                "body": [
                    frame.field_set(SEND, _name(".ps_value", send_t, span), span),
                    _return_node(this, span),
                ],
                "span": span,
            }
            out.append(asend_m)
        # `_ps_aclose()`: the aclose desugar's throw arm. Unlike `athrow` the
        # GeneratorExit code stores unconditionally — aclose on an exhausted
        # frame must raise StopAsyncIteration at the consumer's await (the
        # prologue's finish answers it), where athrow's round-completion
        # trick would complete with a stale value and the desugar's
        # RuntimeError would fire for a generator that never ignored
        # anything. The prologue's throw edge covers the never-started case.
        close_m = {
            "name": "_ps_aclose",
            "params": [{"name": SELF, "type": frame.frame_t}],
            "returnType": frame.frame_t,
            "locals": [{"name": SELF, "type": frame.frame_t}],
            "body": [
                frame.field_set(THROW, _const(tacc(EXCEPTIONS, "GeneratorExit"), _INT, span), span),
                _return_node(this, span),
            ],
            "span": span,
        }
        out.append(close_m)
        return out

    def prologue_entry(self, frame: _Frame, span: dict[str, Any]) -> list[dict[str, Any]]:
        # A re-poll of a frame whose last drive ended at a yield answers
        # COMPLETE again without advancing: the wake re-poll after a mid-round
        # suspension is indistinguishable from the next round's first poll
        # inside the resume, so the round boundary rides in `.ps_yready` — the
        # consumer's continuation clears it when it reads the value.
        ret: dict[str, Any] = _return_node(_const(ROUND, _INT, span), span)
        return [
            _if(
                _compare("!=", frame.field_get(YREADY, _INT, span), _const(0, _INT, span), span),
                [ret],
                [],
                span,
            )
        ]

    def suspend(self, frame: _Frame, value: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        # The yield suspension: the produced value rides in `.ps_result` and
        # this drive answers COMPLETE — the awaiting consumer's poll reads the
        # value as the awaited result of this `__anext__` round.
        out: dict[str, Any] = _return_node(_const(ROUND, _INT, span), span)
        tset(out, "suspend", True)
        return [
            frame.field_set(RESULT, value, span),
            frame.field_set(YREADY, _const(1, _INT, span), span),
            out,
        ]

    def park(self, frame: _Frame, value: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        # The await-park is the coroutine's: pending, the loop re-drives.
        out: dict[str, Any] = _return_node(_const(PENDING, _INT, span), span)
        tset(out, "suspend", True)
        return [out]

    def finish(self, frame: _Frame, span: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            frame.field_set(STATE, _const(DONE, _INT, span), span),
            _raise_node("StopAsyncIteration", span),
        ]


_KINDS: dict[str, _Kind] = {
    "generator": _GeneratorKind(),
    "coroutine": _CoroutineKind(),
    "async_generator": _AsyncGeneratorKind(),
}


class _Frame:
    """One resumable function: guard transform plus frame synthesis."""

    def __init__(
        self,
        fn: dict[str, Any],
        plan: FramePlan,
        kind: _Kind,
        plans: dict[str, FramePlan] | None = None,
    ) -> None:
        self.fn = fn
        self.plan = plan
        self.kind = kind
        self.plans = plans or {}
        self.span = tacc(fn, "span")
        self.frame_t = {"kind": "class", "name": plan.frame}
        # The captured names (G3b, the lifted nested generator): the closure
        # env entries bind ahead of the body's own locals, and the frame
        # carries each one so the resume body reads it after the wrapper's
        # store.
        self.captured = [dict(item) for item in (tget(fn, "env") or [])]
        self.locals = [*self.captured, *[dict(local) for local in tacc(fn, "locals")]]
        self.local_names = {tacc(local, "name") for local in self.locals}
        self.temps: list[dict[str, Any]] = []
        self.points = 0
        # True once a try with handlers was lowered: the frame then carries
        # the `.ps_exc` field for the exception a suspended handler keeps.
        self.exc_used = False
        # The local that carries the frame's exception into a re-raise.
        self._exc_local: str | None = None

    # IR helpers bound to this frame
    def self_name(self, span: dict[str, Any]) -> dict[str, Any]:
        return _name(SELF, self.frame_t, span)

    def rs(self, span: dict[str, Any]) -> dict[str, Any]:
        return _name(RESUME, _INT, span)

    def fresh(self, span: dict[str, Any]) -> dict[str, Any]:
        """`rs == 0`: running forward, not re-entering toward a resume point."""
        return _compare("==", self.rs(span), _const(0, _INT, span), span)

    def field_get(self, name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        return _attr_expr(self.self_name(span), name, typ, span)

    def field_set(self, name: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        return _attr_set(self.self_name(span), name, value, span)

    def temp(self, hint: str, typ: dict[str, Any]) -> str:
        name = f".ps_coro_{hint}_{len(self.temps) + 1}"
        self.temps.append({"name": name, "type": typ})
        return name

    def copy_out(self, span: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            _attr_set(
                self.self_name(span), tacc(local, "name"), _name(tacc(local, "name"), tacc(local, "type"), span), span
            )
            for local in self.locals
        ]

    def copy_in(self, span: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            _assign(tacc(local, "name"), self.field_get(tacc(local, "name"), tacc(local, "type"), span), span)
            for local in self.locals
        ]

    # build
    def _prologue_throw_edge(self, span: dict[str, Any]) -> list[dict[str, Any]]:
        """The throw injection for the two states no suspension point owns.

        An `athrow` delivered to a frame that never started (state PENDING)
        cannot raise inside the body — there is no live suspension point to
        re-enter. CPython raises the thrown exception without running the
        body; the async deferral moves that to the resume, so the prologue
        raises the code before the done-finish check and before `copy_in`.
        Positive states are the live suspension points, which inject their
        own check inside the `try` outline — the edge check must not fire
        there, or the generator's own handler would never see the code.
        Only async generators take this path: the sync kinds resolve the
        edge inside the `throw`/`close` method, so their frames never carry
        a pending throw in a non-positive state.

        A throw never reaches this prologue on an exhausted frame: the
        `athrow` method answers those rounds through the completion flag
        instead of storing the code.
        """
        if self.plan.kind != "async_generator":
            return []
        code = self.temp("throwedge", _INT)
        state = self.field_get(STATE, _INT, span)
        raise_node = _raise_node("Exception", span)
        tset(raise_node, "codeExpr", _name(code, _INT, span))
        return [
            _assign(code, self.field_get(THROW, _INT, span), span),
            _if(
                _compare("!=", _name(code, _INT, span), _const(0, _INT, span), span),
                [
                    _if(
                        _compare("==", state, _const(0, _INT, span), span),
                        [self.field_set(THROW, _const(0, _INT, span), span), raise_node],
                        [],
                        span,
                    )
                ],
                [],
                span,
            ),
        ]

    def _cancel_at_point(self, span: dict[str, Any]) -> list[dict[str, Any]]:
        """The cancellation delivery one suspension continuation performs.

        `task.cancel()` on a running task stores the frame with the loop
        (ps_cancel_store); when the task steps again the resume re-enters at
        this continuation, and the read here fires once: CancelledError
        raises inside the frame, at the suspension point, exactly where
        CPython's throw into the coroutine lands — so a `try` around the
        await sees it and `finally` cleanup runs. The check leads the
        continuation: the delivery replaces the wakeup, so the child is not
        re-polled and the timer not re-armed ahead of it.
        """
        hit = self.temp("cxl", _INT)
        call = _call_node(
            {"kind": "module", "module": "asyncio", "name": "cancel_take"},
            [self.self_name(span)],
            _INT,
            span,
            "ps_cancel_take",
        )
        return [
            _assign(hit, call, span),
            _if(
                _compare("!=", _name(hit, _INT, span), _const(0, _INT, span), span),
                [_ir.raise_stmt("CancelledError", _mk_span(span), tacc(RESERVED_EXCEPTIONS, "CancelledError"), None)],
                [],
                span,
            ),
        ]

    def _throw_at_point(self, span: dict[str, Any]) -> dict[str, Any]:
        """The conditional raise one suspension point performs on its resume.

        The resume re-enters at this yield: a pending `.ps_throw` code (the
        `throw`/`close` caller stored it) raises here, inside the `try`
        outline the yield sits under, so the generator's handler sees it the
        way CPython's frame does. The code lands in a temp first: the field
        clears before the raise (the delivery is once, and a handler that
        yields again resumes clean), so the raise reads the temp, not the
        field it just cleared.
        """
        code = self.temp("throw", _INT)
        read = _assign(code, self.field_get(THROW, _INT, span), span)
        cleared = self.field_set(THROW, _const(0, _INT, span), span)
        raise_node = _raise_node("Exception", span)
        tset(raise_node, "codeExpr", _name(code, _INT, span))
        return [
            read,
            _if(
                _compare("!=", _name(code, _INT, span), _const(0, _INT, span), span),
                [cleared, raise_node],
                [],
                span,
            ),
        ]

    def build(self) -> tuple[dict[str, Any], dict[str, Any]]:
        if tget(self.fn, "boxed"):
            raise CoroError("a resumable whose locals an island plan owns is not lowered yet", self.span)
        span = self.span
        body = self._block(tacc(self.fn, "body"))
        prologue = [
            _assign(RESUME, self.field_get(STATE, _INT, span), span),
            *self._prologue_throw_edge(span),
            *self.kind.prologue_entry(self, span),
            _if(_compare("==", self.rs(span), _const(DONE, _INT, span), span), self.kind.finish(self, span), [], span),
            self.field_set(STATE, _const(DONE, _INT, span), span),
            *self.copy_in(span),
        ]
        # G2b: a `throw`/`close` left an exception code on the frame. The
        # resume re-enters at the suspension point and raises the code
        # there, so the generator's live `try` outline catches it the way
        # CPython's frame does: a handler that matches runs, and a code
        # nothing matches propagates out of the resume and out of the
        # `throw`/`close` call site.
        resume = {
            "params": [{"name": SELF, "type": self.frame_t}],
            "locals": [
                {"name": SELF, "type": self.frame_t},
                {"name": RESUME, "type": _INT},
                *self.locals,
                *self.temps,
            ],
            "body": [*prologue, *body, *self.kind.finish(self, span)],
            "span": span,
        }
        fields = [{"name": STATE, "type": _INT}]
        if self.plan.kind in {"coroutine", "async_generator"}:
            # `.ps_task` is field 1 on every loop-driven frame: the run loop in
            # ps_loop.c reads the resume cell at a fixed offset.
            fields.append({"name": TASK, "type": _RESUME_FUNC})
        fields.append({"name": RESULT, "type": self.plan.elem})
        if self.plan.kind == "async_generator":
            # G2b's throw slot and the consume flag pin to fields 3 and 4 on
            # every async generator frame: a consumer holding the frame through
            # an `AsyncIterator[T]` parameter (the synthetic protocol type,
            # whose declared layout is exactly this prefix) reads the result
            # and clears the round flag at fixed offsets without knowing the
            # frame's site. SEND and EXC trail behind them because their
            # presence varies per frame. The consume protocol itself: a yield
            # answers COMPLETE for the round with the flag set, the prologue
            # short-circuits re-polls of the completed round, and the
            # consumer's await continuation clears the flag when it reads the
            # result, so the next round's first poll drives on.
            fields.append({"name": THROW, "type": _INT})
            fields.append({"name": YREADY, "type": _INT})
        if self.plan.kind == "generator" and tget(self.plan.ret, "kind") != "none":
            # The value a `return v` in the generator carries (CPython's
            # StopIteration.value). Only frames whose annotation spells a
            # return type carry the field, so layouts that never return a
            # value stay byte-identical.
            fields.append({"name": STOP, "type": self.plan.ret})
        if tget(self.plan.send, "kind") != "none":
            # The value a `send()` delivers into the generator.
            fields.append({"name": SEND, "type": self.plan.send})
        if self.exc_used:
            # The exception a suspended `except` body keeps. Only frames that
            # can suspend inside a handler carry the field, so layouts that
            # never suspend inside a try stay byte-identical.
            fields.append({"name": EXC, "type": dict(_EXC)})
        if self.plan.kind == "generator":
            # G2b: the exception code a `throw`/`close` injects at the next
            # resume. Coroutine frames do not carry it, so their layout stays
            # byte-identical.
            fields.append({"name": THROW, "type": _INT})
        fields.extend(self.locals)
        frame = {
            "name": self.plan.frame,
            "fields": fields,
            "methods": self.kind.methods(self, resume),
            "span": span,
        }
        return self._wrapper(), frame, self._forwarder(resume)

    def _forwarder(self, resume: dict[str, Any]) -> dict[str, Any]:
        """`coro.<name>.resume(frame) -> int` as a module-level function.

        The run loop reaches the resume body through a callable cell (the
        `func` type is the only function-address value in the IR), and a
        closure cell can only name a module-level function. The frame class
        keeps its `resume` method; this forwarder just calls it.
        """
        if self.plan.kind not in {"coroutine", "async_generator"}:
            return None
        span = self.span
        self_arg = _name(SELF, self.frame_t, span)
        call = _call_node({"kind": "function", "name": f"cls.{self.plan.frame}.resume"}, [self_arg], dict(_INT), span)
        return {
            "name": f"{self.plan.frame}.resume",
            "params": [{"name": SELF, "type": self.frame_t}],
            "returnType": dict(_INT),
            "locals": [{"name": SELF, "type": self.frame_t}],
            "body": [_return_node(call, span)],
            "span": span,
        }

    def _wrapper(self) -> dict[str, Any]:
        span = self.span
        lifted = bool(self.captured)
        slot = ".ps_coro_frame"
        make = _call_node({"kind": "class", "name": self.plan.frame}, [], self.frame_t, span)
        target = _name(slot, self.frame_t, span)
        body = [_assign(slot, make, span)]
        if lifted:
            # The G3b lift: the wrapper is the env-first closure body, so
            # the captured names read through the env pointer the emitter
            # binds by name, and every parameter (the closure's own) comes
            # in as a plain argument. Each captured name and each parameter
            # stores into the frame; the resume body reads them there.
            for item in self.captured:
                body.append(
                    _attr_set(target, tacc(item, "name"), _name(tacc(item, "name"), tacc(item, "type"), span), span)
                )
        for param in tacc(self.fn, "params"):
            if tacc(param, "name") == ".ps_env":
                continue
            body.append(
                _attr_set(target, tacc(param, "name"), _name(tacc(param, "name"), tacc(param, "type"), span), span)
            )
        if self.plan.kind in {"coroutine", "async_generator"}:
            # The run loop reaches the resume body through this cell
            # (ps_loop.c reads field 1).
            body.append(
                _attr_set(
                    target,
                    TASK,
                    _ir.closure(f"{self.plan.frame}.resume", [], _mk_type(_RESUME_FUNC), _mk_span(span)),
                    span,
                )
            )
        if tget(self.plan.send, "kind") != "none":
            # `.ps_send` is the one field read before any write by design: a
            # frame no `send()` ever touched must still answer the none
            # representation at the yield expression, and calloc-zeroed
            # memory is not one (the optional's none carries a constructed
            # empty buffer). Initialize it to the send type's zero.
            from pyscriptc.lower._core import _zero

            body.append(_attr_set(target, SEND, _zero(self.plan.send, span), span))
        out_t = self.frame_t
        if self.plan.manager:
            # `@contextmanager`: wrap the frame in the context-manager object
            # and return that; `with cm(...) as v` drives it.
            out_t = {"kind": "class", "name": self.plan.manager}
            mslot = ".ps_cm"
            made = _call_node({"kind": "class", "name": self.plan.manager}, [], out_t, span)
            mtarget = _name(mslot, out_t, span)
            body.append(_assign(mslot, made, span))
            body.append(_attr_set(mtarget, GEN, target, span))
            body.append(_return_node(mtarget, span))
            params_locals = [{"name": tacc(p, "name"), "type": tacc(p, "type")} for p in tacc(self.fn, "params")]
            return {
                "name": tacc(self.fn, "name"),
                "params": tacc(self.fn, "params"),
                "returnType": out_t,
                "locals": [*params_locals, {"name": slot, "type": self.frame_t}, {"name": mslot, "type": out_t}],
                "body": body,
                "span": span,
            }
        body.append(_return_node(target, span))
        params_locals = [
            {"name": tacc(p, "name"), "type": tacc(p, "type")}
            for p in tacc(self.fn, "params")
            if tacc(p, "name") != ".ps_env"
        ]
        return {
            "name": tacc(self.fn, "name"),
            "params": [p for p in tacc(self.fn, "params") if tacc(p, "name") != ".ps_env"],
            "returnType": self.frame_t,
            "locals": [*params_locals, {"name": slot, "type": self.frame_t}],
            "body": body,
            "span": span,
        }

    # guard transform
    def _block(self, stmts: list[Any]) -> list[dict[str, Any]]:
        """Re-entrant form of a statement list.

        Suspend ids are numbered in preorder, so the ids under one statement
        form a contiguous range. On resume `rs` holds the target id: plain
        statements before a suspending one run only when `rs == 0`, and a
        suspending statement whose ids all lie below the target is skipped
        (`rs <= hi`). `rs` returns to 0 at the resume point itself, so the
        statements after the last suspending one need no guard.

        Each statement is read as the typed node `dict_to_node` spells
        (`_walk_node`); the pieces this returns stay the dict IR the frame
        record carries, so the conversion happens once on the way in and
        the output needs no pass back out.
        """
        nodes = [_walk_node(stmt) for stmt in stmts]
        suspending = [index for index, stmt in enumerate(nodes) if _suspends(stmt, self.kind.marker)]
        if not suspending:
            return [self._plain(stmt) for stmt in nodes]
        last = suspending[-1]
        out: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        for index, stmt in enumerate(nodes):
            if index not in suspending:
                if index < last:
                    pending.append(self._plain(stmt))
                else:
                    out.append(self._plain(stmt))
                continue
            span = _node_span(stmt)
            if pending:
                out.append(_if(self.fresh(span), pending, [], span))
                pending = []
            lowered = self._suspending(stmt)
            if index < last:
                out.append(_if(_compare("<=", self.rs(span), _const(self.points, _INT, span), span), lowered, [], span))
            else:
                out.extend(lowered)
        return out

    def _suspending(self, stmt: Any) -> list[dict[str, Any]]:
        span = _node_span(stmt)
        kind = _node_kind(stmt)
        if kind == "expr":
            # The expansions read the marker through the node accessors:
            # a typed call answers with its fields, and a marker carrying
            # dict-only keys (`recv`/`recvType`, `prim_op`/`prim_elem`/
            # `thread_elem`, `wait_for`) stayed a whole dict at the walk,
            # so `_call_str`/`_call_type` still find them. Each expansion
            # takes the marker call's argument list (and the dict-only
            # extras it needs) so its own signature stays on lowered
            # types.
            expr = _node_expr(stmt)
            args: list[Any]
            if isinstance(expr, IrNode):
                args = expr.args or []
            elif isinstance(expr, dict):
                args = tget(expr, "args") or []
            else:
                args = []
            # The five operand expansions all read the marker's first
            # argument — a `name` node — for its slot and type. The pair is
            # spelled here, where the `Any`-typed statement makes the
            # typed-or-dict reads free, and passed down as a plain record.
            ref: dict[str, Any] = {"id": "", "type": _NONE}
            operand = args[0] if args else None
            operand_t: dict[str, Any] = _NONE
            if isinstance(operand, IrNode):
                tset(ref, "id", operand.id)
                operand_t = node_to_dict(operand.type)
            elif isinstance(operand, dict):
                tset(ref, "id", tget(operand, "id") or "")
                operand_t = tget(operand, "type")
            if operand_t:
                tset(ref, "type", operand_t)
            if _is_marker(stmt, SLEEP_MARKER):
                return self._sleep(args, span, expr)
            if _is_marker(stmt, AWAIT_TASK_MARKER):
                return self._await_task(ref, span)
            if _is_marker(stmt, WAIT_FOR_MARKER):
                return self._wait_for(ref, args, span)
            if _is_marker(stmt, GATHER_MARKER):
                return self._gather(args, span)
            if _is_marker(stmt, PRIM_MARKER):
                return self._await_prim(
                    ref,
                    {
                        "prim_op": _call_str(expr, "prim_op", "lock_acquire"),
                        "prim_elem": _call_type(expr, "prim_elem"),
                    },
                    span,
                )
            if _is_marker(stmt, THREAD_MARKER):
                return self._await_thread(ref, {"thread_elem": _call_type(expr, "thread_elem")}, span)
            if _is_marker(stmt, PROC_MARKER):
                return self._await_proc(ref, span)
            if self.kind.awaits and _is_marker(stmt, AWAIT_MARKER):
                return self._await(ref, span, owned=_call_str(expr, "owned") == "1")
            if self.kind.yields and _is_marker(stmt, YIELD_MARKER):
                self.points += 1
                point = self.points
                value = args[0] if args else _const(None, _NONE, span)
                leave = [
                    *self.copy_out(span),
                    self.field_set(STATE, _const(point, _INT, span), span),
                    *self.kind.suspend(self, value, span),
                ]
                arrive = [_assign(RESUME, _const(0, _INT, span), span)]
                recv = _call_str(expr, "recv") or None
                if recv is not None:
                    # A yield used as an expression: the sent value (`.ps_send`,
                    # stored by `send()`) lands in the recv temp the lowering
                    # allocated for the marker's continuation. A frame whose
                    # send type is None has no `.ps_send` field and no `send()`
                    # method: `next()` delivers None, so the recv temp is the
                    # None singleton.
                    typ = _call_type(expr, "recvType")
                    arrive.append(
                        _assign(
                            recv,
                            _const(None, typ, span) if tget(typ, "kind") == "none" else self.field_get(SEND, typ, span),
                            span,
                        )
                    )
                    if tget(typ, "kind") != "none":
                        # The delivery is once (issue #1760): CPython's `next()`
                        # is `send(None)`, so a round no `send()` wrote must read
                        # the none representation, not the last sent value. The
                        # field resets right after the read — the zero of the
                        # send type is the constructor-empty optional for the
                        # types real programs send (the annotation spells an
                        # optional whenever `next()` rounds mix in), and the
                        # frame's calloc-initial state everywhere else.
                        from pyscriptc.lower._core import _zero

                        arrive.append(self.field_set(SEND, _zero(typ, span), span))
                # G2b (issue #438): a `throw`/`close` left an exception code
                # on the frame. The resume re-enters at this suspension
                # point and raises the code here, inside the `try` outline
                # that encloses the yield, so the generator's own handler
                # sees it the way CPython's frame does. A code no handler
                # matches propagates out of the resume and out of the
                # `throw`/`close` call site. The resume id resets to 0
                # *before* the raise: the handler the code lands in then
                # runs as a fresh entry (its own guard reads `rs == 0`), the
                # same way a `raise` in the try body reaches it.
                arrive = [arrive[0], *self._throw_at_point(span), *arrive[1:]]
                return [_if(self.fresh(span), leave, arrive, span)]
        if kind == "if":
            taken = self.temp("if", _BOOL)
            then = self._block(_node_then(stmt))
            then_hi = self.points
            other = self._block(_node_else(stmt))
            choose = _if(
                self.fresh(span),
                [_assign(taken, _node_cond(stmt), span)],
                [_assign(taken, _compare("<=", self.rs(span), _const(then_hi, _INT, span), span), span)],
                span,
            )
            return [choose, _if(_name(taken, _BOOL, span), then, other, span)]
        if kind == "while":
            again = self.temp("wh", _BOOL)
            body = self._block(_node_body(stmt))
            cond = _node_cond(stmt)
            enter = _if(
                self.fresh(span),
                [_assign(again, cond, span)],
                [_assign(again, _const(True, _BOOL, span), span)],
                span,
            )
            loop = {
                "kind": "while",
                "cond": _name(again, _BOOL, span),
                "body": [*body, _assign(again, cond, span)],
                "span": span,
            }
            return [enter, loop]
        if kind == "try":
            # `_try` and the try re-entry helpers still walk dict IR, so the
            # node converts back at this seam like the marker expansions.
            node = stmt if isinstance(stmt, dict) else node_to_dict(stmt)
            return self._try(node, tacc(node, "span"))
        raise CoroError("a suspension inside try or with is not lowered yet", span)

    # --- try ----------------------------------------------------------------

    def _try(self, stmt: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """Lower a `try` that holds a suspension into a re-entrant try.

        The try body runs inside the emitter's `ps.try.N` outline, so a
        suspension inside it unwinds that outline: the outline reports flow
        code 2 (suspended) instead of 1 (returned), the `finally` is skipped,
        and the suspension propagates out of the resume method. The resume
        re-enters the try, `ps_try_call` re-establishes the setjmp frame, and
        the guarded body picks up at the suspension point.

        The parts of the try need to know which one the resume belongs to.
        The suspension ids are numbered in preorder, so each part owns a
        contiguous range and the resume point (`rs`) names the part:

        - `rs` in the body's range: the body runs again and picks up at the
          suspension point.
        - `rs` in a handler's range: the body re-raises the exception the
          frame kept, so the callsite dispatches to that handler again and
          the handler picks up at its own suspension point.
        - `rs` in the `else` or the `finally` range: the body is skipped, so
          the try reaches its `else` (which runs only when the body fell
          through) and its `finally`.

        A handler that suspends keeps the exception it caught in the frame
        (`.ps_exc`), and the resume restores it, so a bare `raise` after the
        resume re-raises the exception the handler caught.
        """
        handlers = tget(stmt, "handlers") or []
        # The body owns the ids from here to the end of its own block.
        body_lo = self.points + 1
        body = self._block(tacc(stmt, "body"))
        body_hi = self.points
        # The handler ranges follow the body's, in source order.
        handler_ranges: list[tuple[int, int]] = []
        handler_bodies: list[list[dict[str, Any]]] = []
        for handler in handlers:
            lo = self.points + 1
            handler_bodies.append(self._block(tacc(handler, "body")))
            handler_ranges.append((lo, self.points))
        else_lo = self.points + 1
        orelse = self._block(tget(stmt, "orelse") or [])
        else_hi = self.points
        fin_lo = self.points + 1
        finalbody = self._block(tget(stmt, "finalbody") or [])
        fin_hi = self.points
        # The last id a handler owns: a resume past it belongs to the `else`
        # or the `finally`.
        handler_hi = handler_ranges[-1][1] if handler_ranges else body_hi

        # A handler that can suspend needs the frame to keep the exception it
        # caught, so the resume can re-raise it.
        suspending_handler = any(
            _suspends(stmt, self.kind.marker) for handler in handlers for stmt in tacc(handler, "body")
        )
        if suspending_handler:
            self.exc_used = True

        # The body runs on a fresh entry and on a resume inside the body. A
        # resume inside a handler re-raises the kept exception so the
        # callsite dispatches to that handler again; a resume inside the
        # `else` or the `finally` skips the body, so the try reaches them.
        body_statements: list[dict[str, Any]] = list(body)
        skip_body: list[dict[str, Any]] = []
        if suspending_handler:
            # A resume that landed in a handler re-raises the kept exception,
            # so the callsite dispatches to the same handler again. A resume
            # inside the `else` or the `finally` is past every handler, so
            # the body just ends and the try reaches them.
            skip_body = [
                _if(
                    _compare("<=", self.rs(span), _const(handler_hi, _INT, span), span),
                    self._reraise(span),
                    [],
                    span,
                )
            ]
        if body_lo > body_hi:
            # The body holds no suspension, so only a fresh entry runs it.
            new_body = [_if(self.fresh(span), body_statements, skip_body, span)]
        else:
            new_body = [
                _if(
                    _compare("<=", self.rs(span), _const(body_hi, _INT, span), span),
                    body_statements,
                    skip_body,
                    span,
                )
            ]

        new_handlers: list[dict[str, Any]] = []
        for handler, (lo, hi), hbody in zip(handlers, handler_ranges, handler_bodies, strict=True):
            statements: list[dict[str, Any]] = []
            if suspending_handler:
                # On a fresh entry the handler saves the exception it caught;
                # on a resume it restores it, so a bare `raise` after the
                # resume re-raises the right exception.
                statements.append(
                    _if(
                        self.fresh(span),
                        [self._save_exc(span)],
                        [self._restore_exc(span)],
                        span,
                    )
                )
            statements.extend(self._guard_part(span, hbody, lo, hi, handlers))
            new_handlers.append({**handler, "body": statements})
        new_try: dict[str, Any] = {
            "kind": "try",
            "body": new_body,
            "handlers": new_handlers,
            "span": span,
        }
        if tget(stmt, "orelse"):
            tset(new_try, "orelse", self._guard_part(span, orelse, else_lo, else_hi, handlers))
        if tget(stmt, "finalbody"):
            tset(new_try, "finalbody", self._guard_part(span, finalbody, fin_lo, fin_hi, handlers))
        for flag in ("brk", "cont"):
            if tget(stmt, flag) is not None:
                tset(new_try, flag, tacc(stmt, flag))
        return [new_try]

    def _guard_part(
        self,
        span: dict[str, Any],
        statements: list[dict[str, Any]],
        lo: int,
        hi: int,
        handlers: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Guard one part of a try by the suspension ids it owns.

        A part runs on a fresh entry (`rs == 0`) and on a resume whose target
        is one of its own ids. A part with no ids of its own runs only on a
        fresh entry.
        """
        if not statements:
            return []
        if lo > hi:
            # The part holds no suspension, so a resume never belongs to it.
            # It still runs on a fresh entry.
            return [_if(self.fresh(span), statements, [], span)]
        return [
            _if(
                _compare("<=", self.rs(span), _const(hi, _INT, span), span),
                statements,
                [],
                span,
            )
        ]

    def _save_exc(self, span: dict[str, Any]) -> dict[str, Any]:
        """Store the exception the handler caught into the frame.

        The handler runs inside the callsite, where `ps_exc_current` is the
        exception being handled. The frame keeps it, so a suspension in the
        handler does not lose it.
        """
        call = _call_node(
            {"kind": "module", "module": "asyncio", "name": "current"},
            [],
            _EXC,
            span,
            "ps_exc_current",
        )
        return self.field_set(EXC, call, span)

    def _restore_exc(self, span: dict[str, Any]) -> dict[str, Any]:
        """Put the frame's exception back as the one being handled.

        A suspension inside a handler leaves the thread's current exception
        wherever the resumption happened to leave it. The resume puts the
        handler's own exception back, so a bare `raise` after the resume
        re-raises the exception the handler caught.
        """
        call = _call_node(
            {"kind": "module", "module": "asyncio", "name": "restore"},
            [self.field_get(EXC, _EXC, span)],
            _NONE,
            span,
            "ps_exc_restore",
        )
        return _expr_node(call, span)

    def _reraise(self, span: dict[str, Any]) -> list[dict[str, Any]]:
        """Re-raise the exception the frame kept, so the try dispatches again.

        The resume enters the try body while the suspension point lives in a
        handler. The body re-raises the saved exception, the outline's
        setjmp catches it, and the callsite dispatches to the same handler.
        """
        slot = self._exc_slot()
        reraised = _ir.raise_stmt("Exception", _mk_span(span), -1, None, True, slot)
        # The re-raise dict spells no message key (the bare-raise convention
        # `lower/_stmt_b._raise_node` documents); the typed node carries
        # message=None as that same state natively, so only a dict spelling
        # needs the explicit null back off.
        if isinstance(reraised, dict):
            reraised.pop("message", None)
        return [
            _assign(slot, self.field_get(EXC, _EXC, span), span),
            reraised,
        ]

    def _exc_slot(self) -> str:
        """The local that carries the frame's exception into a re-raise."""
        if self._exc_local is None:
            self._exc_local = self.temp("exc", _EXC)
        return self._exc_local

    def _await(self, ref: dict[str, Any], span: dict[str, Any], owned: bool = False) -> list[dict[str, Any]]:
        """Expand `__ps_await__(child)` into the child-poll suspension.

        The child frame is in the local the lowerer bound (the marker's
        argument names it). The parent polls the child through the loop
        (`ps_await_poll`); while the child reports pending the parent
        suspends with status 0, setting the resume point to this await so the
        next `resume()` re-polls the same child. When the child completes,
        its `.ps_result` field carries the awaited value into the lowerer's
        result temp.

        The poll reports three outcomes: pending (0), done (1) and failed
        (2). A failure means the child raised. The child may have raised on
        the loop's own stack, where no awaiter lives, so the loop parks the
        exception against the child frame; the parent re-raises it here
        (`ps_await_raise`), inside the parent's own body, so a `try` around
        the await sees it exactly where CPython's awaiter sees it.
        """
        self.points += 1
        point = self.points
        slot = tacc(ref, "id")
        child_t = tacc(ref, "type")
        child_frame = tacc(child_t, "name")
        result = _await_result_name(slot)
        done = self.temp("awd", _BOOL)
        failed = self.temp("awf", _BOOL)
        status = self.temp("aws", _INT)
        poll = _call_node(
            {"kind": "module", "module": "asyncio", "name": "await"},
            [_name(slot, child_t, span), self.self_name(span)],
            _INT,
            span,
            "ps_await_poll",
        )
        result_t = self._await_result_type_of(child_t)
        if result_t is None:
            raise CoroError(f"await of an unknown coroutine frame {child_frame}", self.span)
        read = _attr_expr(_name(slot, child_t, span), RESULT, result_t, span)
        consume = False
        for plan in self.plans.values():
            if plan.frame == child_frame and plan.kind == "async_generator":
                consume = True
        if child_frame.startswith(("coro.aiter.", "coro.agen.")):
            # A frame held through the synthetic protocol type: no plan in
            # this unit names it, but the pinned prefix puts the round flag
            # at the same offset the synthetic class declares.
            consume = True
        releasable = owned and not consume
        fail_release: list[dict[str, Any]] = []
        if releasable:
            # A failed inline-born frame is exactly as dead as a completed
            # one - the failure path is where StopAsyncIteration ends every
            # async-for loop, so this is the hot release. It must fire before
            # the re-raise: the raise unwinds.
            fail_release.append(
                _expr_node(
                    _call_node(
                        {"kind": "module", "module": "asyncio", "name": "frame_release"},
                        [_name(slot, child_t, span)],
                        _NONE,
                        span,
                        "ps_coro_frame_release",
                    ),
                    span,
                )
            )
        pending = [
            _assign(done, _compare("==", _name(status, _INT, span), _const(COMPLETE, _INT, span), span), span),
            # A hybrid frame's yield answers ROUND: the round produced its
            # value, which the consumer reads exactly like a completion.
            _if(
                _compare("==", _name(status, _INT, span), _const(ROUND, _INT, span), span),
                [_assign(done, _const(True, _BOOL, span), span)],
                [],
                span,
            ),
            _assign(failed, _compare("==", _name(status, _INT, span), _const(FAILED, _INT, span), span), span),
            # A failed child re-raises here, before the parent parks: the
            # exception belongs to the parent's frame, not to the child's.
            _if(
                _name(failed, _BOOL, span),
                [
                    *fail_release,
                    _expr_node(
                        _call_node(
                            {"kind": "module", "module": "asyncio", "name": "raise"},
                            [_name(slot, child_t, span)],
                            _NONE,
                            span,
                            "ps_await_raise",
                        ),
                        span,
                    )
                ],
                [],
                span,
            ),
            _if(
                _name(done, _BOOL, span),
                [],
                [
                    _expr_node(
                        _call_node(
                            {"kind": "module", "module": "asyncio", "name": "wait"},
                            [_name(slot, child_t, span), self.self_name(span)],
                            _NONE,
                            span,
                            "ps_loop_wait",
                        ),
                        span,
                    ),
                    _if(
                        _const(True, _BOOL, span),
                        self.kind.park(self, _const(0, _INT, span), span),
                        [],
                        span,
                    ),
                ],
                span,
            ),
        ]
        # Fresh entry: copy out, mark the point, poll. Re-entry: re-poll the
        # same child (state still names this point, so a second suspension
        # comes back here). Both paths read the result only once the child
        # reports done.
        leave = [
            *self.copy_out(span),
            self.field_set(STATE, _const(point, _INT, span), span),
            _assign(status, poll, span),
            *pending,
        ]
        arrive = [
            _assign(RESUME, _const(0, _INT, span), span),
            *self._cancel_at_point(span),
            _assign(status, poll, span),
            *pending,
        ]
        result_set = [_assign(result, read, span)] if result is not None else []
        if consume:
            # Consume the round: the value is read, so the ready flag
            # clears and the next `__anext__` drive advances the body
            # instead of short-circuiting in the prologue.
            result_set.append(_attr_set(_name(slot, child_t, span), YREADY, _const(0, _INT, span), span))
        if releasable:
            # Slice (e) of the step-3 layout program: the frame was born
            # inline in the await expression, so the consume is its death -
            # singly referenced, never retained anywhere, and this statement
            # runs exactly once per completion (a pending round parks above,
            # a failure re-raises before the read). Async generator rounds
            # keep their frame (consume) and aliased awaits stay out (no
            # owned stamp) - both documented residuals.
            result_set.append(
                _expr_node(
                    _call_node(
                        {"kind": "module", "module": "asyncio", "name": "frame_release"},
                        [_name(slot, child_t, span)],
                        _NONE,
                        span,
                        "ps_coro_frame_release",
                    ),
                    span,
                )
            )
        return [
            _if(self.fresh(span), leave, arrive, span),
            *result_set,
        ]

    def _await_result_type(self, child_frame: str) -> dict[str, Any]:
        for plan in self.plans.values():
            if plan.frame == child_frame:
                return plan.elem
        raise CoroError(f"await of an unknown coroutine frame {child_frame}", self.span)

    def _await_result_type_of(self, child_t: dict[str, Any]) -> dict[str, Any] | None:
        """The result type for a child type, or None when nothing proves it.

        The synthetic `AsyncIterator[T]` protocol type carries the element on
        the type itself: the frame behind it is pinned to the same prefix, so
        the element the annotation names is exactly what the result field
        holds."""
        try:
            return self._await_result_type(str(tget(child_t, "name", "")))
        except CoroError:
            pass
        if str(tget(child_t, "name", "")).startswith(("coro.aiter.", "coro.agen.")):
            return tget(child_t, "elem")
        return None

    def _await_task(self, ref: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """Expand `__ps_await_task__(task)` into the task-await suspension.

        The task is in the local the lowerer bound (the marker's argument
        names it). The parent asks the loop to park it on the task: the call
        returns 0 while the task is still running, and the parent suspends
        with status 0. The loop re-queues the parent when the task finishes,
        and the parent then reads the result out of the task.

        Status 2 means the task failed: the task runs on the loop's own
        stack, so its exception was parked in the record, and the awaiting
        parent re-raises it here (ps_task_failure) inside the parent's own
        body, where its try sees it.
        """
        self.points += 1
        point = self.points
        slot = tacc(ref, "id")
        task_t = tacc(ref, "type")
        result = _await_result_name(slot)
        elem = tacc(task_t, "elem")
        failed = self.temp("awtf", _BOOL)
        status = self.temp("awts", _INT)
        park = _call_node(
            {"kind": "module", "module": "asyncio", "name": "task_await"},
            [_name(slot, task_t, span), self.self_name(span)],
            _INT,
            span,
            "ps_task_await",
        )
        read = _call_node(
            {"kind": "module", "module": "asyncio", "name": "task_result"},
            [_name(slot, task_t, span)],
            elem,
            span,
            "ps_task_result",
        )
        raise_here = _expr_node(
            _call_node(
                {"kind": "module", "module": "asyncio", "name": "task_failure"},
                [_name(slot, task_t, span)],
                _NONE,
                span,
                "ps_task_failure",
            ),
            span,
        )
        # Fresh entry: copy out, mark the point, park. Re-entry: the task
        # finished and the loop woke the parent, so fall through to the read.
        leave = [
            *self.copy_out(span),
            self.field_set(STATE, _const(point, _INT, span), span),
            *self._task_park(park, raise_here, failed, status, span),
        ]
        arrive = [
            _assign(RESUME, _const(0, _INT, span), span),
            *self._cancel_at_point(span),
            *self._task_park(park, raise_here, failed, status, span),
        ]
        # A cancelled task raises CancelledError in the awaiting frame
        # instead of producing a result.
        cancelled = _if(
            _compare("==", _name(status, _INT, span), _const(CANCELLED, _INT, span), span),
            [_ir.raise_stmt("CancelledError", _mk_span(span), tacc(RESERVED_EXCEPTIONS, "CancelledError"), None)],
            [],
            span,
        )
        result_set = [_assign(result, read, span)] if tget(elem, "kind") != "none" else []
        return [
            _if(self.fresh(span), leave, arrive, span),
            cancelled,
            *result_set,
        ]

    def _wait_for(self, ref: dict[str, Any], args: list[Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """Expand `__ps_wait_for__(task, delay)` into the deadline suspension.

        The task wraps the awaited coroutine (the lowerer created it before
        the marker). Fresh entry: park the frame on the task with the
        deadline armed. Re-entry: the deadline either fired (the loop
        cancelled the task, this frame raises TimeoutError) or the task
        completed (the result reads out of the task's frame).
        """
        self.points += 1
        point = self.points
        slot = tacc(ref, "id")
        task_t = tacc(ref, "type")
        delay = args[1]
        result = _await_result_name(slot)
        elem = tacc(task_t, "elem")
        park = _call_node(
            {"kind": "module", "module": "asyncio", "name": "task_wait_for"},
            [_name(slot, task_t, span), delay, self.self_name(span)],
            _INT,
            span,
            "ps_task_wait_for",
        )
        outcome = _call_node(
            {"kind": "module", "module": "asyncio", "name": "task_wait_outcome"},
            [_name(slot, task_t, span), self.self_name(span)],
            _INT,
            span,
            "ps_task_wait_outcome",
        )
        read = _call_node(
            {"kind": "module", "module": "asyncio", "name": "task_result"},
            [_name(slot, task_t, span)],
            elem,
            span,
            "ps_task_result",
        )
        # Fresh entry: copy out, mark the point, park while the task runs.
        leave = [
            *self.copy_out(span),
            self.field_set(STATE, _const(point, _INT, span), span),
            _if(
                _compare("==", park, _const(0, _INT, span), span),
                self.kind.park(self, _const(0, _INT, span), span),
                [],
                span,
            ),
        ]
        # Re-entry: the loop woke this frame. The deadline either fired
        # (raise TimeoutError) or the task completed (read the result).
        arrive = [
            _assign(RESUME, _const(0, _INT, span), span),
            *self._cancel_at_point(span),
            _if(
                _compare("==", outcome, _const(1, _INT, span), span),
                [_ir.raise_stmt("TimeoutError", _mk_span(span), -1, None)],
                [],
                span,
            ),
        ]
        result_set = [_assign(result, read, span)] if tget(elem, "kind") != "none" else []
        return [
            _if(self.fresh(span), leave, arrive, span),
            *result_set,
        ]

    def _gather(self, args: list[Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """Expand `__ps_gather__(task1, ...)` into the compositional park.

        Every operand is a task on the shared loop. Both entries arm the
        frame's rows afresh — the re-arm is idempotent, so a frame cancelled
        out of the gather never leaks stale rows into a later one. The scan
        answers 2 on a child failure (the first exception propagates the way
        CPython's gather propagates it, ahead of the other completions), 3
        on a child cancellation, 1 when every child completed, and 0 while
        something still runs — the 0 parks the frame on every unfinished
        child, so the first completion wakes it and the scan runs again.
        """
        self.points += 1
        point = self.points
        operands: list[tuple[str, dict[str, Any]]] = []
        for operand in args:
            if isinstance(operand, IrNode):
                operands.append((operand.id, node_to_dict(operand.type)))
            elif isinstance(operand, dict):
                operands.append((tget(operand, "id") or "", tget(operand, "type")))
        assert operands
        elem = tacc(operands[0][1], "elem")
        result = _await_result_name(operands[0][0])
        status = self.temp("gths", _INT)

        def arm_calls() -> list[dict[str, Any]]:
            out = [
                _expr_node(
                    _call_node(
                        {"kind": "module", "module": "asyncio", "name": "gather_drop"},
                        [self.self_name(span)],
                        _NONE,
                        span,
                        "ps_gather_drop",
                    ),
                    span,
                )
            ]
            for slot, task_t in operands:
                out.append(
                    _expr_node(
                        _call_node(
                            {"kind": "module", "module": "asyncio", "name": "gather_arm"},
                            [self.self_name(span), _name(slot, task_t, span)],
                            _NONE,
                            span,
                            "ps_gather_arm",
                        ),
                        span,
                    )
                )
            return out

        scan = _call_node(
            {"kind": "module", "module": "asyncio", "name": "gather_park"},
            [self.self_name(span)],
            _INT,
            span,
            "ps_gather_park",
        )
        failure = _expr_node(
            _call_node(
                {"kind": "module", "module": "asyncio", "name": "gather_failure"},
                [self.self_name(span)],
                _NONE,
                span,
                "ps_gather_failure",
            ),
            span,
        )
        scan_park = [
            *arm_calls(),
            # The prologue writes the terminal state up front on every
            # resume, so the point id must be re-written on every pass that
            # can park — a re-park out of the arrive path is what a
            # staggered completion does, and without this the next wake
            # would read DONE and finish the frame mid-await.
            self.field_set(STATE, _const(point, _INT, span), span),
            _assign(status, scan, span),
            _if(_compare("==", _name(status, _INT, span), _const(FAILED, _INT, span), span), [failure], [], span),
            _if(
                _compare("==", _name(status, _INT, span), _const(CANCELLED, _INT, span), span),
                [_ir.raise_stmt("CancelledError", _mk_span(span), tacc(RESERVED_EXCEPTIONS, "CancelledError"), None)],
                [],
                span,
            ),
            _if(
                _compare("==", _name(status, _INT, span), _const(0, _INT, span), span),
                self.kind.park(self, _const(0, _INT, span), span),
                [],
                span,
            ),
        ]
        leave = [
            *self.copy_out(span),
            self.field_set(STATE, _const(point, _INT, span), span),
            *scan_park,
        ]
        arrive = [_assign(RESUME, _const(0, _INT, span), span), *self._cancel_at_point(span), *scan_park]
        # Every child completed: the answer is the list of the results in
        # argument order, each read out of its task the way `await task`
        # reads one.
        if tget(elem, "kind") == "none":
            reads = [_const(None, dict(_NONE), span) for _slot, _t in operands]
        else:
            reads = [
                _call_node(
                    {"kind": "module", "module": "asyncio", "name": "task_result"},
                    [_name(slot, task_t, span)],
                    elem,
                    span,
                    "ps_task_result",
                )
                for slot, task_t in operands
            ]
        display = _ir.list_lit(
            [dict_to_node(read) if isinstance(read, dict) else read for read in reads],
            _ir.t_list(dict_to_type(elem)),
            _mk_span(span),
        )
        return [
            _if(self.fresh(span), leave, arrive, span),
            _assign(result, display, span),
        ]

    def _task_park(
        self, park: dict[str, Any], raise_here: dict[str, Any], failed: str, status: str, span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Park on the task, or re-raise its failure before the parent parks."""
        return [
            _assign(status, park, span),
            _assign(failed, _compare("==", _name(status, _INT, span), _const(FAILED, _INT, span), span), span),
            _if(_name(failed, _BOOL, span), [raise_here], [], span),
            _if(
                _compare("==", _name(status, _INT, span), _const(0, _INT, span), span),
                self.kind.park(self, _const(0, _INT, span), span),
                [],
                span,
            ),
        ]

    def _await_prim(self, ref: dict[str, Any], extras: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """Expand `__ps_await_prim__(prim)` into the cooperative park.

        The primitive is in the local the lowerer bound (the marker's
        argument names it). The runtime call takes the primitive or parks
        the running task on it: the call returns 1 when the primitive
        served the request right away and 0 when the caller has to wait.
        On the 0 the frame suspends with status 0; the primitive wakes the
        task when it can serve the request, and the resume falls through.

        The operation rides on the marker: the lock, the event, the
        semaphore and the queue each have their own runtime call.
        """
        self.points += 1
        point = self.points
        slot = tacc(ref, "id")
        prim_t = tacc(ref, "type")
        op = tacc(extras, "prim_op")
        symbol = _PRIM_SYMBOLS.get(op)
        if symbol is None:
            raise CoroError(f"the asyncio primitive operation {op} is not lowered", span)
        park = _call_node(
            {"kind": "module", "module": "asyncio", "name": op},
            [_name(slot, prim_t, span)],
            _INT,
            span,
            symbol,
        )
        leave = [
            *self.copy_out(span),
            self.field_set(STATE, _const(point, _INT, span), span),
            _if(
                _compare("==", park, _const(0, _INT, span), span),
                self.kind.park(self, _const(0, _INT, span), span),
                [],
                span,
            ),
        ]
        arrive = [_assign(RESUME, _const(0, _INT, span), span), *self._cancel_at_point(span)]
        if op in {"queue_get", "stream_read", "server_accept", "stream_connect"}:
            # A put wakes the parked getter, but the element stays in the
            # queue: the getter takes it on the resume. A take that finds
            # the queue empty again (another getter was faster) parks the
            # task once more, at the same point.
            #
            # The stream read is the same shape: the socket may have
            # delivered a partial line (or a short read), so the resume
            # parks again until the request is satisfiable.
            arrive = [
                _assign(RESUME, _const(0, _INT, span), span),
                *self._cancel_at_point(span),
                _if(
                    _compare("==", park, _const(0, _INT, span), span),
                    self.kind.park(self, _const(0, _INT, span), span),
                    [],
                    span,
                ),
            ]
        out: list[dict[str, Any]] = [_if(self.fresh(span), leave, arrive, span)]
        if op == "queue_get":
            # The queue's element rides out of the record's `taken` slot: the
            # take put it there, and the frame reads it in the same resume.
            elem = tacc(extras, "prim_elem")
            if tget(elem, "kind") != "none":
                read = _call_node(
                    {"kind": "module", "module": "asyncio", "name": "queue_taken"},
                    [_name(slot, prim_t, span)],
                    elem,
                    span,
                    "ps_aqueue_taken",
                )
                out.append(_assign(_await_result_name(slot), read, span))
        return out

    def _await_thread(self, ref: dict[str, Any], extras: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """Expand `__ps_await_thread__(call)` into the thread park.

        The call record is in the local the lowerer bound. The runtime call
        polls the worker: it returns 0 while the worker runs and 1 when the
        call returned. On the 0 the frame suspends with status 0; the loop
        re-queues the task when the worker marks the record done.
        """
        self.points += 1
        point = self.points
        slot = tacc(ref, "id")
        call_t = tacc(ref, "type")
        elem = tacc(extras, "thread_elem")
        park = _call_node(
            {"kind": "module", "module": "asyncio", "name": "to_thread_park"},
            [_name(slot, call_t, span)],
            _NONE,
            span,
            "ps_to_thread_park",
        )
        poll = _call_node(
            {"kind": "module", "module": "asyncio", "name": "to_thread_poll"},
            [_name(slot, call_t, span)],
            _INT,
            span,
            "ps_to_thread_poll",
        )
        leave = [
            *self.copy_out(span),
            self.field_set(STATE, _const(point, _INT, span), span),
            _expr_node(park, span),
            _if(
                _compare("==", poll, _const(0, _INT, span), span),
                self.kind.park(self, _const(0, _INT, span), span),
                [],
                span,
            ),
        ]
        arrive = [_assign(RESUME, _const(0, _INT, span), span), *self._cancel_at_point(span)]
        out: list[dict[str, Any]] = [_if(self.fresh(span), leave, arrive, span)]
        if tget(elem, "kind") != "none":
            read = _call_node(
                {"kind": "module", "module": "asyncio", "name": "to_thread_result"},
                [_name(slot, call_t, span)],
                elem,
                span,
                "ps_to_thread_result",
            )
            out.append(_assign(_await_result_name(slot), read, span))
        return out

    def _await_proc(self, ref: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
        """Expand `__ps_await_proc__(proc)` into the process park.

        The runtime call polls the child: it returns 0 while the child runs
        and 1 when the child exited. On the 0 the frame suspends with
        status 0; the loop's process pump reaps the child and wakes the
        task, and the resume reads the exit code out of the record.
        """
        self.points += 1
        point = self.points
        slot = tacc(ref, "id")
        proc_t = tacc(ref, "type")
        park = _call_node(
            {"kind": "module", "module": "asyncio", "name": "proc_wait"},
            [_name(slot, proc_t, span)],
            _INT,
            span,
            "ps_aproc_wait",
        )
        leave = [
            *self.copy_out(span),
            self.field_set(STATE, _const(point, _INT, span), span),
            _if(
                _compare("==", park, _const(0, _INT, span), span),
                self.kind.park(self, _const(0, _INT, span), span),
                [],
                span,
            ),
        ]
        arrive = [_assign(RESUME, _const(0, _INT, span), span), *self._cancel_at_point(span)]
        out: list[dict[str, Any]] = [_if(self.fresh(span), leave, arrive, span)]
        # The exit code of the reaped child: the wait's result.
        code = _call_node(
            {"kind": "module", "module": "asyncio", "name": "proc_code"},
            [_name(slot, proc_t, span)],
            _INT,
            span,
            "ps_aproc_code_of",
        )
        out.append(_assign(_await_result_name(slot), code, span))
        return out

    def _sleep(self, args: list[Any], span: dict[str, Any], expr: Any = None) -> list[dict[str, Any]]:
        """Expand `__ps_sleep__(delay)` into arm-then-suspend.

        The timer table is keyed by frame; the loop re-queues this frame when
        the deadline passes and the resume enters at this point again (the
        state field below), falling straight through the armed call.

        `__ps_sleep__(delay, value)` is the `result=` form: the value pins
        into the await's result local before the copy-out, so it survives
        the suspension untouched — CPython's sleep answers exactly the value
        it was given, so the resume never needs the runtime for it.
        """
        self.points += 1
        point = self.points
        delay = args[0]
        arm = _call_node(
            {"kind": "module", "module": "asyncio", "name": "sleep"},
            [_name(SELF, self.frame_t, span), delay],
            _NONE,
            span,
            "ps_loop_sleep",
        )
        pin: list[dict[str, Any]] = []
        slot = _call_str(expr, "sleep_slot") or None
        if slot is not None and len(args) > 1:
            pin = [_assign(slot, args[1], span)]
        leave = [
            *pin,
            *self.copy_out(span),
            self.field_set(STATE, _const(point, _INT, span), span),
            _expr_node(arm, span),
            *self.kind.park(self, _const(0, _INT, span), span),
        ]
        arrive = [_assign(RESUME, _const(0, _INT, span), span), *self._cancel_at_point(span)]
        return [_if(self.fresh(span), leave, arrive, span)]

    def _plain(self, stmt: Any) -> dict[str, Any]:
        """A statement without suspensions: only `return` changes meaning.

        The node arrives as the typed record `_walk_node` produced (or the
        dict an uncovered kind stayed as). The `if`/`while` rebuilds go
        through the typed factories for a typed node — the `{**stmt}`
        splat has no typed spelling — while a dict node keeps the splat,
        since its children may carry kinds the schema does not cover.
        """
        kind = _node_kind(stmt)
        span = _node_span(stmt)
        if kind == "return":
            value = _node_value(stmt)
            if _is_return_marker(value):
                # `return v`: the frame carries the value — a coroutine in
                # its `result` field, a generator in its `stop` field — and
                # completes. Wrapped in an always-true if so the caller
                # keeps a single statement per input.
                result = value.args[0] if isinstance(value, IrNode) else tacc(value, "args")[0]
                # A None-typed result stays out of the frame: the field holds
                # the singleton, so the store is a no-op at the ABI and the
                # const has no runtime value to emit.
                result_kind = _const_type_kind(result)
                leave = (
                    []
                    if result_kind == "none"
                    else [self.field_set(RESULT if self.plan.kind == "coroutine" else STOP, result, span)]
                )
                leave = [*leave, *self.kind.finish(self, span)]
                return _if(_const(True, _BOOL, span), leave, [], span)
            finish = self.kind.finish(self, span)
            return finish[0] if len(finish) == 1 else _if(_const(True, _BOOL, span), finish, [], span)
        if kind == "if":
            then = [self._plain(s) for s in _node_then(stmt)]
            other = [self._plain(s) for s in _node_else(stmt)]
            if isinstance(stmt, dict):
                return {**stmt, "then": then, "else": other}
            else_ = None if stmt.else_ is None else [dict_to_node(s) for s in other]
            return _ir.if_stmt(
                stmt.cond,
                [dict_to_node(s) for s in then],
                else_,
                _mk_span(span),
            )
        if kind == "while":
            body = [self._plain(s) for s in _node_body(stmt)]
            if isinstance(stmt, dict):
                return {**stmt, "body": body}
            return _ir.while_stmt(stmt.cond, [dict_to_node(s) for s in body], _mk_span(span))
        if kind == "try" and _contains_kind(stmt, "return"):
            raise CoroError("return inside try or with in a resumable is not lowered yet", span)
        return node_to_dict(stmt) if isinstance(stmt, IrNode) else stmt


def _suspends(stmt: Any, marker: str) -> bool:
    kind = _node_kind(stmt)
    if kind == "expr":
        return (
            _is_marker(stmt, marker)
            or _is_marker(stmt, SLEEP_MARKER)
            or _is_marker(stmt, AWAIT_TASK_MARKER)
            or _is_marker(stmt, WAIT_FOR_MARKER)
            or _is_marker(stmt, GATHER_MARKER)
            or _is_marker(stmt, PRIM_MARKER)
            or _is_marker(stmt, THREAD_MARKER)
            or _is_marker(stmt, PROC_MARKER)
        )
    if kind == "if":
        return any(_suspends(s, marker) for s in _node_then(stmt)) or any(
            _suspends(s, marker) for s in _node_else(stmt)
        )
    if kind == "while":
        return any(_suspends(s, marker) for s in _node_body(stmt))
    if kind == "try":
        blocks = [_node_body(stmt), _node_orelse(stmt), _node_finalbody(stmt)]
        blocks += [_handler_body(handler) for handler in _node_handlers(stmt)]
        return any(_suspends(s, marker) for block in blocks for s in block)
    return False


def _is_marker(stmt: Any, marker: str) -> bool:
    expr = _node_expr(stmt)
    if _node_kind(expr) != "call":
        return False
    callee = _node_callee(expr)
    return _callee_kind(callee) == "builtin" and _callee_name(callee) == marker


def _is_return_marker(value: Any) -> bool:
    if isinstance(value, IrNode):
        if value.kind != "call":
            return False
    elif not isinstance(value, dict) or _maybe_node_kind(value) != "call":
        return False
    callee = _node_callee(value)
    return _callee_kind(callee) == "builtin" and _callee_name(callee) == RETURN_MARKER


def _const_type_kind(expr: Any) -> str | None:
    """The type kind of a marker argument, typed node or whole dict."""
    if isinstance(expr, dict):
        typ = tget(expr, "type")
        if isinstance(typ, dict):
            return tget(typ, "kind")
        return None
    typ = getattr(expr, "type", None)
    kind = getattr(typ, "kind", None)
    return kind if isinstance(kind, str) else None


def _contains_kind(stmt: Any, kind: str) -> bool:
    if _node_kind(stmt) == kind:
        return True
    blocks = _nested_blocks(stmt)
    blocks += [_handler_body(handler) for handler in _opt_node_handlers(stmt)]
    return any(_contains_kind(s, kind) for block in blocks for s in block)


# The private dict-IR builders go through the typed constructors (`_ir`) and
# convert back with `node_to_dict` at this boundary (the R3 pattern): the
# nodes the dicts spell are built as the typed records, so the dict at emit
# is reconstructed key for key. The guard walk reads typed nodes; the
# expansions and the try re-entry still consume dicts at their seams until
# their own slices land.


def _mk_span(span: dict[str, Any]) -> Any:
    """The Span record one dict-IR span spells."""

    return dict_to_span(span)


def _mk_type(typ: dict[str, Any]) -> Any:
    """The T record one type spells: already-typed values pass through."""

    if hasattr(typ, "params") and hasattr(typ, "ret"):
        return typ
    return dict_to_type(typ)


def _name(name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.name_expr(name, _mk_type(typ), _mk_span(span))


def _const(value: Any, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The const node one dict-IR const spells (same payload rules as the
    lowerer's `_const_node`: bool as true/false, none as the empty str,
    int as its decimal str, any under the unresolved slot's str spelling)."""
    kind = tacc(typ, "kind")
    if kind == "bool":
        ptag, svalue = _ir.P_BOOL, "true" if value else "false"
    elif kind == "none":
        ptag, svalue = _ir.P_NONE, ""
    elif kind == "int":
        ptag, svalue = _ir.P_INT, str(value)
    elif kind == "float":
        ptag, svalue = _ir.P_FLOAT, value
    elif kind == "any":
        ptag, svalue = _ir.P_STR, "" if value is None else str(value)
    else:
        ptag, svalue = _ir.P_STR, value
    return _ir.const_node(ptag, svalue, _mk_type(typ), _mk_span(span))


def _const_str(value: str, span: dict[str, Any]) -> dict[str, Any]:
    return _ir.const_node(_ir.P_STR, value, _ir.t_leaf("str"), _mk_span(span))


def _assign(target: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.assign(target, dict_to_node(value), _mk_span(span))


def _compare(op: str, left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.compare(op, dict_to_node(left), dict_to_node(right), _ir.t_leaf("bool"), _mk_span(span))


def _attr_expr(value: dict[str, Any], name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.attr(name, _mk_type(typ), dict_to_node(value), _mk_span(span))


def _attr_set(target: dict[str, Any], name: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.setattr_stmt(dict_to_node(target), name, dict_to_node(value), _mk_span(span))


def _await_result_name(slot: str) -> str:
    """The local that carries the awaited value out of the await.

    The lowerer binds the child frame in `slot` (`.ps_aw_N`) and the awaited
    value in the sibling name the IR pass derives from it, so the IR needs
    no extra key on the marker.
    """
    return AWAIT_RESULT_PREFIX + slot.split("_")[-1]


def _if(
    cond: dict[str, Any], then: list[dict[str, Any]], other: list[dict[str, Any]], span: dict[str, Any]
) -> dict[str, Any]:
    out = _ir.if_stmt(
        dict_to_node(cond),
        [dict_to_node(item) for item in then],
        [dict_to_node(item) for item in other],
        _mk_span(span),
    )
    _restamp(tget(out, "then") or [], then)
    _restamp(tget(out, "else") or [], other)
    return out


def _restamp(out: Any, orig: Any) -> None:
    """Put the dict-only marker keys the typed schema omits back.

    The suspend `return` (the suspension flag the emitter reads) and the
    yield marker's `recv`/`recvType` ride outside the typed node: the
    conversion drops them, and this walk spells them back by position, so
    the dict at emit keeps the exact keys the pass wrote. The owner decision
    (2026-11-07) is to omit the extra keys from the typed nodes: no schema
    change, no new key on `_irnode` or `tirserde`.
    """
    out_is_node = isinstance(out, dict) or hasattr(out, "__dataclass_fields__")
    orig_is_node = isinstance(orig, dict) or hasattr(orig, "__dataclass_fields__")
    if isinstance(out, list) and isinstance(orig, list):
        for item, orig_item in zip(out, orig, strict=True):
            _restamp(item, orig_item)
    elif out_is_node and orig_is_node:
        for key in ("suspend", "recv", "recvType", "codeExpr", "sleep_slot", "sleep_result"):
            if thas(orig, key) and not thas(out, key):
                tset(out, key, tacc(orig, key))
        for key, value in titems(out):
            if thas(orig, key):
                _restamp(value, tacc(orig, key))


# The statement-level builders the mixin markers, the manager class and the
# kind methods share. Each builds the typed node and converts at the
# boundary, so the dict the record carries is the same one the literal
# spelled. Dict-only marker keys (`recv`/`recvType`, `suspend`) are stamped
# on the dict afterwards, per the owner decision `_restamp` documents.


def _call_node(
    callee: dict[str, Any],
    args: list[dict[str, Any]],
    typ: dict[str, Any],
    span: dict[str, Any],
    symbol: str = "",
) -> dict[str, Any]:
    """A `call` node built typed; `symbol` spells the runtime-symbol key."""
    return _ir.call(
        dict_to_node(callee),
        [dict_to_node(arg) for arg in args],
        _mk_type(typ),
        _mk_span(span),
        symbol,
        "",
        -1,
    )


def _expr_node(expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """An `expr` statement wrapping one expression node."""
    return _ir.expr_stmt(dict_to_node(expr), _mk_span(span))


def _return_node(value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """A `return` statement carrying one expression node."""
    return _ir.return_stmt(dict_to_node(value), _mk_span(span))


def _raise_node(exc: str, span: dict[str, Any], message: dict[str, Any] | None = None) -> dict[str, Any]:
    """A `raise` statement; `message` None spells the explicit null key."""
    return _ir.raise_stmt(exc, _mk_span(span), -1, dict_to_node(message))


def _raise_code_node(code: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """A `raise` whose class code is a runtime value (G2b, issue #438).

    The `throw`/`close` caller resolves the exception class to its code at
    the call site, so the frame's `throw` method raises whatever the
    caller stored. The dict-only `codeExpr` key rides outside the typed
    node (the `code` slot holds an int literal), the way the `suspend` and
    `recv` marker keys do; `_restamp` re-spells it and the emitter's
    `emit_raise` reads it.
    """
    out = _raise_node("Exception", span)
    tset(out, "codeExpr", code)
    return out


def _try_node(
    body: list[dict[str, Any]],
    handlers: list[dict[str, Any]],
    span: dict[str, Any],
    orelse: list[dict[str, Any]] | None = None,
    finalbody: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A `try` statement; handler records stay the dict `{"exc", "body"}` shape."""
    return _ir.try_stmt(
        [dict_to_node(item) for item in body],
        [dict_to_node(item) for item in handlers],
        _mk_span(span),
        None if orelse is None else [dict_to_node(item) for item in orelse],
        None if finalbody is None else [dict_to_node(item) for item in finalbody],
    )
