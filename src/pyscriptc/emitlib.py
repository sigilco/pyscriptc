"""The static-library build: toolchain, objects, archive, header, module map.

`link_binary` turns emitted LLVM plus the C runtime into a program. This
module stops one step earlier and ships the same objects as a static archive:

- every unit (the module's `.ll` and each runtime `.c`) compiles to an object
  through the same `rtcache` path the binary build uses, with the visibility
  flags on the line, so the archive hides what an app should not see;
- the objects are archived with `libtool -static` (Apple) or `llvm-ar`
  (Android), giving `libpyscriptc.a`;
- `pyscriptc.h` declares the C entry points, and `module.modulemap` lets
  Swift import the header as a clang module.

The mobile driver is clang, never zig: zig bundles libc for its desktop
targets but neither bionic nor the Apple SDKs. The iOS sysroots come from
`xcrun --show-sdk-path`; the Android sysroot comes from the NDK the user
points at (`PYSC_ANDROID_NDK`). The spike questions that remain (bionic
coverage, `zig cc` with an NDK sysroot) are tracked in #353/#354; the shape
here does not depend on their answers.

There is no constructor-dependent initialization: an archive member whose
only contribution is an initializer is dropped by ld64 when nothing pulls it
in, so `pyscriptc_init()` (runtime, C) and `pyscriptc_main()` (module, LLVM)
are the explicit, documented entry points.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from pyscriptc import rtcache
from pyscriptc.emit.llvm._driver import runtime_dir, sanitize_flags
from pyscriptc.errors import IRError
from pyscriptc.mobile import ANDROID_API_DEFAULT, MobileTarget, excluded_sources
from pyscriptc.tacc import tget, tset

# The archive name and the header name are the surface an app links against.
LIB_NAME = "libpyscriptc.a"
HEADER_NAME = "pyscriptc.h"
MODULEMAP_NAME = "module.modulemap"


@dataclass(frozen=True)
class MobileToolchain:
    """The cc invocation and the archive tool one mobile target needs."""

    # The compiler: an argv prefix ("clang", or the NDK clang path).
    cc: tuple[str, ...]
    # Flags every compile carries: the target triple and the sysroot.
    target_flags: tuple[str, ...]
    # The archiver: `libtool -static` (the archive path follows -o) or
    # `llvm-ar rcs` (the archive path is the first operand).
    archive: tuple[str, ...]
    archive_output_style: str  # "o" or "positional"


def _xcrun_sdk(sdk: str) -> str:
    """The path of one Xcode SDK, or an IRError naming the missing piece."""
    proc = subprocess.run(["xcrun", "--sdk", sdk, "--show-sdk-path"], capture_output=True, text=True)
    path = proc.stdout.strip()
    if proc.returncode != 0 or not path:
        raise IRError(
            f"the {sdk} SDK was not found (xcrun --sdk {sdk} --show-sdk-path failed); "
            "install Xcode and run xcode-select -s on it"
        )
    return path


def _ndk_sysroot() -> tuple[Path, tuple[str, ...], Path]:
    """The NDK sysroot, the clang prefix that targets it and the tool bin dir.

    `PYSC_ANDROID_NDK` names the NDK root (`.../ndk/26.1.10909125`). The
    unified sysroot is `toolchains/llvm/prebuilt/<host-tag>/sysroot` and the
    driver is the clang in the same prebuilt tree. The bin directory comes
    back too: the archive tool is the NDK's own `llvm-ar`, which is not on
    PATH.
    """
    root = tget(os.environ, "PYSC_ANDROID_NDK", "").strip()
    if not root:
        raise IRError(
            "--emit lib for aarch64-linux-android needs the Android NDK: set "
            "PYSC_ANDROID_NDK to the NDK root (the directory with "
            "toolchains/llvm/prebuilt). zig cc does not bundle bionic, so the "
            "Android objects always compile through the NDK clang."
        )
    _android_api()
    ndk = Path(root)
    host_tag = "darwin-x86_64" if os.uname().sysname == "Darwin" else "linux-x86_64"
    prebuilt = ndk / "toolchains" / "llvm" / "prebuilt" / host_tag
    sysroot = prebuilt / "sysroot"
    clang = prebuilt / "bin" / "clang"
    if not sysroot.is_dir() or not clang.is_file():
        raise IRError(
            f"PYSC_ANDROID_NDK={root} has no NDK clang/sysroot at {prebuilt}; "
            "point it at the NDK root (the directory that contains "
            "toolchains/llvm/prebuilt)"
        )
    return sysroot, (str(clang),), prebuilt / "bin"


def _android_api() -> int:
    """The Android API level the sysroot targets; 24 unless PYSC_ANDROID_API says otherwise."""
    raw = tget(os.environ, "PYSC_ANDROID_API", "").strip()
    if not raw:
        return ANDROID_API_DEFAULT
    try:
        api = int(raw)
    except ValueError as exc:
        raise IRError(f"PYSC_ANDROID_API must be an int, got {raw!r}") from exc
    if api < 21:
        raise IRError(f"PYSC_ANDROID_API={api} is below the 64-bit floor (21)")
    return api


def toolchain_for(target: MobileTarget) -> MobileToolchain:
    """The toolchain one mobile target compiles with.

    Apple targets compile through the host clang with the Xcode SDK sysroot
    (`xcrun`); the device and the simulator are separate SDKs, so the target
    record decides which one is read. The Android target compiles through the
    NDK clang with the unified sysroot, at the API level `PYSC_ANDROID_API`
    names (24 by default).
    """
    if target.family == "ios":
        sdk_name = "iphonesimulator" if target.cc_target.endswith("-simulator") else "iphoneos"
        sysroot = _xcrun_sdk(sdk_name)
        return MobileToolchain(
            cc=("clang",),
            target_flags=("-target", target.cc_target, "-isysroot", sysroot),
            archive=("libtool", "-static"),
            archive_output_style="o",
        )
    sysroot, cc, bindir = _ndk_sysroot()
    api = _android_api()
    ar = bindir / "llvm-ar"
    if not ar.is_file():
        raise IRError(
            f"the NDK toolchain at {bindir} has no llvm-ar; a static library needs an archiver to pack the objects"
        )
    return MobileToolchain(
        cc=cc,
        target_flags=(
            f"--target={target.cc_target}{api}",
            f"--sysroot={sysroot}",
        ),
        archive=(str(ar), "rcs"),
        archive_output_style="positional",
    )


def desktop_toolchain(target: str | None, driver: str) -> MobileToolchain:
    """The toolchain a desktop `--emit lib` compiles with.

    The driver is the same one the binary link would use: `zig cc` by
    default (the project's desktop driver, the only one that cross-compiles
    and the only cc Windows carries), or the explicit `--driver` cc. The
    archiver follows the driver: `zig ar` is the llvm-ar zig bundles, so a
    zig-driven build needs no second toolchain anywhere, Windows included;
    a cc-driven build uses the system `ar`. Both take the llvm-ar positional
    form (`ar rcs archive objects...`).
    """

    target_flags: tuple[str, ...] = ("-target", target) if target else ()
    if driver == "zig":
        return MobileToolchain(
            cc=("zig", "cc"),
            target_flags=target_flags,
            archive=("zig", "ar", "rcs"),
            archive_output_style="positional",
        )
    return MobileToolchain(
        cc=(driver,),
        target_flags=target_flags,
        archive=("ar", "rcs"),
        archive_output_style="positional",
    )


def library_flags(sanitize: list[str] | None = None) -> list[str]:
    """The cc flags every mobile object carries: optimization and visibility.

    `-fvisibility=hidden` keeps every symbol out of the export table unless
    its definition marks it visible, which is what makes the archive linkable
    into an app without leaking the whole runtime namespace. It has to happen
    at compile time: a consumer cannot hide symbols in a finished archive.
    """
    # `-ffp-contract=off` is the same strict-IEEE pin the desktop driver
    # carries (emit/llvm/_driver.py): contraction would re-round float
    # arithmetic away from the oracle by ulps.
    return ["-O2", "-ffp-contract=off", "-fvisibility=hidden", *sanitize_flags(sanitize)]


def desktop_runtime_sources(include_island: bool) -> list[Path]:
    """The runtime `.c` files a desktop library compiles: the same set the
    binary link uses, sorted. `ps_island.c` joins only when the module
    references the island; the consumer of an island-carrying archive links
    libpython themselves (the archive cannot run the linker). Static
    archives drop unreferenced members, so the full set costs nothing when
    a surface goes unused.
    """

    runtime = runtime_dir()
    out = sorted(runtime.glob("*.c"))
    if not include_island:
        out = [path for path in out if path.name != "ps_island.c"]
    return out


def runtime_sources(target: MobileTarget) -> list[Path]:
    """The runtime `.c` files a mobile build compiles, sorted, minus the excluded.

    `ps_island.c` is excluded like every non-island build (it embeds the host
    CPython); `ps_sub.c` and `ps_osfd.c` are excluded because a mobile target
    has no fork/exec or raw-descriptor surface.
    """
    runtime = runtime_dir()
    excluded = set(excluded_sources(runtime))
    return sorted(path for path in runtime.glob("*.c") if path not in excluded and path.name != "ps_island.c")


def build_library(
    llvm_path: Path,
    output: Path,
    target: MobileTarget | None,
    driver: str = "clang",
    sanitize: list[str] | None = None,
    record: list[list[str]] | None = None,
    timings: dict[str, float] | None = None,
    debug_info: bool = False,
    use_cache: bool | None = None,
    toolchain: MobileToolchain | None = None,
    extra_units: list[Path] | None = None,
    export_block: str = "",
    version: str = "",
    desktop: bool = False,
    include_island: bool = False,
    desktop_target: str | None = None,
) -> dict[str, Path]:
    """Compile `.ll` plus the runtime into `output` (a directory) of artifacts.

    Writes `libpyscriptc.a`, `pyscriptc.h` and `module.modulemap` into
    `output` and returns their paths. The runtime objects go through
    `rtcache`, keyed on the same inputs the binary build uses plus the
    library's visibility flags, so a stale cached object cannot mis-link a
    mobile build. `use_cache=False` forces a rebuild (tests and debugging).
    """
    if driver == "zig" and not desktop:
        raise IRError(
            "--emit lib for a mobile target compiles through clang with an explicit sysroot "
            "(Xcode SDK or NDK); zig bundles neither bionic nor the Apple SDKs"
        )
    output.mkdir(parents=True, exist_ok=True)
    archive = output / LIB_NAME
    header = output / HEADER_NAME
    modulemap = output / MODULEMAP_NAME
    if toolchain is not None:
        chain = toolchain
    elif desktop:
        chain = desktop_toolchain(desktop_target, driver)
    else:
        chain = toolchain_for(target)
    flags = [*chain.target_flags, *library_flags(sanitize)]
    if include_island:
        # ps_island.c embeds CPython: the object needs the host headers,
        # the same include the binary island link adds (sysconfig). The
        # consumer links libpython itself; the archive cannot carry it.
        import sysconfig

        include = sysconfig.get_path("include")
        if include is None or not Path(include).is_dir():
            raise IRError(
                "an island-carrying library needs the CPython headers "
                f"({include or 'include'}); this interpreter has no usable header directory"
            )
        flags = [*flags, "-I", include]
    dbg_flags = ["-g"] if debug_info else []
    cc_argv = [*chain.cc, *flags, *dbg_flags]

    jobs: list[tuple[list[str], Path | None]] = []
    objects: list[Path] = []
    ll_obj = output / f"{llvm_path.stem}.o"
    # clang needs the IR kind spelled out; zig cc recognizes the .ll
    # extension on its own and refuses `-x ir` outright.
    ll_kind = ["-x", "ir"] if chain.cc[0] != "zig" else []
    jobs.append(([*cc_argv, *ll_kind, "-c", str(llvm_path), "-o", str(ll_obj)], None))
    objects.append(ll_obj)

    # Generated companion units (the typed-export exception-guard shim of the
    # rung-B seam, #2368): C input compiled like the runtime sources, but too
    # fresh for the cache - the text depends on the module, not the compiler.
    rt_include = ["-I", str(runtime_dir())]
    for unit in extra_units or []:
        unit_obj = output / f"{unit.stem}.o"
        # Generated shims include the runtime headers (ps_rt.h, ps_rc.h).
        jobs.append(([*cc_argv, *rt_include, "-c", str(unit), "-o", str(unit_obj)], None))
        objects.append(unit_obj)

    if use_cache is None:
        use_cache = rtcache.prepare()
    runtime = runtime_dir()
    hits = 0
    sources = desktop_runtime_sources(include_island) if desktop else runtime_sources(target)
    for source in sources:
        if use_cache:
            final = rtcache.object_path(source, runtime, chain.cc, cc_argv)
            if final.exists():
                objects.append(final)
                hits += 1
                continue
            prebuilt = rtcache.prebuilt_for(source, runtime, chain.cc, cc_argv)
            if prebuilt is not None:
                objects.append(prebuilt)
                hits += 1
                continue
            objects.append(final)
            tmp = rtcache.temp_for(final)
            jobs.append(([*cc_argv, "-c", str(source), "-o", str(tmp)], final))
        else:
            obj = output / f"{source.stem}.o"
            objects.append(obj)
            jobs.append(([*cc_argv, "-c", str(source), "-o", str(obj)], None))
    # The ported runtime units (ps_*.zig): no C compiler parses zig source,
    # so they compile through `zig build-obj` at the target's zig triple, the
    # same recipe the desktop driver uses. Compile-only needs no sysroot -
    # the objects reference libc externs the consumer's Xcode or NDK link
    # resolves, so the Apple SDKs and bionic stay the link's business the
    # same way they are for the C objects.
    zig_sources = sorted(runtime.glob("ps_*.zig"))
    if zig_sources:
        from pyscriptc import zigshim

        zigshim.ensure_on_path()
        zig_bin = zigshim.resolve_zig()
        if zig_bin is None:
            raise IRError(
                "the pyscriptc runtime carries zig units (ps_*.zig), so a zig toolchain is "
                "required for --emit lib: `pip install ziglang` or a system zig (packaging/TOOLCHAIN.md)."
            )
        if desktop:
            # A desktop triple is a zig triple already (the same strings the
            # binary lane's `-target` takes); the host build drops the flag.
            ztriple = desktop_target or ""
        else:
            ztriple = "aarch64-linux-android"
            if target.family == "ios":
                ztriple = "aarch64-ios-simulator" if target.cc_target.endswith("-simulator") else "aarch64-ios"
        zflags = ["-O", "ReleaseSafe", "-lc", "-fno-stack-check", *(["-target", ztriple] if ztriple else [])]
        zig_cc = [zig_bin, "build-obj"]
        for source in zig_sources:
            if use_cache:
                final = rtcache.object_path(source, runtime, zig_cc, zflags)
                if final.exists():
                    objects.append(final)
                    hits += 1
                    continue
                objects.append(final)
                tmp = rtcache.temp_for(final)
                jobs.append(([*zig_cc, str(source), *zflags, f"-femit-bin={tmp}"], final))
            else:
                obj = output / f"{source.stem}.o"
                objects.append(obj)
                jobs.append(([*zig_cc, str(source), *zflags, f"-femit-bin={obj}"], None))
    if record is not None:
        state = f"on dir={rtcache.cache_dir()}" if use_cache else "off"
        record.append(["#", f"rtcache {state} hit={hits} miss={len(jobs) - 1}"])
        record.extend([str(arg) for arg in argv] for argv, _ in jobs)
    cc_started = time.perf_counter()
    proc = rtcache.run_jobs(jobs)
    if timings is not None:
        tset(timings, "cc_compile", round((time.perf_counter() - cc_started) * 1000.0, 3))
    if proc is not None and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise IRError(f"{chain.cc[0]} failed to build a library object: {detail}")

    if chain.archive_output_style == "o":
        argv = [*chain.archive, "-o", str(archive), *[str(obj) for obj in objects]]
    else:
        argv = [*chain.archive, str(archive), *[str(obj) for obj in objects]]
    if record is not None:
        record.append([str(arg) for arg in argv])
    arch_started = time.perf_counter()
    proc = subprocess.run(argv, capture_output=True, text=True)
    if timings is not None:
        tset(timings, "archive", round((time.perf_counter() - arch_started) * 1000.0, 3))
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise IRError(f"archiving the mobile library failed: {detail}")

    header.write_text(render_header(export_block, version))
    modulemap.write_text(render_modulemap())
    return {"archive": archive, "header": header, "modulemap": modulemap}


def render_header(export_block: str = "", version: str = "") -> str:
    """The `pyscriptc.h` a consumer of the archive includes.

    The header is generated, not vendored, so it always matches the compiler
    that wrote the archive beside it. `pyscriptc_init` is the runtime entry
    the archive carries; `pyscriptc_main` is the module entry the emitted
    code defines (it calls `pyscriptc_init` first). When the module exports
    typed functions they follow in the rung-B seam's shape (#2368): one
    prototype shape, one ownership contract, both consumers. Everything else
    in the archive is hidden. The version macros pin the consumer to the
    exact compiler release: the ABI is unstable inside the 0.x line and
    versioned per release, so archive and consumer rebuild together.
    """
    base = """/* Generated by pyscriptc. The archive beside this header is a static
   library: call pyscriptc_main() to run the module's entry (it initializes
   the runtime first), then call the exported functions rung B generates.
   Every other symbol is hidden. */
#ifndef PYSCRIPTC_H
#define PYSCRIPTC_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Runtime init: the per-process state the runtime needs before its first
   call (the argv list is empty in a library). Idempotent; pyscriptc_main
   calls it, so a host only calls it directly when it drives the runtime
   without the module entry. */
__attribute__((visibility("default"))) int pyscriptc_init(void);

/* The module entry: runtime init, the exception table, the module globals,
   then the module's own entry (a script body or the --call function).
   Returns 0 on success. */
__attribute__((visibility("default"))) int pyscriptc_main(void);
"""
    if version:
        parts = (version.split(".") + ["0", "0"])[:3]
        base = base.replace(
            "#define PYSCRIPTC_H\n",
            "#define PYSCRIPTC_H\n"
            "\n/* The compiler release that wrote the archive: the ABI is unstable\n"
            "   inside the 0.x line and versioned per release (#2368), so a consumer\n"
            "   pins these and rebuilds archive and consumer together. */\n"
            f"#define PYSCRIPTC_VERSION_MAJOR {parts[0]}\n"
            f"#define PYSCRIPTC_VERSION_MINOR {parts[1]}\n"
            f"#define PYSCRIPTC_VERSION_PATCH {parts[2]}\n"
            f'#define PYSCRIPTC_VERSION "{version}"\n',
            1,
        )
    if export_block:
        base += (
            "\n/* The typed exports of the module. Input buffers are copied into\n"
            "   runtime-owned immutable storage; result buffers are caller-owned\n"
            "   storage released with ps_bind_free. After a call that returned its\n"
            "   zero value, ps_bind_pending/name/message read the parked exception\n"
            "   and ps_bind_clear drops it. */\n"
            "typedef struct {\n"
            "    int64_t len;\n"
            "    char *data;\n"
            "    int64_t nchars;\n"
            "    int32_t flags;\n"
            "} ps_bind_str;\n\n"
            "int32_t ps_bind_pending(void);\n"
            "const char *ps_bind_name(void);\n"
            "const char *ps_bind_message(void);\n"
            "void ps_bind_clear(void);\n"
            "void ps_bind_free(void *ptr);\n\n" + export_block + "\n"
        )
    base += """
#ifdef __cplusplus
}
#endif

#endif /* PYSCRIPTC_H */
"""
    return base


def render_modulemap() -> str:
    """The clang module map that lets Swift `import pyscriptc`."""
    return f"""module pyscriptc {{
    header "{HEADER_NAME}"
    export *
}}
"""
