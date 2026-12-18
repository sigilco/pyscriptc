"""Checker preflight.

The checker is a subprocess. Its AST is not an input to lowering. A bad
annotation fails the build before LLVM emission.

The default checker is `pyrefly` (resolved by `_resolve_pyrefly_binary`: the
running interpreter's install, then `PYREFLY_BIN`, then PATH): a 34 MB
MIT-licensed binary, fast enough to run per compile. It
runs against a copy of the vendored `_typeshed/` stdlib stubs patched the same
way the mypy plugin realigns signatures (`range(...) -> list[int]`,
`frozenset[T]` subclasses `set[T]`), plus the vendored `_pyright_stubs/`
on `search-path` so `struct.unpack` and `functools.partial` keep
yielding `Any`. Four check kinds are silenced in the generated
`pyrefly.toml`; nothing else is suppressed. Two reject idioms the subset
defines: `unbound-name` (bare `x: int` declarations are zero-initialized)
and `bad-context-manager` (`__exit__` keeps the lowered signature). Two
are resolution diagnostics the lowerer owns: `missing-import` and
`unknown-name` defer to the closed import table and the scope rules,
which report the same lines as `PS2002` fences that name the contract
instead of the raw checker text (issue #505).

Deprecated: `--checker mypy` and `--checker pyright` still work but emit
DeprecationWarning. The mypy plugin below realigns a few typeshed
signatures with the lowered contract: `struct.unpack` yields a
homogeneous `list`, not `tuple[Any, ...]`; `frozenset(...)` is the set
list, so `set[T]` annotation sites accept it. The pyright lane reuses
`_pyright_stubs/` through a generated `pyrightconfig.json` `stubPath`.
Keep them for sanity-diffing against pyrefly (`benchmarks/factsdiff.py`)
and as the escape hatch for the two builtins divergences.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import threading
import warnings
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from pyscriptc.errors import CheckFailed
from pyscriptc.tacc import tacc, tget, thas
from pyscriptc.target import TARGET_VERSION_INFO


def plugin(version: str) -> type:
    """mypy plugin entry point (deprecated mypy lane only).

    mypy is imported here, not at module import, so `pyscriptc.check` works
    with mypy absent (install the `oracle-mypy` extra for the mypy lane).
    """
    return _subset_plugin_class()


def _subset_plugin_class() -> type:
    try:
        from mypy.plugin import FunctionContext, Plugin
        from mypy.types import AnyType, Instance, TupleType, Type, TypeOfAny
    except ImportError as exc:
        raise CheckFailed("mypy is not installed; install the extra: pip install 'pyscriptc[oracle-mypy]'") from exc

    def unpack_type(ctx: FunctionContext) -> Type:
        # struct.unpack lowers to a homogeneous list; `Any` keeps both
        # `list[int]` and the historical `tuple[int, ...]` annotations clean.
        return AnyType(TypeOfAny.explicit)

    def frozenset_type(ctx: FunctionContext) -> Type:
        ret = ctx.default_return_type
        args = ret.args if isinstance(ret, Instance) and ret.args else [AnyType(TypeOfAny.explicit)]
        return ctx.api.named_generic_type("builtins.set", list(args))

    def range_type(ctx: FunctionContext) -> Type:
        # R24: range(...) materializes as list[int]; sizing and indexing line
        # up with CPython's range under the eager model.
        return ctx.api.named_generic_type("builtins.list", [ctx.api.named_type("builtins.int")])

    def partial_type(ctx: FunctionContext) -> Type:
        # functools.partial returns a Callable whose exact parameter shift the
        # subset does not model; Any keeps the value assignable to Callable.
        return AnyType(TypeOfAny.explicit)

    def gather_type(ctx: FunctionContext) -> Type:
        # asyncio.gather answers a list of the results (issue #1278), not the
        # tuple typeshed spells on the fixed-arity overloads (typing has no
        # variadic type variable). The lowerer collects into a list literal,
        # so `await gather(...)` is a list on both lanes. A heterogeneous
        # tuple falls back to `list[Any]`: the lowerer fences it anyway
        # (gather takes coroutines of one result type).
        ret = ctx.default_return_type
        if not (isinstance(ret, Instance) and ret.args):
            return ret
        if ret.type.fullname not in ("_asyncio.Future", "asyncio.Future"):
            return ret
        arg = ret.args[0]
        if isinstance(arg, TupleType) and arg.items:
            head = arg.items[0]
            elem: Type = head if all(a == head for a in arg.items) else AnyType(TypeOfAny.explicit)
            return ctx.api.named_generic_type(ret.type.fullname, [ctx.api.named_generic_type("builtins.list", [elem])])
        return ret

    hooks: dict[str, Callable[[FunctionContext], Type]] = {
        "struct.unpack": unpack_type,
        "_struct.unpack": unpack_type,
        "functools.partial": partial_type,
        "frozenset": frozenset_type,
        "builtins.frozenset": frozenset_type,
        "range": range_type,
        "builtins.range": range_type,
        "asyncio.gather": gather_type,
        "asyncio.tasks.gather": gather_type,
    }

    class _SubsetPlugin(Plugin):
        def get_function_hook(self, fullname: str) -> Callable[[FunctionContext], Type] | None:
            return hooks.get(fullname)

    return _SubsetPlugin


_DEPRECATED_CHECKERS = {
    "mypy": "--checker mypy is deprecated; pyrefly is the default preflight. "
    "mypy remains as the coverage escape hatch (range/frozenset builtins realignments).",
    "pyright": "--checker pyright is deprecated; pyrefly is the default preflight.",
}


def run_checker(
    path: Path,
    checker: str = "pyrefly",
    extra_paths: Sequence[Path] | None = None,
    # boxed:begin
    plane_map: dict[str, Any] | None = None,
    fallback: bool = False,
    program_dir: Path | None = None,
    # boxed:end
) -> None:
    """Run the checker over `path`.

    `extra_paths` are roots the checker searches besides the source's own
    directory: the `--ffi` manifest's directory, where the adapter's `.pyi`
    lives. A manifest module the checker cannot import is a false
    `missing-import` error, so the manifest directory rides the same search
    path the stub roots use (issue #66).

    The default is `None`, not `()`: an empty-tuple default is not a
    lowered constant, so the lowerer abandons the whole function body and
    the fences inside it never reach the census (issue #66).
    """
    paths: list[Path] = [Path(p) for p in _active_site_packages()]
    if extra_paths is not None:
        paths = list(extra_paths) + paths
    if checker in _DEPRECATED_CHECKERS:
        warnings.warn(_DEPRECATED_CHECKERS[checker], DeprecationWarning, 2)
    if checker == "pyright":
        # boxed:begin
        _run_pyright(path, paths, plane_map=plane_map, fallback=fallback, program_dir=program_dir)
        # boxed:end
        return
    if checker == "pyrefly":
        # boxed:begin
        _run_pyrefly(path, paths, plane_map=plane_map, fallback=fallback, program_dir=program_dir)
        # boxed:end
        return
    if checker != "mypy":
        raise CheckFailed(f"checker {checker!r} is not wired; the preflight uses pyrefly")
    cache = tempfile.mkdtemp()
    try:
        config = Path(cache) / "mypy.ini"
        # The manifest's directory carries the adapter's `.pyi`, so mypy
        # finds the module the same way pyrefly and pyright do (issue #66).
        mypy_path = ", ".join([str(paths[i]) for i in range(len(paths))])
        config.write_text(
            f"[mypy]\nplugins = pyscriptc.check\nmypy_path = {mypy_path}\n",
            "utf-8",
        )
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "mypy",
                "--show-error-codes",
                "--hide-error-context",
                "--no-error-summary",
                "--follow-imports=silent",
                "--config-file",
                str(config),
                "--cache-dir",
                cache,
                "--no-incremental",
                str(path),
            ],
            capture_output=True,
            text=True,
        )
    finally:
        shutil.rmtree(cache)
    if proc.returncode == 0:
        return
    output: str = (proc.stdout or proc.stderr).strip()
    if not output:
        output = proc.stderr.strip() or f"mypy exited {proc.returncode}"
    if thas(output, "No module named mypy"):
        output = "mypy is not installed; install the extra: pip install 'pyscriptc[oracle-mypy]'"
    raise CheckFailed(output)


def start_pyrefly(path: Path, extra_paths: Sequence[Path] | None = None) -> Callable[[], None]:
    """Launch the pyrefly preflight on a daemon thread; return a join callable.

    pyrefly reads only the source and the search roots, never the lowered
    module, so `compile --emit bin` overlaps it with emit/link and joins before
    the first diagnostic that follows the serial check site. The join is
    idempotent and re-raises the checker's failure. Only the plain pyrefly lane
    is deferred: the boxed island lane filters diagnostics through `plane_map`
    and keeps the serial call, and `PYSC_NO_CHECK_OVERLAP=1` opts the CLI out
    before this is called.
    """
    roots: list[Path] = [Path(p) for p in _active_site_packages()]
    if extra_paths is not None:
        roots = list(extra_paths) + roots
    outcome: list[BaseException] = []
    done = threading.Event()

    def work() -> None:
        try:
            _run_pyrefly(path, roots)
        except BaseException as exc:  # noqa: BLE001 - carried to the join
            outcome.append(exc)
        finally:
            done.set()

    threading.Thread(target=work, daemon=True).start()

    def join() -> None:
        done.wait()
        if outcome:
            raise outcome[0]

    return join


_PYRIGHT_STUBS = Path(__file__).with_name("_pyright_stubs")


_VENDORED_TYPESHED = Path(__file__).with_name("_typeshed")

_BUILTINS_FROZENSET = "class frozenset(AbstractSet[_T_co]):"

# `asyncio.gather` returns a list (issue #1278). Typeshed types the
# fixed-arity overloads as `Future[tuple[_T1, _T2, ...]]` because typing
# has no variadic type variables, and the tuple annotation is what the
# stub comment above it says too. The lowered `gather` collects the
# results into a list literal (`restlower/_asyncio.py`), and CPython
# answers a list, so the checker has to read the list: the stub rows
# that answer `Future[tuple[...]]` are the ones to realign.
_GATHER_TUPLE_RETURN = "-> Future[tuple["
_GATHER_LIST_RETURN = "-> Future[list["

# The http.server subset (issue #1270). `BaseHTTPRequestHandler.headers.get`
# answers a plain `str`: the closed subset answers the empty string for an
# absent header (divergence 80), so the read has one type and no `None`
# arm. The vendored `http/server.pyi` carries the row; a refresh that drops
# the anchor is a hard error.
_HTTPSERVER_HEADERS_ANCHOR = "    headers: email.message.Message\n"
_HTTPSERVER_HEADERS_ROW = "    headers: _HttpHeaders\n"

# The subprocess.Popen subset (issue #1345). The lowered handle answers a
# pipe handle for every stream (never None), reads -1 where CPython's
# `poll()` answers None while the child runs, and takes no `timeout`
# other than the literal number the runtime helper takes. The vendored
# `subprocess.pyi` carries the rows; a refresh that drops an anchor is a
# hard error.
_SUBPROCESS_STDIN_ROW = "    stdin: IO[AnyStr] | None\n"
_SUBPROCESS_STDOUT_ROW = "    stdout: IO[AnyStr] | None\n"
_SUBPROCESS_STDERR_ROW = "    stderr: IO[AnyStr] | None\n"
_SUBPROCESS_PIPE_ROW = "    {name}: IO[AnyStr]\n"
_SUBPROCESS_RETURNCODE_ROW = "    returncode: int | MaybeNone\n"
_SUBPROCESS_RETURNCODE_PATCHED = "    returncode: int | None\n"


def _patched_typeshed(dest: Path) -> Path:
    """Copy the vendored typeshed stdlib and realign it with the lowered contract.

    `frozenset(...)` is the set list (`frozenset[T]` subclasses `set[T]`),
    `range(...)` materializes `list[int]` (`range.__new__` yields a
    list), and `asyncio.gather(...)` answers the list of results
    (`Future[list[...]]`, issue #1278). Everything else stays stock
    typeshed. The snapshot in `_typeshed/` is a pristine copy of mypy
    2.4's bundled stdlib stubs: it types `str.split*` as `list[str]`
    where pyrefly's own bundled snapshot says `list[LiteralString]`, and
    it removes the dependency on mypy being installed. A `search-path`
    `builtins.pyi` override does not work: pyrefly then loads two
    `builtins` modules and `list[int]` stops matching `list[int]`, so the
    whole tree is handed over via `typeshed-path`.
    """
    shutil.copytree(_VENDORED_TYPESHED, dest)
    builtins = dest / "stdlib" / "builtins.pyi"
    text = builtins.read_text(encoding="utf-8")
    if _BUILTINS_FROZENSET not in text or not thas(text, "class range("):
        raise CheckFailed("vendored typeshed builtins.pyi no longer matches the subset patch anchors")
    i: int = text.index(_BUILTINS_FROZENSET)
    text = text[:i] + "class frozenset(set[_T_co]):" + text[i + len(_BUILTINS_FROZENSET) :]
    start: int = text.index("class range(")
    tail: str = text[start:]
    rel: int = tail.index("\nclass ")
    block: str = tail[:rel].replace("-> Self:", "-> list[int]:")
    builtins.write_text(text[:start] + block + tail[rel:])
    _patch_gather(dest / "stdlib" / "asyncio" / "tasks.pyi")
    _patch_httpserver(dest / "stdlib" / "http" / "server.pyi")
    _patch_subprocess(dest / "stdlib" / "subprocess.pyi")
    _patch_textio(dest / "stdlib" / "typing.pyi")
    return dest


def _patch_textio(typing_stub: Path) -> None:
    """Expose the stdio `reconfigure(errors=...)` row the subset accepts."""
    text = typing_stub.read_text(encoding="utf-8")
    anchor = "    def newlines(self) -> Any: ...  # None, str or tuple\n"
    row = anchor + "    def reconfigure(self, *, errors: str | None = None) -> None: ...\n"
    if anchor not in text:
        raise CheckFailed("vendored typeshed typing.pyi no longer matches the subset patch anchors")
    typing_stub.write_text(text.replace(anchor, row, 1), encoding="utf-8")


def _patch_httpserver(server: Path) -> None:
    """Realign the `http.server` stub rows with the closed subset.

    The handler's `headers` is the closed header block whose `get` answers
    a plain `str`: the subset reads an absent header as the empty string,
    so the read has one type and no `None` arm (divergence 80). The
    `_HttpHeaders` protocol rides at the top of the patched file.
    """
    text = server.read_text(encoding="utf-8")
    if _HTTPSERVER_HEADERS_ANCHOR not in text:
        raise CheckFailed("vendored typeshed http/server.pyi no longer matches the subset patch anchors")
    text = text.replace(_HTTPSERVER_HEADERS_ANCHOR, _HTTPSERVER_HEADERS_ROW, 1)
    protocol = "@type_check_only\nclass _HttpHeaders(Protocol):\n    def get(self, keyword: str) -> str: ...\n\n\n"
    anchor = "class HTTPServer(socketserver.TCPServer):"
    text = text.replace(anchor, protocol + anchor, 1)
    server.write_text(text, encoding="utf-8")


def _patch_subprocess(subprocess_stub: Path) -> None:
    """Realign the `subprocess.Popen` rows with the lowered handle.

    The lowered handle always answers a pipe handle for the three
    streams (CPython answers None for a stream that was not piped, and
    the subset reads the unpiped stream as a ValueError at run time), and
    `poll()` answers -1 while the child runs (CPython answers None, the
    closed-subset spelling the async process's `returncode` already
    uses). The rows live in the vendored `subprocess.pyi`; a refresh
    that drops an anchor is a hard error.
    """
    text = subprocess_stub.read_text(encoding="utf-8")
    for anchor in (
        _SUBPROCESS_STDIN_ROW,
        _SUBPROCESS_STDOUT_ROW,
        _SUBPROCESS_STDERR_ROW,
        _SUBPROCESS_RETURNCODE_ROW,
    ):
        if anchor not in text:
            raise CheckFailed("vendored typeshed subprocess.pyi no longer matches the subset patch anchors")
    for name in ("stdin", "stdout", "stderr"):
        text = text.replace(
            _SUBPROCESS_STDIN_ROW
            if name == "stdin"
            else _SUBPROCESS_STDOUT_ROW
            if name == "stdout"
            else _SUBPROCESS_STDERR_ROW,
            _SUBPROCESS_PIPE_ROW.format(name=name),
            1,
        )
    text = text.replace(_SUBPROCESS_RETURNCODE_ROW, _SUBPROCESS_RETURNCODE_PATCHED, 1)
    subprocess_stub.write_text(text, encoding="utf-8")


def _patch_gather(tasks: Path) -> None:
    """Realign the `asyncio.gather` rows to the list the lowered call answers.

    Only the `gather` overloads move: every `Future[tuple[...]]` row in
    the file belongs to `gather`, and the variadic rows already answer
    `Future[list[...]]`. The anchor is the tuple return itself, so a
    typeshed refresh that renames the rows keeps the patch working, and
    a file without the anchor is a hard error rather than a silent
    mismatch.
    """
    text = tasks.read_text(encoding="utf-8")
    if _GATHER_TUPLE_RETURN not in text:
        raise CheckFailed("vendored typeshed asyncio/tasks.pyi no longer matches the subset patch anchors")
    tasks.write_text(text.replace(_GATHER_TUPLE_RETURN, _GATHER_LIST_RETURN), encoding="utf-8")


# The patched tree is identical for every compile, so it is built once per
# content digest under the user cache dir instead of being copied into a
# fresh tempdir each time (about 160 ms per compile). The staging dir is
# renamed into place, so concurrent compiles never see a partial tree.
# `PYSC_NO_TYPESHED_CACHE=1` bypasses the cache (the patched copy then
# lives next to the checker config, as before).
_TYPESHED_COMPLETE = ".pysc-complete"

_TYPESHED_PATCH_KEY_PARTS = (
    "v5",
    _BUILTINS_FROZENSET,
    "class frozenset(set[_T_co]):",
    "-> list[int]:",
    _GATHER_LIST_RETURN,
    _HTTPSERVER_HEADERS_ROW.strip(),
    _SUBPROCESS_PIPE_ROW.strip(),
    _SUBPROCESS_RETURNCODE_PATCHED.strip(),
    "def reconfigure(self, *, errors: str | None = None) -> None: ...",
)


def _typeshed_cache_enabled() -> bool:
    return tget(os.environ, "PYSC_NO_TYPESHED_CACHE", "") not in ("1", "true", "yes")


def _typeshed_cache_root() -> Path:
    override = tget(os.environ, "PYSC_TYPESHED_CACHE_DIR")
    if override:
        return Path(override)
    return Path.home() / ".cache" / "pyscriptc" / "typeshed"


def _typeshed_digest() -> str:
    """Content hash of the vendored tree plus the builtins patch literals."""
    digest = hashlib.sha256(b"")
    for part in _TYPESHED_PATCH_KEY_PARTS:
        digest.update(part.encode())
        digest.update(b"\0")
    for path in sorted(_VENDORED_TYPESHED.rglob("*")):
        if not path.is_file():
            continue
        digest.update(str(path.relative_to(_VENDORED_TYPESHED)).encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:32]


def _typeshed_entry_valid(root: Path) -> bool:
    """True for a complete, still-patched cache entry."""
    builtins = root / "stdlib" / "builtins.pyi"
    if not (root / _TYPESHED_COMPLETE).is_file() or not builtins.is_file():
        return False
    try:
        text = builtins.read_text(encoding="utf-8")
    except OSError:
        return False
    if not thas(text, "class frozenset(set[_T_co]):") or not thas(text, "-> list[int]:"):
        return False
    tasks = root / "stdlib" / "asyncio" / "tasks.pyi"
    if not tasks.is_file():
        return False
    try:
        if not thas(tasks.read_text(encoding="utf-8"), _GATHER_LIST_RETURN):
            return False
    except OSError:
        return False
    server = root / "stdlib" / "http" / "server.pyi"
    if not server.is_file():
        return False
    try:
        text = server.read_text(encoding="utf-8")
    except OSError:
        return False
    return thas(text, "headers: _HttpHeaders")


def _patched_typeshed_cached(fallback: Path) -> Path:
    """The patched typeshed, content-addressed under the user cache dir.

    On a hit the entry path is handed to pyrefly directly; nothing is
    copied. On a miss the tree is built in a staging dir and renamed into
    place. An entry without its completion marker, or one whose
    `builtins.pyi` lost the patch, is treated as corrupt and rebuilt.
    Anything unusable (cache off, read-only home, a lost rename race)
    falls back to a private copy at `fallback`.
    """
    if not _typeshed_cache_enabled():
        return _patched_typeshed(fallback)
    try:
        digest = _typeshed_digest()
        root = _typeshed_cache_root()
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        return _patched_typeshed(fallback)
    cached = root / f"typeshed-{digest}"
    if _typeshed_entry_valid(cached):
        return cached
    stage: Path | None = None
    try:
        stage = Path(tempfile.mkdtemp(prefix=".typeshed-", dir=root))
        build: Path = stage / "tree"
        _patched_typeshed(build)
        (build / _TYPESHED_COMPLETE).write_text(digest + "\n", "utf-8")
        if cached.exists() and not _typeshed_entry_valid(cached):
            shutil.rmtree(cached, ignore_errors=True)
        os.replace(build, cached)
        return cached
    except OSError:
        # A parallel compile won the rename race: its entry is valid.
        if _typeshed_entry_valid(cached):
            return cached
        return _patched_typeshed(fallback)
    finally:
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)


def _split_tool_override(override: str) -> list[str]:
    """Split a tool-path override into argv.

    POSIX `shlex.split` treats the backslash as an escape, so on Windows it eats
    every separator out of a plain `C:\\path\\tool.exe` value. There the value
    is lexed by hand, keeping backslashes and stripping quotes.
    """
    if os.name != "nt":
        return shlex.split(override)
    # POSIX shlex treats the backslash as an escape and the non-POSIX keyword
    # spelling is outside the compiled subset, so on Windows the override is
    # lexed by hand: whitespace splits, single and double quotes group and are
    # stripped, and the backslash is an ordinary character.
    tokens: list[str] = []
    current = ""
    quote = ""
    for ch in override:
        if quote:
            if ch == quote:
                quote = ""
            else:
                current += ch
        elif ch == '"' or ch == "'":
            quote = ch
        elif ch == " " or ch == "\t":
            if current:
                tokens.append(current)
                current = ""
        else:
            current += ch
    if current:
        tokens.append(current)
    return tokens


def _resolve_tool_argv(name: str, env_var: str, fallback: list[str]) -> list[str]:
    """argv that launches a checker binary, preferring the running interpreter's install.

    Order: `env_var` (shlex-split, an explicit override), then the scripts dir of
    the running interpreter, then the user scheme's scripts dir, then `name` on
    PATH, then `fallback`. The result is an argv list, so `fallback` may be multi-token
    (`[sys.executable, "-m", "pyrefly"]`).
    """
    return _resolve_tool(name, env_var, fallback)[0]


def _resolve_tool(name: str, env_var: str, fallback: list[str]) -> tuple[list[str], str]:
    """Like `_resolve_tool_argv` but also names the winning source.

    Source is one of `env`, `interpreter`, `user-scheme`, `path`, `-m-fallback`.
    """
    override = os.environ.get(env_var)
    if override:
        return _split_tool_override(override), "env"
    exe: str = sysconfig.get_config_var("EXE") or ""
    scripts_dirs: list[tuple[str, str]] = [("interpreter", sysconfig.get_path("scripts"))]
    try:
        scripts_dirs.append(("user-scheme", sysconfig.get_path("scripts", sysconfig.get_preferred_scheme("user"))))
    except KeyError:
        pass
    for source, scripts in scripts_dirs:
        candidate = Path(scripts) / f"{name}{exe}"
        if candidate.is_file() and os.access(str(candidate), os.X_OK):
            return [str(candidate)], source
    found = shutil.which(name)
    if found:
        return [found], "path"
    return list(fallback), "-m-fallback"


def _resolve_pyrefly_binary() -> list[str]:
    return _resolve_pyrefly()[0]


def _resolve_pyrefly() -> tuple[list[str], str]:
    return _resolve_tool("pyrefly", "PYREFLY_BIN", [sys.executable, "-m", "pyrefly"])


# PEP 765 makes a `return`, `break` or `continue` in a `finally` block an
# error in Python 3.15. The subset targets the 3.12 window
# (`.agents/docs/release/python-version-window.md`), where the same code is legal and the
# compiler reproduces CPython's "the finally block replaces the in-flight
# outcome" behavior, so pyrefly's diagnostics for it do not apply.
_PEP765_MARKERS: set[str] = {"in a `finally` block will silence exceptions"}


def _is_pep765(error: dict[str, Any]) -> bool:
    """True for the PEP 765 `finally`-block diagnostics, false otherwise."""
    name: str = ""
    if thas(error, "name"):
        name = tacc(error, "name")
    if name != "invalid-syntax":
        return False
    description: str = ""
    if thas(error, "description"):
        description = tacc(error, "description")
    for marker in _PEP765_MARKERS:
        if marker in description:
            return True
    return False


def _pyrefly_errors(stdout: str) -> list[dict[str, Any]] | None:
    """The parsed pyrefly diagnostics, or None when the output is not JSON."""
    text = stdout.strip()
    if not text.startswith("{"):
        return None
    try:
        data: dict[str, Any] = json.loads(text)
    except ValueError:
        return None
    errors: list[dict[str, Any]] = tget(data, "errors")
    if not isinstance(errors, list):
        return None
    return [err for err in errors if isinstance(err, dict)]


def _format_pyrefly_error(error: dict[str, Any]) -> str:
    """One diagnostic in the shape the CLI prints."""
    path: str = ""
    if thas(error, "path"):
        path = tacc(error, "path")
    line: int = 0
    if thas(error, "line"):
        line = tacc(error, "line")
    rule: str = ""
    if thas(error, "name"):
        rule = tacc(error, "name")
    description: str = ""
    if thas(error, "description"):
        description = tacc(error, "description")
    if rule:
        return f"{path}:{line}: error: {description} [{rule}]"
    return f"{path}:{line}: error: {description}"


# Diagnostics that complain about a `T | None` value flowing onward get
# the remedy the subset accepts, printed once under the error lines
# (issue #505). `os.getenv`, `dict.get` and `re.search` keep their
# optional results in the lowered contract, so the fix is narrowing, not
# a different call.
_OPTIONAL_CHECKER_RULES: set[str] = {
    "bad-argument-type",
    "bad-assignment",
    "bad-return",
    "missing-attribute",
    "no-matching-overload",
    "unsupported-operation",
}

_OPTIONAL_NOTE = (
    "note: `T | None` values (os.getenv, dict.get, re.search) stay optional "
    "in the subset; narrow with `is not None` or annotate `T | None`"
)

_PREFLIGHT_NOTE = "note: this is the checker preflight; `compile --skip-check` bypasses it"


def _subset_notes(errors: list[dict[str, Any]]) -> list[str]:
    """Subset-facing notes that ride under the checker diagnostics.

    Each formatted line already names the rule in brackets; the notes add
    what the subset would accept instead of leaving the raw checker
    wording alone.
    """
    notes: list[str] = []
    for error in errors:
        rule: str = ""
        if thas(error, "name"):
            rule = tacc(error, "name")
        description: str = ""
        if thas(error, "description"):
            description = tacc(error, "description")
        if rule in _OPTIONAL_CHECKER_RULES and thas(description, "None"):
            notes.append(_OPTIONAL_NOTE)
            break
    notes.append(_PREFLIGHT_NOTE)
    return notes


def _active_interpreter() -> str:
    venv = tget(os.environ, "VIRTUAL_ENV")
    if venv:
        for candidate in (
            str(Path(venv) / "bin" / "python"),
            str(Path(venv) / "bin" / "python3"),
            str(Path(venv) / "Scripts" / "python.exe"),
            str(Path(venv) / "python.exe"),
        ):
            if Path(candidate).is_file() and os.access(candidate, os.X_OK):
                return candidate
    return sys.executable


def _active_site_packages() -> list[str]:
    roots: list[str] = []
    pythonpath = tget(os.environ, "PYTHONPATH")
    if pythonpath:
        for p in pythonpath.split(os.pathsep):
            if p and Path(p).is_dir() and p not in roots:
                roots.append(p)
    venv = tget(os.environ, "VIRTUAL_ENV")
    if not venv:
        return roots
    for sp_candidate in (
        str(Path(venv) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"),
        str(Path(venv) / "Lib" / "site-packages"),
    ):
        if Path(sp_candidate).is_dir() and sp_candidate not in roots:
            roots.append(sp_candidate)
    return roots


def _run_pyrefly(
    path: Path,
    extra_paths: Sequence[Path] | None = None,
    # boxed:begin
    plane_map: dict[str, Any] | None = None,
    fallback: bool = False,
    program_dir: Path | None = None,
    # boxed:end
) -> None:
    argv = _resolve_pyrefly_binary()
    source = path.resolve()
    roots: list[Path] = [Path(p) for p in _active_site_packages()]
    if extra_paths is not None:
        roots = list(extra_paths) + roots
    with tempfile.TemporaryDirectory(None, "pyscriptc-pyrefly-") as tmp:
        typeshed = _patched_typeshed_cached(Path(tmp) / "typeshed")
        search = [str(_PYRIGHT_STUBS)]
        if source.is_dir():
            # A package's own dir resolves `from .x import ...`-adjacent
            # names; its parent resolves `import pkg.x`.
            search += [str(source), str(source.parent)]
        else:
            search.append(str(source.parent))
        # boxed:begin
        if fallback:
            if program_dir is None:
                p_env = tget(os.environ, "PYSC_PROGRAM_DIR")
                prog_path = Path(p_env).resolve() if p_env else (source if source.is_dir() else source.parent)
            else:
                prog_path = Path(program_dir).resolve()
            if str(prog_path) not in search:
                search.append(str(prog_path))
            pythonpath = tget(os.environ, "PYTHONPATH")
            if pythonpath:
                for p in pythonpath.split(os.pathsep):
                    if p:
                        resolved_p = str(Path(p).resolve())
                        if Path(resolved_p).is_dir() and resolved_p not in search:
                            search.append(resolved_p)
        # boxed:end
        search += [str(root) for root in roots if str(root) not in search]
        config = Path(tmp) / "pyrefly.toml"
        config.write_text(
            f"typeshed-path = {json.dumps(str(typeshed))}\n"
            f"search-path = [{', '.join(json.dumps(s) for s in search)}]\n\n"
            "[errors]\n"
            "# The subset deliberately diverges from typeshed here: bare\n"
            "# `x: int` declarations are zero-initialized (unbound-name),\n"
            "# and __exit__ signatures keep the lowered shape\n"
            "# (bad-context-manager). Resolution diagnostics defer to the\n"
            "# lowerer: the closed import table and the scope rules report\n"
            "# them as PS2002 fences that name the contract\n"
            "# (missing-import, unknown-name).\n"
            'unbound-name = "ignore"\n'
            'bad-context-manager = "ignore"\n'
            'missing-import = "ignore"\n'
            'unknown-name = "ignore"\n',
            "utf-8",
        )
        try:
            proc = subprocess.run(
                [
                    *argv,
                    "check",
                    "-c",
                    str(config),
                    "--python-version",
                    f"{TARGET_VERSION_INFO[0]}.{TARGET_VERSION_INFO[1]}",
                    "--python-interpreter-path",
                    _active_interpreter(),
                    "--output-format",
                    "json",
                    str(source),
                ],
                capture_output=True,
                text=True,
            )
        except FileNotFoundError as exc:
            raise CheckFailed(
                f"pyrefly is not installed (command {argv[0]!r}); set PYREFLY_BIN or put pyrefly on PATH"
            ) from exc
    if proc.returncode == 0:
        return
    errors: list[dict[str, Any]] | None = _pyrefly_errors(proc.stdout)
    if errors is not None:
        kept: list[dict[str, Any]] = []
        for err in errors:
            if not _is_pep765(err):
                kept.append(err)
        if not kept:
            return
        # boxed:begin
        if fallback and plane_map is not None:
            from pyscriptc import boxed as _boxed

            suppressed: list[dict[str, Any]] = []
            remaining: list[dict[str, Any]] = []
            for err in kept:
                if _boxed.is_island_diagnostic(err, source, plane_map, Path(tmp)):
                    suppressed.append(err)
                else:
                    remaining.append(err)
            if suppressed:
                count: int = len(suppressed)
                s: str = "s" if count != 1 else ""
                print(f"note: suppressed {count} checker diagnostic{s} routed to the island", file=sys.stderr)
                for err in suppressed[:3]:
                    print(f"note: {_format_pyrefly_error(err)}", file=sys.stderr)
            if not remaining:
                return
            kept = remaining
        # boxed:end
        raise CheckFailed("\n".join([_format_pyrefly_error(err) for err in kept] + _subset_notes(kept)))
    # Diagnostics go to stdout; stderr carries WARN/INFO progress lines.
    output: str = proc.stdout.strip() or proc.stderr.strip() or f"pyrefly exited {proc.returncode}"
    if thas(output, "usage: pyscriptc"):
        # A self-compiled pyscriptc has no Python interpreter to run
        # `python -m pyrefly`: the fallback launched the compiler itself, and
        # the compiler printed its own usage. Name the remedy instead.
        raise CheckFailed(
            "pyrefly is not installed for this compiler; the checker is an external tool. "
            "Install it (pip install pyrefly) or point PYREFLY_BIN at a pyrefly binary, "
            "or compile with --skip-check"
        )
    raise CheckFailed(output)


def _run_pyright(
    path: Path,
    extra_paths: Sequence[Path] | None = None,
    # boxed:begin
    plane_map: dict[str, Any] | None = None,
    fallback: bool = False,
    program_dir: Path | None = None,
    # boxed:end
) -> None:
    argv = _resolve_tool_argv("pyright", "PYRIGHT_BIN", ["pyright"])
    source = path.resolve()
    roots: list[str] = _active_site_packages()
    if extra_paths is not None:
        extra_strs: list[str] = []
        for i in range(len(extra_paths)):
            extra_strs.append(str(extra_paths[i]))
        roots = extra_strs + roots
    # boxed:begin
    if fallback:
        prog_path: Path = source
        if program_dir is not None:
            prog_path = program_dir.resolve()
        else:
            p_env: str = tget(os.environ, "PYSC_PROGRAM_DIR") or ""
            if p_env:
                prog_path = Path(p_env).resolve()
            elif not source.is_dir():
                prog_path = source.parent
        prog_dir: str = str(prog_path)
        if prog_dir not in roots:
            roots.append(prog_dir)
        pythonpath: str = tget(os.environ, "PYTHONPATH") or ""
        if pythonpath:
            for p in pythonpath.split(os.pathsep):
                if p:
                    resolved_p: Path = Path(p).resolve()
                    if resolved_p.is_dir():
                        resolved_s: str = str(resolved_p)
                        if resolved_s not in roots:
                            roots.append(resolved_s)
    # boxed:end
    with tempfile.TemporaryDirectory(None, "pyscriptc-pyright-") as tmp:
        config = Path(tmp) / "pyrightconfig.json"
        config.write_text(
            json.dumps(
                {
                    "stubPath": str(_PYRIGHT_STUBS),
                    "extraPaths": roots,
                    "executionEnvironments": [{"root": str(source.parent)}],
                }
            ),
            "utf-8",
        )
        try:
            proc = subprocess.run(
                [
                    *argv,
                    "--outputjson",
                    "--pythonversion",
                    f"{TARGET_VERSION_INFO[0]}.{TARGET_VERSION_INFO[1]}",
                    "--project",
                    tmp,
                    str(source),
                ],
                capture_output=True,
                text=True,
            )
        except FileNotFoundError as exc:
            raise CheckFailed(
                f"pyright is not installed (command {argv[0]!r}); "
                "install the extra: pip install 'pyscriptc[oracle-pyright]', or set PYRIGHT_BIN / put pyright on PATH"
            ) from exc
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        output = (proc.stderr or proc.stdout).strip() or f"pyright exited {proc.returncode}"
        raise CheckFailed(output) from None
    summary: dict[str, Any] = {}
    if thas(report, "summary"):
        summary = tacc(report, "summary")
    errors: int = 0
    if thas(summary, "errorCount"):
        errors = tacc(summary, "errorCount")
    if errors == 0:
        return
    diagnostics: list[dict[str, Any]] = []
    if thas(report, "generalDiagnostics"):
        diagnostics = tacc(report, "generalDiagnostics")
    lines: list[str] = []
    for diag in diagnostics:
        severity: str = ""
        if thas(diag, "severity"):
            severity = tacc(diag, "severity")
        if severity == "error":
            lines.append(_format_diagnostic(diag))
    non_empty: list[str] = []
    for line in lines:
        if line:
            non_empty.append(line)
    output: str = "\n".join(non_empty) or f"pyright reported {errors} error(s)"
    raise CheckFailed(output)


def _format_diagnostic(diag: dict[str, Any]) -> str:
    rng: dict[str, Any] = {}
    if thas(diag, "range"):
        rng = tacc(diag, "range")
    start: dict[str, Any] = {}
    if thas(rng, "start"):
        start = tacc(rng, "start")
    line: int = 0
    if thas(start, "line"):
        line = tacc(start, "line")
    line += 1
    message: str = ""
    if thas(diag, "message"):
        message = tacc(diag, "message")
    message_lines: list[str] = message.splitlines()
    if message_lines:
        message = message_lines[0]
    else:
        message = ""
    rule: str = ""
    if thas(diag, "rule"):
        rule = tacc(diag, "rule")
    suffix: str = ""
    if rule:
        suffix = f" [{rule}]"
    file: str = ""
    if thas(diag, "file"):
        file = tacc(diag, "file")
    return f"{file}:{line}: error: {message}{suffix}"
