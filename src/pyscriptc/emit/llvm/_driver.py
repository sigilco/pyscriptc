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
import tempfile
import time
from pathlib import Path
from typing import Any

from pyscriptc import rtcache as rtcache
from pyscriptc.emit.llvm._emitter import Emitter as Emitter
from pyscriptc.emit.llvm._emitter import emit_llvm as emit_llvm
from pyscriptc.errors import IRError
from pyscriptc.tacc import tget, thas, tset


def _cc_argv(cc: str) -> list[str]:
    """The cc prefix argv, with `zig` resolved through the ziglang shim.

    `pip install ziglang` ships the zig binary without a `zig` console
    script, so a wheel-only install has nothing on PATH. When the name does
    not resolve and the ziglang package does, the shim installed by
    `pyscriptc.zigshim` is used directly.
    """
    argv = cc.split()
    if argv and argv[0] == "zig" and shutil.which("zig") is None:
        from pyscriptc import zigshim

        resolved = zigshim.resolve_zig()
        if resolved is not None:
            argv[0] = resolved
            if len(argv) < 2 or argv[1] != "cc":
                argv.insert(1, "cc")
    return argv


def _apple_link_target(target: str | None) -> bool:
    """True when the final linker is Mach-O rather than ELF/COFF/wasm."""
    if target is not None:
        return thas(target, "macos") or thas(target, "apple") or thas(target, "darwin")
    return sys.platform == "darwin"


def gc_sections_link_flag(target: str | None) -> str:
    """The linker flag that collects unused function sections on this target."""
    return "-Wl,-dead_strip" if _apple_link_target(target) else "-Wl,--gc-sections"


def _framework_search_flags(link_flags: list[str] | None) -> list[str]:
    """The `-F` search paths inside a link-flag vector.

    Framework search paths are compile vocabulary too: `<Accelerate/Accelerate.h>`
    resolves through `-F`, while the `-framework` pair itself is link-only.
    """
    flags: list[str] = []
    if link_flags is None:
        return flags
    for flag in link_flags:
        if flag.startswith("-F"):
            flags.append(flag)
    return flags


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
WASM_RUNTIME_EXCLUDED_SOURCES = (
    "ps_sub.c",
    "ps_mix.c",
    "ps_aproc.c",
    "ps_popen.c",
    "ps_sock.c",
    "ps_stream.c",
)

# The compile flags of every wasm object: wasm exception handling plus the
# SJLJ lowering the try/binding guards use. Shared by the binary link and
# the static-library lane so both object sets carry the same ABI.
WASM_COMPILE_FLAGS = [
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

_THREAD_SYMBOLS = (
    "ps_thread_start2",
    "ps_thread_new",
    "ps_queue_new",
    "ps_cond_init",
    "ps_sem_new",
    "ps_event_new",
    "ps_loop_call_threadsafe",
    "ps_loop_submit_coroutine",
    "ps_cfuture_result",
    "ps_cfuture_result_wait",
    "ps_cfuture_exception_wait",
    "ps_cfuture_exception_wait_all",
    "ps_cfuture_exception_value",
)


# The HTTP client rides libcurl at build time: the flag set is empty for a
# program whose emitted IR never calls ps_http_request, so non-HTTP programs
# carry no libcurl dependency. `PSC_CURL_DYNAMIC=1` opts out of the
# build-time link: ps_http_curl.c compiles without PSC_HAVE_CURL then, its
# stub returns 0, plaintext falls back to the owned degraded client and an
# https:// request raises URLError at run time. PSC_HAVE_CURL is the
# compile-time side of the same decision: the driver defines it for the
# runtime units exactly when the link line gains libcurl, so a program that
# does not link libcurl never references a curl symbol.
PS_HTTP_CURL_SYMBOL = "@ps_http_request("
PS_CURL_DYNAMIC_ENV = "PSC_CURL_DYNAMIC"
PS_HAVE_CURL_DEFINE = "PSC_HAVE_CURL"
# The zlib define of the archive runtime (issue #1241): the driver compiles
# the runtime units with it exactly when the link line gains zlib.
PS_HAVE_ZLIB_DEFINE = "PSC_HAVE_ZLIB"


def _http_client_reachable(text: str) -> bool:
    """The emitted IR calls the HTTP client."""
    return PS_HTTP_CURL_SYMBOL in text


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
    call adds nothing, and `PSC_CURL_DYNAMIC=1` skips the build-time link
    (plaintext then uses the owned degraded fallback and https raises
    URLError at run time). When the program does need libcurl and neither
    tool resolves it, the error names libcurl and the way to install it
    instead of a linker wall. wasm targets never link libcurl: ps_http.c
    owns their whole urlopen story as a stub.
    """
    if target is not None and target.startswith("wasm32"):
        return []
    if not _http_client_reachable(text):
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
        "this program makes an HTTP request and the runtime links libcurl "
        "for it at build time, but neither curl-config nor pkg-config found "
        "libcurl on this machine: install the libcurl development package "
        "(Debian/Ubuntu: apt install libcurl-dev or libcurl4-openssl-dev; "
        "macOS: brew install curl; Fedora: dnf install libcurl-devel) or set "
        "PSC_CURL_DYNAMIC=1 to build without it (plaintext uses the degraded fallback; "
        "https then raises URLError at run time)"
    )


def zlib_link_flags(text: str, target: str | None = None) -> list[str]:
    """The compression library link arguments the archive runtime gains.

    The archive runtime (ps_archive.c) reads the gzip stream of a `.tar.gz`
    and the deflate method of a zip member through zlib, the `r:bz2` tar
    mode and the bzip2 zip member through libbz2, and the `r:xz` tar mode
    through liblzma, so a program that reaches one of the archive symbols
    links zlib itself, with libbz2 and liblzma joining at the call site
    behind the header probe (a host without their dev packages still
    compiles, the modes raising at run time there). A program that never touches an archive carries none
    of them, the way an http-only program carries no libcurl. The wasm and
    Windows targets never link them: their toolchains ship none, and the
    compressed modes raise at run time there. The libbz2/liblzma adoption
    is the library-adoption lane (issue #2370): each adopted library
    retires self-implemented surface - here the runtime raise the modes
    used to carry.
    """
    if target is not None and (target.startswith("wasm32") or target.endswith("windows")):
        return []
    if not _archive_reachable(text):
        return []
    return ["-lz"]


_HEADER_PROBE_CACHE: dict[tuple[str, str, str], bool] = {}


def cc_has_header(cc: str, header: str, target: str | None) -> bool:
    """Whether the driver's cc compiles a unit that includes `header`.

    The compression libraries of the archive runtime are a build-host
    capability, not a given: libbz2 and liblzma ship with fewer base
    images than zlib, and a zig cross sysroot carries neither. A host
    without the headers still compiles every program - the compressed
    modes degrade to the same runtime raise the wasm and Windows targets
    always carry, because a compiler that refuses on a missing optional
    dev package breaks the zero-friction contract for a feature the
    program may never call. The probe goes through the same cc argv (and
    target triple) the real compile uses, cached per (cc, header,
    target), so the answer matches what the assemble step would find.
    """
    key = (cc, header, target or "")
    cached = _HEADER_PROBE_CACHE.get(key)
    if cached is not None:
        return cached

    ok = False
    try:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "probe.c"
            obj = Path(td) / "probe.o"
            src.write_text(f"#include <{header}>\nint main(void) {{ return 0; }}\n")
            argv = [*_cc_argv(cc)]
            if target is not None:
                argv += ["-target", target]
            argv += [str(src), "-c", "-o", str(obj)]
            proc = subprocess.run(argv, capture_output=True, timeout=60)
            ok = proc.returncode == 0
    except Exception:
        ok = False
    _HEADER_PROBE_CACHE[key] = ok
    return ok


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


def refuse_wasm_runtime_surface(text: str, target: str | None) -> None:
    """Refuse runtime surfaces WASI does not carry before the target artifact links.

    The thread refusal above covers the primitives that would fail inside
    wasi-libc. This refusal covers surfaces whose runtime units are omitted
    from wasm links and archives altogether. It runs against the emitted IR
    so a module that never calls them still produces the smaller artifact.
    """
    if target is None or not target.startswith(_WASM_TARGET_PREFIX):
        return
    # fork/exec (ps_sub.c) and dlopen (ps_mix.c) have no WASI preview1
    # story. ps_thread.c stays: the Lock/RLock primitives are real mutexes
    # and work on the one thread a WASI program has.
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
    # story. The asyncio stream surface rides the same socket.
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
    # The wasi stubs in ps_compat.c exist only so ps_path.c compiles. A use
    # of the link/pipe/descriptor-copy surface is a target refusal instead.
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
    # WASI has no process identifiers.
    kill_refused = [symbol for symbol in ("ps_os_kill", "ps_os_killpg") if f"@{symbol}(" in text]
    if kill_refused:
        raise IRError(
            f"target {target or ''} refuses {', '.join(kill_refused)}: WASI has no "
            "process-identifier story the runtime lowers (see docs/divergences.md)"
        )
    # os.system shells out.
    system_refused = [symbol for symbol in ("ps_os_system",) if f"@{symbol}(" in text]
    if system_refused:
        raise IRError(
            f"target {target or ''} refuses {', '.join(system_refused)}: WASI has no "
            "subprocess story the runtime lowers (see docs/divergences.md)"
        )


def refuse_windows_host(target: str | None, driver: str = "zig") -> None:
    """Refuse an emitted-program build on a native Windows host under the
    clang driver (PS4305).

    clang on Windows compiles against the MSVC/UCRT headers, where the POSIX
    surface the runtime uses (`ssize_t`, `read`, `close`) either is missing
    or carries only the deprecated underscore spellings, so a native clang
    compile dies in a wall of C errors. `zig cc` is the working lane: on a
    Windows host it targets x86_64-windows-gnu natively — the same triple
    the cross-compile lane (#420) compiles the runtime for — and ships the
    MinGW-w64 headers the runtime's portability guards are written against,
    so the zig driver compiles the same units natively that the cross lane
    compiles from a Unix host.
    """

    if sys.platform != "win32":
        return
    if driver == "zig":
        return
    raise IRError(
        "PS4305: emitted programs need the zig driver on a native Windows host: clang compiles "
        "against the MSVC headers, which lack the POSIX surface the runtime uses (`ssize_t`, "
        "`read`, `close`). `zig cc` targets x86_64-windows-gnu natively — the triple the "
        "cross-compile lane compiles — and is the default on Windows; install it with "
        "`pip install ziglang` or use --driver zig. See packaging/TOOLCHAIN.md."
    )


LINUX_X86_64_BUNDLE_GLIBC_FLOOR = "2.17"


def _bundle_target_matches_linux_x86_64(target: str, libc_floor: str, host_platform: str) -> bool:
    """Whether a zig target can run the linux-x86_64 runtime pack on this host."""
    if host_platform != "linux-x86_64":
        return False
    prefix = "x86_64-linux-gnu"
    if target == prefix:
        return True
    if not target.startswith(f"{prefix}."):
        return False
    version: list[str] = target[len(prefix) + 1 :].split(".")
    if len(version) != 2 or not version[0].isdigit() or not version[1].isdigit():
        return False
    floor: list[str] = libc_floor.split(".")
    if len(floor) != 2 or not floor[0].isdigit() or not floor[1].isdigit():
        return False
    major: int = int(version[0])
    minor: int = int(version[1])
    floor_major: int = int(floor[0])
    floor_minor: int = int(floor[1])
    if major != floor_major:
        return major > floor_major
    return minor >= floor_minor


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
    perm_manifest: str | None = None,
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
    `perm_manifest` is the serialized compile-time permission policy (issue
    #1686 layer 1, one `key=value` rule per line). When it is non-empty a
    generated unit defining the strong `ps_perm_manifest_blob` joins the
    compile loop, so the link picks it over the runtime's weak default; with
    no flags the unit is never written and the link is byte-identical to a
    compile without the feature.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    refuse_windows_host(target, driver)
    if driver == "zig":
        # `pip install ziglang` alone satisfies this: the wheel ships the zig
        # binary but only exposes `python-zig`, so pyscriptc installs a `zig`
        # PATH shim pointing at `python -m ziglang`. A stale shim (its venv
        # is gone) is not trusted and gets rebuilt or rejected here.
        from pyscriptc import zigshim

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
    # The runtime's zig units (the ps_*.zig ports) join the same per-unit
    # compile loop; each compiles through `zig build-obj` instead of the cc
    # driver - see the loop below. A zig unit has no `.c` twin: the port
    # replaces the C unit it carries.
    zig_sources: list[str] = sorted([str(path) for path in runtime.glob("ps_*.zig")])
    sources.extend(zig_sources)
    is_wasm = target is not None and target.startswith("wasm32")
    # wasm32-wasi-p2: the same p1 core module, wrapped into a WASI 0.2
    # component by wasm-tools after the link. The core build is identical
    # to wasm32-wasi-musl; only the wrapper step differs.
    is_wasi_p2: bool = is_wasm and (target or "").endswith("wasi-p2")
    if is_wasi_p2:
        target = (target or "").replace("wasi-p2", "wasi-musl")
    is_wasm = is_wasm and not is_wasi_p2
    # The wasm lane compiles with the pinned wasi-sdk clang (issue #1765):
    # zig only bundles a preview1 wasi-libc, so the wasm targets need
    # wasi-sdk's sysroot regardless, and once it is there zig contributes
    # nothing to the lane. The clang configuration file inside the sdk tree
    # points at the sysroot, so the compile and the link need only the
    # target triple. `PYSC_WASM_DRIVER=zig` keeps the legacy lane as an
    # escape hatch during the transition.
    wasi_lane = (is_wasm or is_wasi_p2) and tget(os.environ, "PYSC_WASM_DRIVER", "wasi-sdk") != "zig"
    if wasi_lane:
        from pyscriptc import wasisdk

        cc = wasisdk.clang()
        # The modern triples pass straight through: `wasm32-wasip2/3` link
        # through the sdk's wasm-component-ld into a component directly.
        # The legacy zig-style names (wasm32-wasi, wasm32-wasi-musl) compile
        # as the preview1 core module they always were.
        modern = (target or "").startswith("wasm32-wasip")
        target_flags = ["-target", target if modern else "wasm32-wasip1"]
    else:
        target_flags = ["-target", target] if target is not None else []
    # wasm32-wasi: try/except lowers to setjmp/longjmp, which wasi-libc builds
    # from wasm exception handling. The flags unlock the sjlj lowering and the
    # exception-handling target feature; the vendored rt_wasm.c below supplies
    # the setjmp runtime zig ships as source but never builds.
    # TODO(zig-0.18): drop -D__wasm_exception_handling__ and the target-feature
    # pair if zig 0.18 (LLVM 23) defaults them; keep the -mllvm pair only as
    # long as zig still needs it.
    wasm_flags: list[str] = WASM_COMPILE_FLAGS if (is_wasm or is_wasi_p2) else []
    if (is_wasm or is_wasi_p2) and output.suffix != ".wasm":
        output = output.with_suffix(".wasm")
    san_flags = sanitize_flags(sanitize)
    section_flags: list[str] = ["-ffunction-sections"]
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
    # libbz2 and liblzma join the link one capability probe each: the
    # header compiles through the same cc and triple or the mode degrades
    # to the runtime raise, the way the wasm and Windows targets behave
    # by construction. zlib keeps the archive-era contract (present on
    # every supported build host, since #1241 shipped without a probe).
    bz2_ok = bool(zlib_flags) and cc_has_header(cc, "bzlib.h", target)
    lzma_ok = bool(zlib_flags) and cc_has_header(cc, "lzma.h", target)
    if bz2_ok:
        zlib_flags = [*zlib_flags, "-lbz2"]
    if lzma_ok:
        zlib_flags = [*zlib_flags, "-llzma"]
    zlib_defines: list[str] = []
    if zlib_flags:
        zlib_defines.append(f"-D{PS_HAVE_ZLIB_DEFINE}")
    if bz2_ok:
        zlib_defines.append("-DPSC_HAVE_BZ2")
    if lzma_ok:
        zlib_defines.append("-DPSC_HAVE_LZMA")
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
    host_python_version: str | None = None
    if thas(text, "ps_island_"):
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
            from pyscriptc import embed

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
            if engine_pack is None:
                from pyscriptc import embed

                embed_mode = embed.resolve_mode(embed_mode)
            if embed_mode == "bundle":
                bundle_platform = embed.host_platform()
                if target is not None and not _bundle_target_matches_linux_x86_64(
                    target, LINUX_X86_64_BUNDLE_GLIBC_FLOOR, bundle_platform
                ):
                    raise IRError(
                        "--embed-python=bundle target support is currently limited to x86_64-linux-gnu[.X.Y] "
                        "at or above the runtime lock's glibc floor on a linux-x86_64 host because the pinned "
                        "runtime pack is platform-specific"
                    )
                pack = embed.lock_pack()
                pack_directory = embed.ensure_pack(pack)
                embed_version = embed.python_version()
                link_parts: tuple[str, list[str]] = embed.link_flags(pack_directory, embed_version)
                include, embed_flags = link_parts
                target_flags.extend(["-I", include])
                tail = embed_flags + tail
            else:
                if target is not None:
                    raise IRError(
                        "island host embedding links the host CPython; "
                        "cross-compiling it needs a cross-built libpython (explain-only)"
                    )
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
                host_python_version = version
                if sys.platform == "win32":
                    import json

                    home = sys.base_exec_prefix or sys.exec_prefix
                    target_flags.append("-DPS_PYTHON_HOME=" + json.dumps(str(Path(home).resolve())))
                tail = [f"-L{libdir}", f"-lpython{version}", f"-Wl,-rpath,{libdir}"] + tail
    else:
        sources = [source for source in sources if not source.endswith("ps_island.c")]
    if is_wasm or is_wasi_p2:
        refuse_wasm_runtime_surface(text, target)
        sources = [source for source in sources if not source.endswith(WASM_RUNTIME_EXCLUDED_SOURCES)]
        sources.append(str(runtime / "wasm" / "rt_wasm.c"))
    # The compile-time permission manifest (issue #1686 layer 1) joins the
    # link as a generated unit: the strong `ps_perm_manifest_blob` it defines
    # overrides the runtime's weak default, the same shape as the TLS backend
    # override in ps_http.c. Every byte escapes as \\xNN so the blob survives
    # any content, and the file lives beside the output the way the `.ll`
    # intermediate already does.
    perm_unit: Path | None = None
    if perm_manifest:
        escaped = "".join(f"\\x{byte:02x}" for byte in perm_manifest.encode("utf-8"))
        perm_unit = output.with_name(f"{output.name}.psperm.gen.c")
        perm_unit.write_text(
            "/* generated by pyscriptc: the compile-time permission manifest\n"
            "   (issue #1686). Edits here do nothing - the build rewrites it. */\n"
            "#include <stdint.h>\n"
            "const char *ps_perm_manifest_blob(int64_t *out_len) {\n"
            f'    static const char blob[] = "{escaped}";\n'
            "    *out_len = (int64_t)(sizeof blob) - 1;\n"
            "    return blob;\n"
            "}\n",
            encoding="utf-8",
        )
        compile_units = [*(compile_units or []), perm_unit]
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
    from pyscriptc import rtcache

    use_cache = rtcache.prepare()
    ll_obj = output.with_name(f"{output.name}.{llvm_path.stem}.o")
    ll_kind: list[str] = ["-x", "ir"] if (driver == "clang" or wasi_lane) else []
    ll_argv = (
        cc.split()
        + ["-O2"]
        + pic_flags
        + wasm_flags
        + dbg_flags
        + san_flags
        + section_flags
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
    ffi_framework_search_flags = _framework_search_flags(link_flags)
    # The manifest units carry the manifest's own include dirs; the runtime
    # units keep the flags they always had, so a manifest-free build compiles
    # the runtime exactly as it did before the FFI gate.
    # `-ffp-contract=off` pins strict IEEE evaluation in the C units
    # (issue #2104): clang's default `fp-contract=on` fuses mul+add pairs
    # into FMAs on hosts that have them, and the fused rounding differs
    # from the oracle's by an ulp — the gamma family of ps_rt.c printed
    # 1.329340388179137 for gamma(2.5) where CPython prints
    # 1.3293403881791372. Byte-exactness is the contract, so contraction
    # stays off even though the fused form is faster.
    fp_flags: list[str] = ["-ffp-contract=off"]
    # The runtime's zig units compile through `zig build-obj` whatever the
    # cc driver is: no C compiler parses zig source, and the objects are
    # plain target objects any linker takes. zig carries no fp contraction
    # (strict IEEE by construction), so the contract the C units pin with
    # -ffp-contract=off is the zig default. Sanitizer builds compile the
    # zig units unsanitized - zig neither accepts -fsanitize nor ships a
    # sanitizer runtime; the ported units' bounds/overflow checking posture
    # is documented in the zig-port spike PR.
    zig_unit_bin: str | None = None
    if zig_sources:
        from pyscriptc import zigshim

        zigshim.ensure_on_path()
        zig_unit_bin = zigshim.resolve_zig()
        if zig_unit_bin is None:
            raise IRError(
                "the pyscriptc runtime carries zig units (ps_*.zig), so a zig toolchain is "
                "required even under --driver clang: `pip install ziglang` or a system zig "
                "(packaging/TOOLCHAIN.md). The objects zig produces link through the cc driver unchanged."
            )
    for source in sources:
        src = Path(source)
        is_zig_unit = source.endswith(".zig")
        unit_cc = cc.split()
        if is_zig_unit:
            # zig does not know the wasip2/p3 triples the wasi-sdk lane
            # uses; the units only reference libc externs, so they compile
            # for the preview1 core target every wasm lane shares.
            if is_wasm or is_wasi_p2:
                # -fsingle-threaded: the wasm lanes are single-threaded, and
                # zig's default threaded model compiles the units expecting
                # the thread-context globals (__stack_pointer as an import,
                # the thread-local machinery) that wasm-component-ld's
                # cooperative threading rejects outright.
                zig_target_flags = ["-target", "wasm32-wasi", "-fsingle-threaded"]
            else:
                zig_target_flags = ["-target", target] if target is not None else []
            # -fno-stack-check: ReleaseSafe's stack probing references
            # __zig_probe_stack, which only zig's own compiler-rt provides -
            # zig cc links it implicitly, so the objects link fine under the
            # zig driver, but the sanitizer lanes link through clang (zig
            # neither accepts -fsanitize nor ships the runtimes) and the
            # probe symbol is undefined there. The C units probe nothing
            # either, so the drop is posture-neutral.
            # -mcpu=baseline: a host compile with no -target detects the
            # build machine's cpu, and compiler-rt's memset reaches the
            # AVX-512 shapes - the binary then SIGILLs on anything older
            # than the build host, and valgrind cannot even lift the EVEX
            # encodings (the memcheck lane dies inside memset). Baseline is
            # the honest contract for a runtime object: the C units already
            # behave this way because their memset is glibc's ifunc.
            # -fstrip: zig emits full DWARF into every object by default, and
            # it is verbose enough to dominate the whole link - measured in
            # the shipped prebuilt objects (ps_rt.o 44% debug, ps_email.o 71%)
            # and in the final binaries (a native executable was 82% DWARF,
            # wasip1 89%). Unless the user asked for --debug-info the sections
            # are dead weight in every output on every target. Linking is
            # unaffected: the linker reads the symbol table, which -fstrip
            # keeps in object files.
            zig_strip: list[str] = [] if debug_info else ["-fstrip"]
            zig_flags: list[str] = (
                ["-O", "ReleaseSafe", "-lc", "-fno-stack-check", "-mcpu=baseline"]
                + zig_strip
                + pic_flags
                + zig_target_flags
            )
            unit_cc = [zig_unit_bin or "zig", "build-obj"]
        else:
            # Host x86_64 runtime units pin x86_64_v2: a no-pin zig cc compile
            # detects the build machine, and clang's vectorizer then reaches
            # the AVX-512 shapes - mask-register VEX encodings valgrind cannot
            # lift (the memcheck lane died inside ps_str_scan) and instructions
            # that SIGILL anything older than the build host. v2 is the
            # Nehalem-class floor: SSE4.2 without any AVX, safe under every
            # valgrind. Cross compiles carry their target cpu already.
            unit_mcpu: list[str] = []
            if target is None:
                import platform as _platform

                if _platform.machine() in ("x86_64", "AMD64"):
                    zig_spelling = cc == "zig cc"
                    unit_mcpu = ["-mcpu=x86_64_v2"] if zig_spelling else ["-march=x86-64-v2"]
            flags_c: list[str] = (
                ["-O2"]
                + fp_flags
                + unit_mcpu
                + pic_flags
                + wasm_flags
                + san_flags
                + section_flags
                + defines
                + target_flags
            )
        extra_dirs: list[Path] = []
        if source in ffi_sources:
            flags_c.extend(ffi_include_flags)
            flags_c.extend(ffi_framework_search_flags)
            extra_dirs = [runtime] + (include_dirs or no_units)
        if is_zig_unit:
            flags = zig_flags
        else:
            flags = flags_c
        if use_cache:
            final = rtcache.object_path(src, runtime, unit_cc, flags, extra_dirs)
            if final.exists():
                objects.append(final)
                hits += 1
                continue
            prebuilt = rtcache.prebuilt_for(src, runtime, unit_cc, flags, extra_dirs)
            if prebuilt is not None:
                # The prebuilt tier (issue #2291): the object is immutable
                # content keyed identically to the cache, so the link line
                # reads it straight out of the package - nothing copies.
                objects.append(prebuilt)
                hits += 1
                continue
            objects.append(final)
            tmp = rtcache.temp_for(final)
            if is_zig_unit:
                jobs.append(([*unit_cc, source, *flags, f"-femit-bin={tmp}"], final))
            else:
                jobs.append((_cc_argv(cc) + flags + ["-c", source, "-o", str(tmp)], final))
        else:
            obj = output.with_name(f"{output.name}.{src.stem}.o")
            objects.append(obj)
            if is_zig_unit:
                jobs.append(([*unit_cc, source, *flags, f"-femit-bin={obj}"], None))
            else:
                jobs.append((_cc_argv(cc) + flags + ["-c", source, "-o", str(obj)], None))
    if record is not None:
        state = f"on dir={rtcache.cache_dir()}" if use_cache else "off"
        record.append(["#", f"rtcache {state} hit={hits} miss={len(jobs) - 1}"])
        for job_argv, _job_final in jobs:
            record.append([str(arg) for arg in job_argv])
    cc_started = time.perf_counter()
    proc: subprocess.CompletedProcess | None = rtcache.run_jobs(jobs)
    if timings is not None:
        tset(timings, "cc_compile", round((time.perf_counter() - cc_started) * 1000.0, 3))
    ok: bool = proc is None
    if ok:
        # no -O on the link line: it is a compile flag and zig's Mach-O
        # driver crashes on it (0.16.0)
        link_cc = ("zig cc" if link_driver == "zig" else link_driver) if link_driver else cc
        link_mode: list[str] = ["-shared"] if shared else []
        # compiler-rt (memset and friends) builds at link time with the
        # invocation's cpu target: a host zig cc link with no -mcpu detects
        # the build machine, and on AVX-512 hardware the memset shapes go
        # EVEX - the binary SIGILLs on anything older than the build host,
        # and valgrind cannot lift the encodings at all (the memcheck lane
        # dies inside memset). The program object is already compiled by
        # this point, so the pin costs user codegen nothing; cross compiles
        # carry their target cpu through target_flags instead.
        mcpu_link: list[str] = ["-mcpu=baseline"] if link_cc == "zig cc" and target is None else []
        # Sanitizer executables link non-PIE on linux: ASan's x86_64
        # size-class allocator mmaps its ~4 TiB region MAP_FIXED at startup,
        # and when ASLR happens to place a PIE base inside [0x600000000000,
        # 0x640000000000) the mmap zeroes the running binary's own code pages
        # mid-init - the intermittent pre-main segfault the sanitizer CI
        # lanes flaked on. Non-PIE pins the base at 0x400000, permanently
        # outside every fixed region ASan reserves, at zero runtime cost.
        pie_flags: list[str] = []
        if (
            san_flags
            and not shared
            and (
                target is None
                or target.startswith(("x86_64-linux", "aarch64-linux", "x86_64-unknown-linux", "aarch64-unknown-linux"))
            )
        ):
            pie_flags = ["-no-pie"]
        # Distribution weight (#2464): unless --debug-info asked for the
        # metadata, strip DWARF at the link. The runtime's zig objects carry
        # it by default and it dominates every output - measured 82% of a
        # native ELF, 89% of a wasip1 module, with byte-exact behavior after
        # the strip. --strip-debug keeps the symbol table (crash backtraces
        # stay readable); the measured difference to --strip-all is under
        # 200 KB on a multi-MB binary. Darwin needs nothing: its linker
        # externalizes DWARF into the dSYM bundle either way. Other targets
        # (windows COFF) keep their current behavior pending measurement.
        strip_link: list[str] = []
        if not debug_info:
            target_s = target or ""
            linuxish = (target is None and sys.platform.startswith("linux")) or "linux" in target_s
            if is_wasm or is_wasi_p2 or linuxish:
                strip_link = ["-Wl,--strip-debug"]
        argv: list[Any] = [
            *_cc_argv(link_cc),
            *link_mode,
            *mcpu_link,
            *pie_flags,
            *strip_link,
            gc_sections_link_flag(target),
            *objects,
            *ffi_archives,
            *target_flags,
            *(link_flags or []),
            *tail,
        ]
        if record is not None:
            record.append([str(arg) for arg in argv])
        link_started = time.perf_counter()
        proc = subprocess.run(argv, capture_output=True, text=True, env=rtcache.tool_env())
        if timings is not None:
            tset(timings, "cc_link", round((time.perf_counter() - link_started) * 1000.0, 3))
    if proc is not None and proc.returncode != 0:
        detail: str = str((proc.stderr or proc.stdout).strip())
        raise IRError(f"{cc} failed to assemble LLVM IR: {detail}")
    if host_python_version is not None:
        _stage_windows_libpython(output, host_python_version)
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
    proc = subprocess.run(argv, capture_output=True, text=True, env=rtcache.tool_env())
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


def _stage_windows_libpython(output: Path, version: str, base_prefix: str | None = None) -> list[Path]:
    """Copy the exact host Python DLLs beside a Windows island executable.

    Static imports resolve before the program can repair the DLL search path.
    Windows machines commonly carry another architecture's `pythonXY.dll` on
    PATH (the windows-11-arm runner has AWS CLI's x86_64 Python), so relying
    on the loader search order can turn a correct arm64 link into
    `STATUS_INVALID_IMAGE_FORMAT`. The executable directory is searched first,
    so staging the exact DLLs there makes the host link deterministic. The
    stdlib still comes from the host installation; this is not a bundle.
    """
    if sys.platform != "win32":
        return []
    root = Path(base_prefix or sys.base_exec_prefix or sys.exec_prefix)
    copied: list[Path] = []
    for name in (f"python{version}.dll", "python3.dll"):
        source = root / name
        target = output.parent / name
        if not source.exists() or source.resolve() == target.resolve():
            continue
        if target.exists():
            if target.read_bytes() == source.read_bytes():
                continue
            raise IRError(f"{target} already exists and is not the exact interpreter library being linked")
        shutil.copy2(source, target)
        copied.append(target)
    return copied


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
    proc = subprocess.run(argv, capture_output=True, text=True, env=rtcache.tool_env())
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
    refuse_windows_host(target, driver)
    if driver == "zig":
        from pyscriptc import zigshim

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
    proc = subprocess.run(argv, capture_output=True, text=True, env=rtcache.tool_env())
    if timings is not None:
        tset(timings, "cc_compile", round((time.perf_counter() - started) * 1000.0, 3))
    if proc.returncode != 0:
        raise IRError(f"{cc} failed to emit {kind}: {(proc.stderr or proc.stdout).strip()}")
