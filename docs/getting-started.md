---
title: Getting started
description: Install pyscriptc, check the toolchain, and compile your first Python file to a native binary.
---

# Getting started

pyscriptc compiles typed Python to a native binary. This page gets you from nothing to a running binary in a few minutes.

## Install

Run the install script for your platform. It checks the prerequisites, installs `uv` and, with the flag, `zig` where it can, then installs pyscriptc and runs `pyscriptc doctor`. It never uses `sudo` or an admin shell: for anything it will not install itself it prints the exact command to run as your normal user.

::: tabs
::: tab "macOS / Linux"
```sh
curl -LsSf https://raw.githubusercontent.com/sigilco/pyscriptc/master/docs/install.sh | sh
```
::: /tab

::: tab "Windows"
```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/sigilco/pyscriptc/master/docs/install.ps1 | iex"
```
::: /tab
::: /tabs

The script is a convenience: it does the two commands below and nothing more. To install by hand, use `uv tool install pyscriptc`.

From a checkout of the repository, run the script from the file instead of the URL:

```sh
sh docs/install.sh           # macOS and Linux
.\docs\install.ps1           # Windows
```

Pass `--yes` (or `-Yes` on Windows) to let the script install `uv` and `zig` too.

## Prerequisites

You need two things:

- CPython 3.11 or later, to run the compiler. On an older CPython, `uv tool install --python 3.14 pyscriptc` fetches a suitable interpreter.
- The compiled program always targets CPython 3.14 semantics, whatever host runs the compiler. A source the host cannot parse (syntax newer than the host) is a syntax error before the compiler sees it; see [Divergences](reference/divergences.md).
- A C toolchain on PATH, to link compiled programs. `zig` also enables cross-compilation.
- For the WASI targets: a WASI runtime (`wasmtime`) to run the output, and `wasm-tools` on PATH for the `wasm32-wasi-p2` component wrap.

The type checker ships inside the package, so there is nothing extra to install for it.

### C toolchain by platform

| Platform | Install a compiler |
| --- | --- |
| macOS | `xcode-select --install` (or `brew install zig`) |
| Debian / Ubuntu | `sudo apt install clang` (or `sudo apt install zig` on newer releases) |
| Fedora | `sudo dnf install clang` |
| Arch | `sudo pacman -S clang` |
| Any Linux or macOS | `mise use -g zig` |
| Windows | `winget install zig.zig` (or `scoop install zig`) |

You only need one of `clang` or `zig`. Run `pyscriptc doctor` after installing to see what was found.

### No system zig? Install it as a wheel

If the host has no zig and no clang, install pyscriptc with the `zig` extra:

```sh
uv tool install "pyscriptc[zig]"
```

The extra pulls the `ziglang` wheel, which ships the zig toolchain. The wheel registers only a `python-zig` console script, so pyscriptc installs a `zig` PATH shim over `python -m ziglang` and reports it as `zig: ... [PATH shim for pip install ziglang]` in `doctor`. With that in place `--driver zig` and cross-compilation (`--target`) work with no other setup.

The same works with `pipx install "pyscriptc[zig]"` and `pip install "pyscriptc[zig]"`. The extra is the wheel route only: a system zig (`brew`, `winget`, `mise`, the distro package) is found directly and needs no shim.

### The first compile tells you which command to run

A plain `uv tool install pyscriptc` does not carry the C toolchain: the `ziglang` wheel is about 100 MB per platform, so it stays opt-in. When the machine has neither `zig` nor `clang`, the first compile stops before any work and names the command for the install you have:

```text
no C toolchain found on PATH (neither zig nor clang), ...
```

For a tool install that command reinstalls the tool with the wheel included:

```sh
uv tool install pyscriptc --with ziglang --force
```

For a `pipx` install it is `pipx install "pyscriptc[zig]" --force`, and for a plain `pip` install into a venv it is `pip install ziglang` in the same environment. `pyscriptc doctor` prints the same fix on its `toolchain:` line, and `doctor --json` carries it in `toolchain.fix`.

Two lanes never work through zig, whatever is installed: a mobile library build (`--emit lib`) needs the system clang with the Android NDK or the Apple SDK, and a sanitizer build needs a clang that links the sanitizer runtime.

## Install pyscriptc

These pages describe master; the newest released wheel can lag it.
`uv tool install pyscriptc` installs the newest release; installing from the repository
(`uv pip install git+https://github.com/sigilco/pyscriptc`) installs master.
`pyscriptc doctor` prints the installed version, so you can see which one you have.

Install pyscriptc as a tool:

```sh
uv tool install pyscriptc
```

The PyPI package is a pure-Python `py3-none-any` wheel rather than per-platform `win_amd64` or `win_arm64` wheels. On Windows x86_64, CI installs the wheel, compiles a fixture through the ziglang wheel, and runs the emitted binary; that specific wheel-install chain is not yet verified on Windows arm64.

`pipx install pyscriptc` and `pip install pyscriptc` do the same thing. Prebuilt binaries for Linux, macOS and an experimental Windows build are on the [releases page](https://github.com/sigilco/pyscriptc/releases); the binary still needs `clang` or `zig` on PATH to link programs.

Then check the toolchain:

```sh
pyscriptc doctor
```

`doctor` prints the pyscriptc version, the checker it found, the C compiler or zig it will link with, and the cache locations. If something is missing, fix it with the table above and run `doctor` again. The `toolchain:` line says whether a C toolchain resolves at all, and, when it does not, the exact command that adds one to this install.

For an automated check, `pyscriptc doctor --json` prints the same facts as JSON. The `zig.found` and `clang.found` fields answer whether this machine can compile a binary at all, and `toolchain.fix` carries the command that installs the missing toolchain.

## First run

Create a small typed script:

```python
# sum_squares.py
def sum_squares(n: int) -> int:
    total: int = 0
    for i in range(1, n + 1):
        total = total + i * i
    return total


if __name__ == "__main__":
    print(sum_squares(10))
```

Compile and run it:

```sh
pyscriptc run sum_squares.py
```

`pyscriptc run` compiles once, caches the binary under `~/.cache/pyscriptc/bin`, and runs it. A second run of an unchanged file skips the compile. Arguments after `--` reach the program as `sys.argv`.

To compile a function and run it directly:

```sh
pyscriptc build sum_squares.py --run --call sum_squares --args '[10]' -o /tmp/sum_squares
```

`--call` names the function to run and prints its return value, `--args` passes a Python list of arguments, and `-o` names the output binary. Every subcommand and flag is listed in the [CLI reference](reference/cli.md).

## Build a WASI module

The native lane can also produce a WASI artifact. Pass `--emit bin` explicitly because the default emission is LLVM IR:

```sh
pyscriptc build sum_squares.py --emit bin --target wasm32-wasi-musl -o sum_squares.wasm
wasmtime sum_squares.wasm
```

`wasm32-wasi-musl` produces a WASI preview1 command module. `wasm32-wasi-p2` produces a WASI 0.2 component through `wasm-tools`; `wasm32-wasip2` and `wasm32-wasip3` link components directly through the pinned wasi-sdk.

A WASI build is native-only: code that needs the embedded CPython island, subprocesses, dynamic loading, sockets or extra threads is refused rather than silently producing a partial artifact. The output is a WASI module or component for a runtime such as `wasmtime`, not a browser-ready JavaScript plus wasm bundle.

## When a compile stops

If a file cannot be compiled, pyscriptc prints a table naming each construct and a code such as `PS2003`, and exits with a status that says what happened:

| Exit | Cause |
| --- | --- |
| 0 | Compiled (plus the binary's own status with `--run`) |
| 1 | An internal compiler error |
| 2 | The type checker rejected the file (or a command-line syntax error) |
| 3 | The file uses something pyscriptc cannot compile yet |
| 4 | A version or target mismatch |

Run `pyscriptc explain PS2003` to see what a code means and how to change your code. The full list of diagnostic codes is in [Diagnostics](reference/diagnostics.md), and the general reference for unsupported behavior is [Divergences from CPython](reference/divergences.md).

## If your app is framework-heavy

Reflection-heavy and framework-heavy code (pydantic models, Flask routes, agent frameworks) does not compile to native code.
It does not fail either: once an untyped import sits at a module top level, that module's functions are pulled onto the embedded CPython island with it, and the program runs there.
What it costs is the island: those parts run at interpreter speed, and every call crossing between a native function and an island one pays a marshalling cost.
The fences that remain in your own code (a missing annotation, an `Any` annotation, a construct outside the subset) still stop the build, and each names the line to change.

Before building, run `pyscriptc assess` on the tree and read the plane map it prints: what runs native, what runs on the island and why, and the policy lines that route each unsupported import.
The rules are in [What runs native and what runs on the island](guide/python-subset.md#what-runs-native-and-what-runs-on-the-island), the island mechanics and what a crossing costs in [Libraries and fallback mode](guide/libraries.md#the-two-planes), and how this compares with other tools in [Comparison with other tools](guide/comparison.md).
