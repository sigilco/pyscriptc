# Toolchain contract for the release binary

The release binary is the compiler, not the toolchain. It lowers Python to textual LLVM IR and then shells out to a C compiler driver (`zig cc` preferred, `clang` fallback) to turn that IR plus the C runtime into a native executable. This file is the contract between the binary and the machine it runs on.

## What the user must have

| Requirement | Why | Minimum |
| --- | --- | --- |
| `zig` (preferred) or `clang` on `PATH` | `link_binary` in `src/pyscriptc/llvm.py` compiles `.ll` and runtime `*.c` objects and links the executable | Zig >= 0.16.0 and < 0.18.0, or Clang >= 15 |
| A C library with headers and `libm` | the runtime includes `stdio.h`, `math.h`, `dirent.h`, `dlfcn.h` and friends | Linux: glibc 2.34 or newer plus `libc6-dev` (or distro equivalent) |
| Nothing else | no Python install, no `pip` | none |

### Obtaining Zig

Zig is the preferred toolchain driver across all platforms (macOS, Linux, Windows), and is required for cross-compilation (`--target`).
It can be installed via:
- System package managers:
  - macOS: `brew install zig`
  - Windows: `winget install zig.zig`
  - Linux: distro packages (`apt install zig`, `pacman -S zig`, etc.) or official tarballs.
- The PyPI `ziglang` wheel: `pip install ziglang` installs the Zig toolchain but its console script is `python-zig`, not `zig`, so the compiler will not find it on PATH until you add the wheel's `zig` binary (inside `site-packages/ziglang/`) to PATH yourself, or symlink it. The upstream tracker is the place for a `zig` entry point request; treat `pip install ziglang` as a source of the binary, not as a PATH install.

Tested clangs: Apple clang 21.0.0 (Xcode, macOS arm64) and Debian trixie `clang` 19 (the dev container). Not tested on anything older.

### Wasm targets use the pinned wasi-sdk, not zig

A `--target` naming wasm (`wasm32-wasi-musl`, `wasm32-wasi-p2`, `wasm32-wasip1/2/3`) compiles and links with the wasi-sdk the compiler fetch-pins itself (version, per-platform sha256 and cache layout in `src/pyscriptc/wasisdk.py`): zig only ever bundles a preview1 wasi-libc, so the sysroot had to come from wasi-sdk regardless, and once it is there zig contributes nothing to the lane (issue [#1765](https://github.com/sigilco/pyscriptc/issues/1765)). The pinned clang is LLVM 23 in wasi-sdk 34. `wasm32-wasip2` and `wasm32-wasip3` link components directly through the sdk's `wasm-component-ld` — no `wasm-tools` wrapper step; the legacy `wasm32-wasi-p2` spelling still wraps with wasm-tools. `PYSC_WASM_DRIVER=zig` keeps the legacy zig lane as an escape hatch during the transition. Nothing in this section changes for native targets: zig stays the sysroot-and-link driver there.

### Why LLVM 15

The emitted IR uses opaque pointers (`ptr`, 98 call sites in `llvm.py`) and no typed `i8*` form. LLVM 15 made opaque pointers the default and 17 removed the typed ones, so 15 is the floor that parses the text. This is derived from the IR syntax, not from a run on an old clang. Treat 15 as an unverified floor and 19 as the verified one. `llvm.*.with.overflow` intrinsics and `_Thread_local` in the runtime are available well before that.

### Why glibc 2.34

`runtime/ps_mix.c` calls `dlopen`. glibc before 2.34 keeps it in `libdl`, and the link line has no `-ldl`. Alpine and musl are not a documented target.

## How the binary finds the compiler driver

The driver resolution order is:
1. Explicit `--driver` argument (`zig` or `clang`).
2. `PYSC_CC` environment variable (`zig` or `clang`).
3. If `--target` or `PYSC_TARGET` is set (or cross-compiling) -> `zig` (required for bundled sysroots).
4. If running on Windows (`win32`) -> `zig`.
5. If a sanitizer is requested (`--sanitize` or `PYSC_SANITIZE`) -> `clang`: `zig cc` compiles with `-fsanitize=` but has no linkable sanitizer runtime, so the link fails with `undefined symbol: ___asan_init`.
6. If a supported `zig` is found on `PATH` -> `zig`. A broken or out-of-range candidate is reported and skipped.
7. Fallback to `clang` on macOS/Linux if found on `PATH`.
8. If neither is found, fails up front with an actionable diagnostic pointing to `pyscriptc doctor` and installation options (`brew install zig`, `winget install zig`, `pip install ziglang` (see the note above), or `clang`).

Notes:
- Xcode command line tools on macOS put `clang` at `/usr/bin/clang`.
- `pip install ziglang` puts a `python-zig` console script on PATH, not `zig`; the real binary sits inside `site-packages/ziglang/` and needs a PATH entry or a symlink.
- `pyscriptc doctor` reports the detected clang and zig paths, versions, and current preferred driver, plus a `toolchain:` line that says whether a C toolchain resolves and, when it does not, the exact command that adds one to this install.

## Data files the binary must carry

The compiler reads these at run time, relative to its own package directory (`Path(__file__).parent / "runtime"`). Nuitka onefile unpacks them next to the compiled modules, so `build.sh` includes them as data files at the same relative path:

| Source | Target inside the binary | Used by |
| --- | --- | --- |
| `src/pyscriptc/runtime/*.c` (18 files) | `pyscriptc/runtime/` | globbed and compiled into every program |
| `src/pyscriptc/runtime/*.h` (`ps_rt.h`) | `pyscriptc/runtime/` | included by the C files |
| vendored typeshed stubs (`pyscriptc/_typeshed/**`) | `pyscriptc/_typeshed/` | the preflight needs the bundled stubs |
| pyrefly binary (`bin/pyrefly`) | `bin/` | bundled type checker preflight executable |

If a new file type appears in `runtime/`, extend both `--include-data-files` lines in `build.sh`. `pyproject.toml` has the same list under `[tool.setuptools.package-data]` and the two must agree.

## Preflight inside a onefile binary

The compiler bundles `pyrefly` as its default type-checker preflight under `bin/`. `packaging/entry.py` points `PYREFLY_BIN` at the bundled executable and `sys.executable` at the binary itself, avoiding external Python or mypy dependencies. Release binaries are built with `--nofollow-import-to=mypy` and do not bundle mypy.

## zig cc alternative

`zig cc` can replace `clang` for emitted user programs on macOS and Linux: it is a clang front end. pyscriptc accepts only the CI-verified range, zig >= 0.16.0 and < 0.18.0, because zig 0.14.1 is runnable but produces confusing undefined-symbol link failures (issue #1448). Verified on zig 0.16.0 with `-target x86_64-linux-gnu.2.39`, which also pins the exact glibc the output binary needs (`zig targets` lists valid versions). Two usage notes: pass `.ll` files by extension, `zig cc` does not accept clang's `-x ir` flag; and glibc pins need the matching loader at run time, same as any cross-built binary. `packaging/zig/smoke.sh` proves the non-mix and mix paths on every CI run.

On a native Windows host zig is not an alternative but the required driver: clang compiles against the MSVC/UCRT headers, which lack the POSIX surface the runtime uses, so the compile refuses with PS4305 under clang and drives `zig cc` against x86_64-windows-gnu instead — the lane the windows-2022 CI runners verify end-to-end (the parity battery compiles and runs natively, #1667/#1681). Not supported under zig cc: static musl targets for mix programs (static musl cannot `dlopen`, so `PYSCRIPTC_MIX_SO` is dead there), and a mix `.so` built against a different libc than the emitted binary. Also not in scope: compiling the compiler itself with zig (Nuitka-on-zig is experimental).

Release-note blurb, matching release.yml's draft-body style: "Emitted programs may also be compiled with a supported `zig cc` (0.16.0 or 0.17.x) instead of `clang`, on macOS and Linux. `zig cc -O2 prog.ll <runtime>/*.c -target x86_64-linux-gnu.2.39 -lm -o out` builds a binary pinned to glibc 2.39. On a native Windows host `zig cc` is the required driver and compiles x86_64-windows-gnu natively, verified end-to-end on windows-2022 in CI; Windows arm64 has no artifact yet. Static-musl mix programs and cross-libc mix .so files are not supported. The released compiler binary is still built with the native per-runner toolchains."

### Supported zig versions

| Range | Status | Evidence |
| --- | --- | --- |
| < 0.13 | unsupported | wraps clang < 18, below the LLVM 15 opaque-pointer floor |
| >= 0.13 and < 0.16 | unsupported at compile time | runnable, but 0.14.1 produced deterministic undefined-symbol link failures (issue #1448) |
| 0.16.0 | CI-verified floor | `zig cc emitted-IR smoke (0.16.0)` in `.github/workflows/ci.yml` |
| 0.17.x | CI-verified ceiling | `zig cc emitted-IR smoke (0.17.0)`, same job, one matrix leg per version |

The CI job runs `packaging/zig/smoke.sh` on every supported version (the tier-A cross matrix, the mix `dlopen` path and the host build), so the range is verified on more than one zig version. A new version enters the range by adding it to that matrix with its sha256 pinned from `https://ziglang.org/download/index.json`.

### Installing zig: `pip install ziglang`

`pip install ziglang` is a supported way to get zig, but the wheel does not install a `zig` executable. It ships the upstream binary at `site-packages/ziglang/zig` and registers only the console script `python-zig` (`ziglang.__main__:dummy`), so `shutil.which("zig")` misses it and a bare `zig` command does not exist.

`src/pyscriptc/zigshim.py` closes that gap: when no `zig` is on PATH, pyscriptc finds an interpreter that can `import ziglang`, writes a `zig` shim into `~/.cache/pyscriptc/shim` that execs `python -m ziglang`, and puts that directory on PATH for the compiler and its children. `pyscriptc doctor` then reports the shim and the version it wraps. The shim is what `--driver zig` and `--target` use, so after `pip install ziglang` the cross-compilation path works with no PATH surgery by the user.

The wheel route also ships as a package extra, so one install command covers the tool and the toolchain: `uv tool install "pyscriptc[zig]"` (or `pip install "pyscriptc[zig]"`). The extra pins `ziglang>=0.16,<0.18`, the CI-verified range in the table above. The CI job `ziglang extra wheel shim` proves the full path: tool install with the extra on a runner with no zig, then a native `--driver zig` compile and a `--target` cross-compile through the shim.

The extra stays opt-in (issue #1291): `pip` and `uv` have no postinstall hooks and PEP 508 markers cannot test for a compiler on PATH, so folding `ziglang` into the default dependencies would add about 100 MB per platform wheel to every install, including hosts that already have a system toolchain. The realistic equivalent of a preinstall check is the first run: `_require_toolchain` (and `pyscriptc doctor`) detect the missing toolchain before any compile work and print the fix shaped to the install - `uv tool install pyscriptc --with ziglang --force` for a uv tool environment and `pipx install "pyscriptc[zig]" --force` for a pipx one (a `pip install` into the ambient interpreter would not reach either), `pip install ziglang` for a plain venv install (`zigshim.install_hint(shape)`; `doctor --json` exposes it as `toolchain.fix`). Even with the extra, a wheel-only install is not a complete C toolchain for every lane: `--emit lib` needs the system clang with the Android NDK or Apple SDK sysroots (zig bundles neither bionic nor the Apple SDKs), and sanitizer builds need a clang with a linkable sanitizer runtime.

The wheel is a version of zig in its own right: `pip install ziglang==0.17.0` pins zig 0.17.0. The supported version range is the table above, and the wheel version and the zig version are the same number.

### Wheel platform coverage

The `ziglang` wheel ships platform wheels for macOS (x86_64, arm64), Linux (x86_64, aarch64, i686, armv7l, ppc64le, s390x, riscv64), musl Linux and Windows (win32, win_amd64, win_arm64).

On Windows the wheel route works differently from POSIX. The wheel ships `site-packages/ziglang/zig.exe`, a real Win32 executable, and `src/pyscriptc/zigshim.py` resolves that path directly: the POSIX shim scripts are not subprocess-safe on Windows (`CreateProcess` runs neither a `.bat` without `cmd.exe` nor an extensionless `#!/bin/sh` script), so the compiler's own calls use the executable. The `zig` and `zig.bat` shim scripts are still written for interactive shells, where `cmd.exe` and PATHEXT do the dispatch. The CI lane `zig extra (windows shim)` proves the resolution on a `windows-2022` runner with no zig installed.

Emitted Windows binaries are out of scope either way: no CI job runs the output, and Windows semantics are unverified (see the Windows rows above).

### Support matrix

| Platform | `pip install ziglang` | System zig | Verified zig versions |
| --- | --- | --- | --- |
| Linux x86_64 / aarch64 | yes (wheel) | yes | 0.16.0, 0.17.0 |
| Linux musl | yes (musllinux wheel) | yes | 0.16.0, 0.17.0 |
| macOS arm64 / x86_64 | yes (wheel) | yes | 0.16.0, 0.17.0 |
| Windows | yes (wheel, `zig.exe` resolved directly) | yes (`winget`, `scoop`, `mise`) | not verified |

## Known issues

- **Platform constants (A0).** `src/pyscriptc/stdmore.py` reads every `errno` name, and some `os` names, at import time. macOS lacks `errno.EADV` and `os.CLONE_FILES`, so an unpatched binary dies on start. The fix is being made in the `pyscriptc-a0-macos` worktree. Until it lands, `entry.py` retries the import and sets each missing name to `-1`. A script that names such a constant on macOS gets `-1`, which is wrong. Delete `_load_cli` from `entry.py` once A0 is merged; it is inert on a tree where the import already works.
- **libpython programs.** A program that emits `ps_island_*` links `-lpython3.14` using `sysconfig` paths of the interpreter running the compiler. In the release binary those paths describe the build machine, not the user's. Island programs are not a supported release target. Programs without `ps_island_` symbols are. The `--embed-python` modes change this: `bundle` links the pinned runtime pack instead of the host interpreter and writes a relocatable directory (`name/bin/name` plus `name/lib/`), `auto` (the default) picks `bundle` when the running interpreter has no usable shared libpython, which is the release binary case. `pyscriptc embed fetch` downloads the pack (about 30 MB, cached under `~/.cache/pyscriptc/runtime/`); `PYSC_RUNTIME_DIR` points at an unpacked pack for offline machines. The packs exist for macOS arm64 and Linux x86_64.
- **macOS deployment target.** Nuitka stamps the binary with the OS it was built on (`macOS 26.0 or higher` on the CI host). Build on the oldest macOS you want to support, or set `MACOSX_DEPLOYMENT_TARGET` when calling `build.sh`.
- **Cross builds.** Nuitka compiles natively. Each of macos-arm64, linux-aarch64 and linux-x86_64 is built on that OS and arch.
