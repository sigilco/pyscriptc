"""The LLVM emitter: the composed `Emitter` class and the toolchain entry points.

`Emitter` is the mixin composition of the areas under `emit/llvm/`. The
driver owns the two things that are not emitter areas: the public entry
points (`emit_llvm`, `standalone_entry`) and the toolchain calls that turn
emitted text into a binary (`link_binary`, `compile_unit`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from pyscriptc import embed, rtcache, zigshim
from pyscriptc.dwarf import DwarfEmitter
from pyscriptc.emit._ir import _items, _name_list, _opt_module_fallback, _opt_str, _opt_str_or_none
from pyscriptc.emit.llvm._abi import AbiMixin
from pyscriptc.emit.llvm._calls import CallsMixin
from pyscriptc.emit.llvm._core import CoreMixin
from pyscriptc.emit.llvm._exprs import ExprsMixin
from pyscriptc.emit.llvm._funcs import FuncsMixin
from pyscriptc.emit.llvm._ndarray import NdArrayMixin
from pyscriptc.emit.llvm._print import PrintMixin
from pyscriptc.emit.llvm._stdlib import StdlibMixin
from pyscriptc.emit.llvm._stmts import StmtsMixin
from pyscriptc.emit.llvm._tupkey import TupleKeyMixin
from pyscriptc.errors import IRError
from pyscriptc.ir import assert_same_cpython


def _cc_argv(cc: str) -> list[str]:
    """The cc prefix argv, with `zig` resolved through the ziglang shim.

    `pip install ziglang` ships the zig binary without a `zig` console
    script, so a wheel-only install has nothing on PATH. When the name does
    not resolve and the ziglang package does, the shim installed by
    `pyscriptc.zigshim` is used directly.
    """
    argv = cc.split()
    if argv and argv[0] == "zig" and shutil.which("zig") is None:
        resolved = zigshim.resolve_zig()
        if resolved is not None:
            argv[0] = resolved
            if len(argv) < 2 or argv[1] != "cc":
                argv.insert(1, "cc")
    return argv


class Emitter(
    AbiMixin,
    CallsMixin,
    CoreMixin,
    ExprsMixin,
    FuncsMixin,
    NdArrayMixin,
    PrintMixin,
    StdlibMixin,
    StmtsMixin,
    TupleKeyMixin,
):
    """Emits the textual LLVM IR of one module.

    The areas are mixins, one per concern, so the file that owns a piece of
    emission is the file that owns it. The composition order does not matter:
    no area calls `super()`, they all go through `self`.
    """


def emit_llvm(
    module: dict[str, Any],
    call: str | None = None,
    args: list[Any] | None = None,
    standalone: bool = False,
    debug_info: bool = False,
    library: bool = False,
    binding: bool = False,
    wasm: bool = False,
) -> str:
    """With `standalone` and no `call`, main does nothing: module level code is not lowered.

    `library` is the `--emit lib` shape: no `main`, an exported
    `pyscriptc_main` that initializes the runtime and runs the module entry,
    and default visibility on the exported symbols while everything else
    stays hidden.

    `binding` is the `--emit binding` shape: no `main`, an exported
    `pyscriptc_main` that initializes runtime state, with default visibility
    on function definitions so the shared library exports them.

    `wasm` targets the WASI command ABI: the entry becomes `@__main_argc_argv`
    and `%.*s` printf lengths truncate to i32 (wasm32 varargs are 32-bit).
    """
    assert_same_cpython(module)
    if _name_list(module, "fences"):
        raise IRError("refusing to emit LLVM while fences are present")
    # boxed:begin
    # The island top level (issue #613): the module body runs island-side,
    # so there is nothing native to run. The program is the island seed
    # alone, emitted as the no-op main with the island prologue. Native
    # functions that lowered clean may stay in the IR (the emitter skips
    # them); the seed's namespace holds the real definitions.
    fallback = _opt_module_fallback(module)
    if (
        fallback is not None
        and _opt_str_or_none(fallback, "moduleTopLevel") == "island"
        and call is None
        and not (library or binding)
    ):
        dwarf = DwarfEmitter(_opt_str(module, "sourceFile")) if debug_info else None
        emitter = Emitter(module, dwarf, wasm=wasm)
        emitter.library = library
        emitter.binding = binding
        return emitter.emit_top_island()
    # boxed:end
    if not _items(module, "functions"):
        raise IRError("module has no functions to emit")
    dwarf = DwarfEmitter(_opt_str(module, "sourceFile")) if debug_info else None
    return Emitter(module, dwarf, wasm=wasm).emit(
        call, [] if args is None else args, standalone, library=library, binding=binding
    )


def sanitize_flags(sanitize: list[str] | None) -> list[str]:
    """`-fsanitize=a,b` argv fragment, or [] when no sanitizers are requested."""
    if not sanitize:
        return []
    return ["-fsanitize=" + ",".join(sanitize)]


# The runtime's thread primitives are pthreads. A wasm target has no
# working pthread_create: wasi-libc stubs it to return EAGAIN, and its
# pthread_cond_wait traps. The link would succeed and the program would fail
# at run time with a libc error that names neither the target nor the reason.
# The refusal names both, at link time, before the sysroot is touched.
_WASM_TARGET_PREFIX = "wasm32"
# The symbols that need a second thread. `ps_lock_*` is not here: a lock on
# the one thread a WASI program has is a working mutex.
_THREAD_SYMBOLS = (
    "ps_thread_start2",
    "ps_thread_new",
    "ps_queue_new",
    "ps_cond_init",
    "ps_sem_new",
    "ps_event_new",
)


# The https:// hop needs libcurl at build time: the flag set is empty for a
# program whose emitted IR never reaches an https:// URL, so http-only
# programs carry no libcurl dependency. `PSC_CURL_DYNAMIC=1` opts out of the
# build-time link: ps_http_curl.c compiles without PSC_HAVE_CURL then, its
# stub returns 0 and the https:// request raises URLError at run time
# instead. PSC_HAVE_CURL is the compile-time side of the same decision: the
# driver defines it for the runtime units exactly when the link line gains
# libcurl, so a program that does not link libcurl never references a curl
# symbol (Mach-O has no undefined-weak-symbol story, so the old
# __attribute__((weak)) declarations broke every macOS link that skipped
# -lcurl).
PS_HTTP_CURL_SYMBOL = "@ps_http_request("
PS_CURL_DYNAMIC_ENV = "PSC_CURL_DYNAMIC"
PS_HAVE_CURL_DEFINE = "PSC_HAVE_CURL"
# The zlib define of the archive runtime (issue #1241): the driver compiles
# the runtime units with it exactly when the link line gains zlib.
PS_HAVE_ZLIB_DEFINE = "PSC_HAVE_ZLIB"


def _https_reachable(text: str) -> bool:
    """The emitted IR calls the HTTP client over an https:// URL.

    The scheme literal rides in the IR as a string constant; the client
    entry point anchors the call so a program that only imports
    urllib.parse (or embeds the scheme in a comment string) does not trip
    the detection.
    """
    return PS_HTTP_CURL_SYMBOL in text and "https://" in text


# The archive open symbols (#1241): the compressed members of a `.tar.gz`
# and the deflated zip members read through zlib, so their callers are the
# programs that gain the link flag.
_ARCHIVE_SYMBOLS = ("@ps_tarfile_open(", "@ps_zipfile_open(")


def _archive_reachable(text: str) -> bool:
    """The emitted IR opens an archive (the tarfile or zipfile surface)."""
    return any(symbol in text for symbol in _ARCHIVE_SYMBOLS)


def curl_link_flags(text: str, target: str | None = None) -> list[str]:
    """The libcurl link arguments this program's link line gains, if any.

    Resolved through `curl-config --libs` first, `pkg-config libcurl` when
    curl-config is absent or fails. A program that cannot reach an https://
    URL adds nothing, and `PSC_CURL_DYNAMIC=1` skips the build-time link
    (the runtime then raises URLError for https at run time). When the
    program does need libcurl and neither tool resolves it, the error names
    libcurl and the way to install it instead of a linker wall. wasm targets
    never link libcurl: ps_http.c owns their whole urlopen story as a stub.
    """
    if target is not None and target.startswith("wasm32"):
        return []
    if not _https_reachable(text):
        return []
    if os.environ.get(PS_CURL_DYNAMIC_ENV, "").strip() == "1":
        return []
    argvs = [["curl-config", "--libs"], ["pkg-config", "--libs", "libcurl"]]
    for argv in argvs:
        tool = shutil.which(argv[0])
        if tool is None:
            continue
        proc: subprocess.CompletedProcess | None = subprocess.run(
            [tool, *argv[1:]], capture_output=True, text=True, timeout=30
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return [str(part) for part in proc.stdout.split()]
    raise IRError(
        "this program makes an https:// request and the runtime links libcurl "
        "for it at build time, but neither curl-config nor pkg-config found "
        "libcurl on this machine: install the libcurl development package "
        "(Debian/Ubuntu: apt install libcurl-dev or libcurl4-openssl-dev; "
        "macOS: brew install curl; Fedora: dnf install libcurl-devel) or set "
        "PSC_CURL_DYNAMIC=1 to build without it (https then raises URLError "
        "at run time)"
    )


def zlib_link_flags(text: str, target: str | None = None) -> list[str]:
    """The zlib link arguments this program's link line gains, if any.

    The archive runtime (ps_archive.c) reads the gzip stream of a `.tar.gz`
    and the deflate method of a zip member through zlib, so a program that
    reaches one of the archive symbols links zlib. A program that never
    touches an archive carries no zlib dependency, the way an http-only
    program carries no libcurl. The wasm and Windows targets never link
    zlib: their toolchains ship no zlib, and the compressed members raise
    at run time there.
    """
    if target is not None and (target.startswith("wasm32") or target.endswith("windows")):
        return []
    if not _archive_reachable(text):
        return []
    return ["-lz"]


def refuse_unsupported_target(text: str, target: str | None) -> None:
    """Refuse a target that cannot run the runtime's thread primitives.

    The check is on the emitted text, not on the source: the runtime links
    every `.c` file, but the thread primitives only reach the binary when
    the program uses them. A program that never starts a thread links fine
    for wasm; a program that does gets the refusal instead of a libc error
    at run time.
    """
    if target is None:
        return
    if not target.startswith(_WASM_TARGET_PREFIX):
        return
    # The IR names a global as `@symbol(`, both in its declaration and in
    # every call. Anchoring on that form keeps a colliding name (say
    # `not_ps_thread_start2`) from reading as a use of the runtime symbol.
    used: list[str] = [symbol for symbol in _THREAD_SYMBOLS if f"@{symbol}(" in text]
    if not used:
        return
    raise IRError(
        f"the {target} target has no working pthreads, so the runtime's "
        f"thread primitives ({', '.join(used)}) cannot be used there; "
        "threads are a native-only surface for now (issue #172)"
    )


def refuse_windows_host(target: str | None) -> None:
    """Refuse an emitted-program build on a native Windows host (PS4305).

    The emitted-program path links the POSIX-only runtime (`dlfcn.h`,
    `dirent.h`, `unistd.h`), which MinGW-w64 does not provide, so a native
    Windows compile dies in a wall of C header errors. The Windows tier is
    explain/coverage-only by decision (#285), so the compiler says so plainly
    before the toolchain runs. Cross-compiling a Windows target from a Unix
    host is a different case and stays allowed (issue #420).
    """

    if sys.platform != "win32":
        return
    raise IRError(
        "PS4305: emitted programs are not supported on a native Windows host yet: the runtime "
        "needs POSIX headers that MinGW-w64 does not provide. Use `pyscriptc explain` or "
        "`pyscriptc coverage` to validate the workload, or cross-compile from macOS or Linux "
        "with zig (`--target x86_64-windows-gnu`). See packaging/TOOLCHAIN.md."
    )


def link_binary(
    llvm_path: Path,
    output: Path,
    driver: str = "clang",
    target: str | None = None,
    record: list[list[str]] | None = None,
    link_driver: str | None = None,
    sanitize: list[str] | None = None,
    timings: dict[str, float] | None = None,
    debug_info: bool = False,
    compile_units: list[Path] | None = None,
    link_units: list[Path] | None = None,
    link_flags: list[str] | None = None,
    include_dirs: list[Path] | None = None,
    shared: bool = False,
    embed_mode: str | None = None,
    engine_defines: list[str] | None = None,
    engine_pack: str | None = None,
) -> None:
    """Link `.ll` text plus the C runtime into `output`.

    Two-stage: `.ll -> .o`, then objects + runtime `*.c` link. Required for
    `zig cc` on macOS (a `.ll` on the link line writes an empty binary there)
    and keeps per-target artifacts clean. `driver` is `clang` or `zig`
    (`zig cc`); `target` is a zig-style triple and requires the zig driver —
    it bundles the per-target sysroot that `clang --target` does not.
    `sanitize` is a `-fsanitize` name list (ASan+UBSan diagnostics for the
    runtime and the emitted code); it applies to every compile and the link,
    and the runtime object cache keys on it.
    `debug_info` asks cc for `-g` so the DWARF metadata in the `.ll` survives
    into the object file. On Darwin the linker moves the DWARF out of the
    executable into a `.dSYM` bundle, so the link step runs `dsymutil` to
    produce it; on ELF the sections stay in the binary.
    When `timings` is a dict, per-step cc/link wall milliseconds are added
    into it (`cc_compile`, `cc_link`).

    The `--ffi` manifest units join the same link shape as the runtime
    (`.agents/docs/ffi/ffi-manifest.md` section 4): `compile_units` are C
    sources the target cc compiles in the per-unit `.o` loop, `link_units`
    are prebuilt archives and objects that go straight on the link line, and
    `link_flags` are the per-manifest `-L`/`-l` arguments. Every one of them
    is optional, so a build with no manifest produces exactly the link line
    it produced before the FFI gate.
    `include_dirs` are added as `-I` to the manifest unit compiles only, so a
    vendored header next to the manifest resolves without touching the
    runtime's own include surface.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    refuse_windows_host(target)
    if driver == "zig":
        # `pip install ziglang` alone satisfies this: the wheel ships the zig
        # binary but only exposes `python-zig`, so pyscriptc installs a `zig`
        # PATH shim pointing at `python -m ziglang`. A stale shim (its venv
        # is gone) is not trusted and gets rebuilt or rejected here.
        zigshim.ensure_on_path()
    if target is not None and driver != "zig":
        raise IRError("--target requires --driver zig (bundled sysroot per target)")
    cc = "zig cc" if driver == "zig" else driver
    runtime = runtime_dir()
    text = llvm_path.read_text(encoding="utf-8")
    # The refusal comes before the sysroot is touched: a program that
    # cannot run threads on the target should not reach the compiler at all.
    refuse_unsupported_target(text, target)
    sources: list[str] = sorted([str(path) for path in runtime.glob("*.c")])
    is_wasm = target is not None and target.startswith("wasm32")
    # wasm32-wasi-p2: the same p1 core module, wrapped into a WASI 0.2
    # component by wasm-tools after the link. The core build is identical
    # to wasm32-wasi-musl; only the wrapper step differs.
    is_wasi_p2: bool = is_wasm and (target or "").endswith("wasi-p2")
    if is_wasi_p2:
        target = (target or "").replace("wasi-p2", "wasi-musl")
    is_wasm = is_wasm and not is_wasi_p2
    target_flags: list[str] = ["-target", target] if target is not None else []
    # wasm32-wasi: try/except lowers to setjmp/longjmp, which wasi-libc builds
    # from wasm exception handling. The flags unlock the sjlj lowering and the
    # exception-handling target feature; the vendored rt_wasm.c below supplies
    # the setjmp runtime zig ships as source but never builds.
    # TODO(zig-0.18): drop -D__wasm_exception_handling__ and the target-feature
    # pair if zig 0.18 (LLVM 23) defaults them; keep the -mllvm pair only as
    # long as zig still needs it.
    wasm_flags: list[str] = (
        [
            "-mllvm",
            "-wasm-enable-sjlj",
            "-mllvm",
            "-wasm-use-legacy-eh=false",
            "-D__wasm_exception_handling__",
            "-Xclang",
            "-target-feature",
            "-Xclang",
            "+exception-handling",
        ]
        if (is_wasm or is_wasi_p2)
        else []
    )
    if (is_wasm or is_wasi_p2) and output.suffix != ".wasm":
        output = output.with_suffix(".wasm")
    san_flags = sanitize_flags(sanitize)
    dbg_flags: list[str] = ["-g"] if debug_info else []
    pic_flags: list[str] = ["-fPIC"] if shared else []
    curl_flags = curl_link_flags(text, target)
    # The runtime units compile with PSC_HAVE_CURL exactly when the link line
    # gains libcurl: ps_http_curl.c's real implementation (and its curl
    # symbol references) exist only under the macro, so a no-curl link never
    # sees one. The define rides the per-unit flags, not the link line.
    curl_defines: list[str] = [f"-D{PS_HAVE_CURL_DEFINE}"] if curl_flags else []
    # The archive runtime units compile with PSC_HAVE_ZLIB exactly when the
    # link line gains zlib: the gzip and deflate readers of ps_archive.c
    # exist only under the macro, so a program that never opens an archive
    # links no zlib symbol (issue #1241).
    zlib_flags = zlib_link_flags(text, target)
    zlib_defines: list[str] = [f"-D{PS_HAVE_ZLIB_DEFINE}"] if zlib_flags else []
    # Engine defines (issue #667): the island runtime's engine seam
    # (`PS_ENGINE_START` in ps_island.c) compiles the PyPy embedding path
    # under `-DPS_ENGINE_PYPY`. The driver emits the define from the
    # descriptor: a PyPy-kind engine (kind `pypy-interpreter` or abi
    # `libpython=pypy-c`) gets the define plus the include path from the
    # descriptor's abi `include` entry, a path relative to the descriptor
    # file; a PyPy engine without one refuses with a clear error. The
    # default (no engine or the built-in cpython) emits nothing and keeps
    # the CPython path byte-identical.
    defines: list[str] = [*curl_defines, *zlib_defines, *(engine_defines or [])]
    tail: list[str] = san_flags + ["-lm"] + curl_flags + zlib_flags + ["-o", str(output)]
    if "ps_island_" in text:
        if target is not None:
            raise IRError(
                "island fallback embeds the host CPython; "
                "cross-compiling it needs a cross-built libpython (explain-only)"
            )
        import sysconfig

        include = sysconfig.get_path("include")
        libdir = sysconfig.get_config_var("LIBDIR")
        version = sysconfig.get_config_var("VERSION")
        # boxed:begin
        # Issue #668: an engine that names a runtime pack links the pack's
        # runtime instead of the host's. The pack carries the include
        # directory (`include/pypy3.11`), the shared library
        # (`libpypy3.11-c`) and the stdlib tree (`lib/pypy3.11/`), and the
        # link flags are the pack's own: the library goes on by soname
        # (a path-named entry lands in `NEEDED` verbatim and breaks the
        # first directory move) and the relative rpath points at the
        # staged `lib/`, where the portable libraries the pack ships live
        # next to the library itself.
        if engine_pack is not None:
            if target is not None:
                raise IRError(
                    "an engine runtime pack links the pinned runtime for this host; cross-compiling it is explain-only"
                )
            pypy_pack = embed.lock_pypy_pack()
            pack_directory = embed.ensure_pypy_pack(pypy_pack)
            pypy_parts: tuple[str, list[str]] = embed.pypy_link_flags(pack_directory, pypy_pack.python)
            pypy_include, pypy_flags = pypy_parts
            include = pypy_include
            target_flags.extend(["-I", include])
            tail = pypy_flags + tail
        else:
            # --embed-python: host links the compiler interpreter (the line below is
            # unchanged), bundle links the pinned runtime pack, auto picks host when
            # this interpreter has a shared libpython (the wheel or venv case) and
            # bundle otherwise (the release binary, where sysconfig describes the
            # build machine). See src/pyscriptc/embed.py and issue #657.
            embed_mode = embed.resolve_mode(embed_mode)
            if embed_mode == "bundle":
                if target is not None:
                    raise IRError(
                        "--embed-python=bundle links the pinned runtime pack for this host; "
                        "cross-compiling it is explain-only"
                    )
                pack = embed.lock_pack()
                pack_directory = embed.ensure_pack(pack)
                embed_version = embed.python_version()
                link_parts: tuple[str, list[str]] = embed.link_flags(pack_directory, embed_version)
                include, embed_flags = link_parts
                target_flags.extend(["-I", include])
                tail = embed_flags + tail
            else:
                if include is None or not Path(include).is_dir():
                    raise IRError(
                        f"the island link needs the CPython headers ({include or 'include'}); "
                        "this interpreter has no usable header directory. On a self-compiled "
                        "pyscriptc bundle, rebuild it with --embed-python=bundle --embed-headers, "
                        "or compile this program with --embed-python=bundle so the pinned "
                        "runtime pack supplies the headers"
                    )
        # boxed:end
        if engine_pack is None:
            target_flags.extend(["-I", include])
            if not Path(libdir).is_dir():
                # A relocatable build (a python-build-standalone install)
                # reports the build machine's LIBDIR (`/install/lib`): the
                # library travels with the interpreter, so the interpreter's
                # own directory is the real link directory (the same rule
                # host_has_shared_libpython applies).
                libdir = str(Path(sys.executable).resolve().parent.parent / "lib")
            # A bundle link already carries the pack's own library (by path)
            # and the relative rpath that keeps the output relocatable. The
            # host's `-L`/`-l`/`-rpath` line would add a second load command
            # by absolute path, and that one wins at load time: the bundle
            # would run only where the build machine's Python lives, which is
            # the host-link footgun the post-link audit refuses (issue #1247).
            if embed_mode != "bundle":
                tail = [f"-L{libdir}", f"-lpython{version}", f"-Wl,-rpath,{libdir}"] + tail
    else:
        sources = [source for source in sources if not source.endswith("ps_island.c")]
    if is_wasm or is_wasi_p2:
        # fork/exec (ps_sub.c) and dlopen (ps_mix.c) have no WASI preview1
        # story; ps_island.c is already gone above. ps_thread.c stays: the
        # Lock/RLock primitives are real mutexes and work on the one thread a
        # WASI program has (Thread/Condition/Event/Semaphore stay fenced by
        # the lowerer), and a 0.2 component has no thread world to spawn into.
        refused = sorted(
            {
                symbol
                for symbol in ("ps_sub_", "ps_mix_", "ps_island_", "ps_aproc_", "ps_popen_", "ps_pipe_")
                if symbol in text
            }
        )
        if refused:
            what = ", ".join([f"{symbol[:-1]}*" for symbol in refused])
            raise IRError(
                f"target {target or ''} refuses {what}: WASI has no subprocess, dynamic-loading "
                "or island story (see docs/divergences.md)"
            )
        # socket.socket lowers onto the ps_sock_* helpers; WASI has no socket
        # story, so a socket call is refused here like the subprocess one.
        # The asyncio stream surface (#1281) rides the same socket, so its
        # helpers are refused by the same probe.
        sock_refused = [
            symbol
            for symbol in ("ps_sock_new", "ps_sock_bind", "ps_sock_connect", "ps_stream_open")
            if f"@{symbol}(" in text
        ]
        if sock_refused:
            raise IRError(
                f"target {target or ''} refuses {', '.join(sock_refused)}: WASI has no "
                "socket story the runtime lowers (see docs/divergences.md)"
            )
        # os.symlink/os.readlink lower onto ps_os_symlink/ps_os_readlink; the
        # wasi stubs in ps_compat.c exist only so ps_path.c compiles, and a
        # program that calls them is refused here, before the sysroot runs.
        # os.pipe/os.dup/os.dup2 have no WASI story either (wasi-libc keeps
        # pipe and dup out of the surface), so the ps_osfd.c trio refuses the
        # same way.
        link_refused = [
            symbol
            for symbol in ("ps_os_symlink", "ps_os_readlink", "ps_os_pipe", "ps_os_dup", "ps_os_dup2")
            if f"@{symbol}(" in text
        ]
        if link_refused:
            raise IRError(
                f"target {target or ''} refuses {', '.join(link_refused)}: WASI has no "
                "symbolic-link story the runtime lowers (see docs/divergences.md)"
            )
        # os.kill/os.killpg lower onto ps_os_kill/ps_os_killpg; WASI has no
        # process identifiers, so a kill call is refused here too.
        kill_refused = [symbol for symbol in ("ps_os_kill", "ps_os_killpg") if f"@{symbol}(" in text]
        if kill_refused:
            raise IRError(
                f"target {target or ''} refuses {', '.join(kill_refused)}: WASI has no "
                "process-identifier story the runtime lowers (see docs/divergences.md)"
            )
        # os.system lowers onto ps_os_system, which shells out; WASI has no
        # subprocess story, so the call is refused here too.
        system_refused = [symbol for symbol in ("ps_os_system",) if f"@{symbol}(" in text]
        if system_refused:
            raise IRError(
                f"target {target or ''} refuses {', '.join(system_refused)}: WASI has no "
                "subprocess story the runtime lowers (see docs/divergences.md)"
            )
        sources = [
            source
            for source in sources
            if not source.endswith(("ps_sub.c", "ps_mix.c", "ps_aproc.c", "ps_popen.c", "ps_sock.c", "ps_stream.c"))
        ]
        sources.append(str(runtime / "wasm" / "rt_wasm.c"))
    # The `--ffi` manifest units join the same per-unit compile loop as the
    # runtime: a `.c` unit compiles like a runtime file, an archive goes
    # straight on the link line (`.agents/docs/ffi/ffi-manifest.md` section 4).
    # A missing unit is refused before the compiler runs, so the failure names
    # the manifest that declared it instead of surfacing as a cc error.
    _require_units(compile_units, link_units)
    no_units: list[Path] = []
    ffi_sources: list[str] = [str(unit) for unit in compile_units or no_units]
    ffi_archives: list[str] = [str(unit) for unit in link_units or no_units]
    sources.extend(ffi_sources)
    # zig cannot compile C sources inside a link invocation for Mach-O, so
    # every unit goes to .o first and the link line carries objects only.
    use_cache = rtcache.prepare()
    ll_obj = output.with_name(f"{output.name}.{llvm_path.stem}.o")
    ll_kind: list[str] = ["-x", "ir"] if driver == "clang" else []
    ll_argv = (
        cc.split()
        + ["-O2"]
        + pic_flags
        + wasm_flags
        + dbg_flags
        + san_flags
        + ll_kind
        + ["-c", str(llvm_path), "-o", str(ll_obj)]
        + target_flags
    )
    no_final: Path | None = None
    jobs: list[tuple[list[str], Path | None]] = [(ll_argv, no_final)]
    objects: list[Path] = [ll_obj]
    hits = 0
    # A manifest unit compiles against the manifest's own directory (vendored
    # headers) and against the runtime directory (ps_rt.h, the contract the
    # thunk is written against). The runtime units gain nothing.
    ffi_include_flags = ["-I", str(runtime)]
    manifest_include_dirs: list[Path] = include_dirs or no_units
    for directory in [str(path) for path in manifest_include_dirs]:
        ffi_include_flags.extend(["-I", directory])
    # The manifest units carry the manifest's own include dirs; the runtime
    # units keep the flags they always had, so a manifest-free build compiles
    # the runtime exactly as it did before the FFI gate.
    for source in sources:
        src = Path(source)
        flags: list[str] = ["-O2"] + pic_flags + wasm_flags + san_flags + defines + target_flags
        extra_dirs: list[Path] = []
        if source in ffi_sources:
            flags.extend(ffi_include_flags)
            extra_dirs = [runtime] + (include_dirs or no_units)
        if use_cache:
            final = rtcache.object_path(src, runtime, cc.split(), flags, extra_dirs)
            objects.append(final)
            if final.exists():
                hits += 1
                continue
            tmp = rtcache.temp_for(final)
            jobs.append((_cc_argv(cc) + flags + ["-c", source, "-o", str(tmp)], final))
        else:
            obj = output.with_name(f"{output.name}.{src.stem}.o")
            objects.append(obj)
            jobs.append((_cc_argv(cc) + flags + ["-c", source, "-o", str(obj)], None))
    if record is not None:
        state = f"on dir={rtcache.cache_dir()}" if use_cache else "off"
        record.append(["#", f"rtcache {state} hit={hits} miss={len(jobs) - 1}"])
        for job_argv, _job_final in jobs:
            record.append([str(arg) for arg in job_argv])
    cc_started = time.perf_counter()
    proc: subprocess.CompletedProcess | None = rtcache.run_jobs(jobs)
    if timings is not None:
        timings["cc_compile"] = round((time.perf_counter() - cc_started) * 1000.0, 3)
    ok: bool = proc is None
    if ok:
        # no -O on the link line: it is a compile flag and zig's Mach-O
        # driver crashes on it (0.16.0)
        link_cc = ("zig cc" if link_driver == "zig" else link_driver) if link_driver else cc
        link_mode: list[str] = ["-shared"] if shared else []
        argv: list[Any] = [
            *_cc_argv(link_cc),
            *link_mode,
            *objects,
            *ffi_archives,
            *target_flags,
            *(link_flags or []),
            *tail,
        ]
        if record is not None:
            record.append([str(arg) for arg in argv])
        link_started = time.perf_counter()
        proc = subprocess.run(argv, capture_output=True, text=True)
        if timings is not None:
            timings["cc_link"] = round((time.perf_counter() - link_started) * 1000.0, 3)
    if proc is not None and proc.returncode != 0:
        detail: str = str((proc.stderr or proc.stdout).strip())
        raise IRError(f"{cc} failed to assemble LLVM IR: {detail}")
    if is_wasi_p2:
        _wrap_wasi_p2(output, record)
    if ok and debug_info:
        _write_debug_symbols(output, record)


def _wrap_wasi_p2(core: Path, record: list[list[str]] | None) -> None:
    """Wrap a WASI preview1 core module into a WASI 0.2 component.

    The core module imports the preview1 host functions; the component
    imports `wasi:cli/run@0.2.x` instead, and the pinned adapter module
    translates between the two. `wasm-tools component new --adapt` does the
    wrapping; the adapter is fetched and sha256-verified first, so the
    component is reproducible.

    The component replaces the core module at the requested path: the
    caller asked for one artifact, and a leftover core module next to it
    would be the one that gets run.
    """
    from pyscriptc import wasm_adapter

    tools = wasm_adapter.wasm_tools()
    adapter = wasm_adapter.adapter_path()
    staged = core.with_name(core.stem + ".component.wasm")
    argv = [
        tools,
        "component",
        "new",
        str(core),
        "--adapt",
        f"wasi_snapshot_preview1={adapter}",
        "-o",
        str(staged),
    ]
    if record is not None:
        record.append(argv)
    proc = subprocess.run(argv, capture_output=True, text=True)
    if proc.returncode != 0:
        detail: str = (proc.stderr or proc.stdout).strip()
        raise IRError(f"wasm-tools failed to wrap the core module into a WASI 0.2 component: {detail}")
    staged.replace(core)


def runtime_dir() -> Path:
    """The C runtime directory the emitter links beside every program.

    The runtime lives next to the package root, not next to the emitter
    modules, so the package can grow without moving the data files.
    """
    return Path(__file__).resolve().parents[2] / "runtime"


def _require_units(compile_units: list[Path] | None, link_units: list[Path] | None) -> None:
    """Refuse a declared unit that is not on disk, before the compiler runs.

    A missing file would otherwise surface as a cc error halfway through the
    build, which names the compiler and not the manifest that declared it.
    """
    for units in (compile_units, link_units):
        for unit in units or []:
            if not unit.exists():
                raise IRError(f"the declared unit {unit} does not exist")


def _write_debug_symbols(output: Path, record: list[list[str]] | None) -> None:
    """Move the DWARF out of the linker into a `.dSYM` bundle on Darwin.

    The Mach-O linker does not keep the debug sections in the executable, so
    `lldb` finds the line table in the companion `.dSYM`. On ELF the sections
    stay in the binary and there is nothing to do.
    """
    if sys.platform != "darwin":
        return
    bundle = output.with_name(f"{output.name}.dSYM")
    argv = ["xcrun", "dsymutil", str(output), "-o", str(bundle)]
    if record is not None:
        record.append(argv)
    proc = subprocess.run(argv, capture_output=True, text=True)
    if proc.returncode != 0:
        detail: str = (proc.stderr or proc.stdout).strip()
        raise IRError(f"dsymutil failed to write the debug symbols: {detail}")


def compile_unit(
    llvm_path: Path,
    output: Path,
    kind: str,
    driver: str = "clang",
    target: str | None = None,
    record: list[list[str]] | None = None,
    timings: dict[str, float] | None = None,
    debug_info: bool = False,
) -> None:
    """Compile the module's `.ll` alone to assembly (`asm`) or an object (`obj`)."""
    refuse_windows_host(target)
    if driver == "zig":
        zigshim.ensure_on_path()
    if target is not None and driver != "zig":
        raise IRError("--target requires --driver zig (bundled sysroot per target)")
    output.parent.mkdir(parents=True, exist_ok=True)
    cc = "zig cc" if driver == "zig" else driver
    mode = "-S" if kind == "asm" else "-c"
    ir_kind: list[str] = ["-x", "ir"] if driver == "clang" else []
    target_flags: list[str] = ["-target", target] if target is not None else []
    dbg_flags: list[str] = ["-g"] if debug_info else []
    argv = _cc_argv(cc)
    argv = [*argv, "-O2", *dbg_flags, *ir_kind, mode, str(llvm_path), "-o", str(output), *target_flags]
    if record is not None:
        record.append(argv)
    started = time.perf_counter()
    proc = subprocess.run(argv, capture_output=True, text=True)
    if timings is not None:
        timings["cc_compile"] = round((time.perf_counter() - started) * 1000.0, 3)
    if proc.returncode != 0:
        raise IRError(f"{cc} failed to emit {kind}: {(proc.stderr or proc.stdout).strip()}")
