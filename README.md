<p align="center"><img src="https://raw.githubusercontent.com/sigilco/pyscriptc/master/docs/assets/logo-512.png" width="270" alt="pyscriptc"></p>

<h1 align="center">pyscriptc</h1>

<p align="center">Compile annotated Python to a native binary.</p>

<p align="center">
<a href="https://pypi.org/project/pyscriptc/"><img alt="PyPI" src="https://img.shields.io/pypi/v/pyscriptc"></a>
<a href="https://pypi.org/project/pyscriptc/"><img alt="PyPI downloads per month" src="https://img.shields.io/pypi/dm/pyscriptc"></a>
<a href="https://github.com/sigilco/pyscriptc/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/sigilco/pyscriptc/actions/workflows/ci.yml/badge.svg"></a>
<a href="https://github.com/sigilco/pyscriptc/blob/master/LICENSE"><img alt="License" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
<a href="https://buy.polar.sh/polar_cl_Mv1gdlG7bw3I70EC9IHtfeSHJj4PEKvA7JAUz23CFhj"><img alt="Sponsor" src="https://img.shields.io/badge/sponsor-%2330363D.svg?style=for-the-badge&logo=GitHub-Sponsors&logoColor=%23EA4AAA"></a>
</p>

pyscriptc compiles typed Python to native executables. Types are checked from your annotations and type hints, then lowered to machine code for supported code; outside the supported subset the compiler names the refusal with a stable PSxxxx diagnostic.

### Install

```bash
uv tool install pyscriptc
```

Or with pip: `pip install pyscriptc`. PyPI: https://pypi.org/project/pyscriptc/

### Quick start

```python
# hello.py
def main() -> None:
    print("hello from a native binary")


if __name__ == "__main__":
    main()
```

```bash
pyscriptc run hello.py
```

Live per-module and per-library support status: the [compat site](https://pyscriptc.pages.dev/compat/).

How pyscriptc compares with the bundlers, the other Python compilers and PyPy: the [comparison page](https://pyscriptc.pages.dev/compare/).


pyscriptc is experimental, aims for CPython compatibility, and supports a subset of Python, its builtins and standard library, and selected PyPI packages. Code outside the subset stops the build with a diagnostic code (`PSxxxx`) that names the exact line, or runs through embedded CPython (fallback mode) when you opt in with `--island` or `--fallback=cpython`. Fallback mode links against the host CPython: it is not bundled, and a Python installation is expected on the machine.

These pages describe master, which is ahead of the newest released wheel. `uv tool install pyscriptc` installs the release; `uv pip install git+https://github.com/sigilco/pyscriptc` installs master. `pyscriptc doctor` prints the installed version.

## Installation

macOS and Linux:

```bash
curl -LsSf https://raw.githubusercontent.com/sigilco/pyscriptc/master/docs/install.sh | sh
```

Windows:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/sigilco/pyscriptc/master/docs/install.ps1 | iex"
```

The script checks the prerequisites, installs what it can, installs pyscriptc and runs `pyscriptc doctor`. It never uses `sudo` or an admin shell.

### Install with your coding agent

Paste this into your coding agent:

```text
Install pyscriptc from https://pyscriptc.pages.dev/llms.txt, run `pyscriptc doctor`,
then compile and run a hello world with it.
```

<details>
<summary>Install with uv</summary>

```bash
uv tool install pyscriptc
```

Building a binary needs a clang (or `zig`) on your PATH; `pyscriptc doctor` checks. If the host has no zig, install the toolchain wheel with the `zig` extra and pyscriptc wires it up:

```bash
uv tool install "pyscriptc[zig]"
```

The extra pulls the `ziglang` wheel; pyscriptc installs a `zig` PATH shim over it, so `--driver zig` and cross-compilation work with no other setup. See [Getting started](https://pyscriptc.pages.dev/getting-started/) for the full toolchain setup.

A plain install carries no C toolchain (the wheel is about 100 MB per platform). If the first compile finds neither `zig` nor `clang`, it stops and names the command for your install: `uv tool install pyscriptc --with ziglang --force` for a tool install, `pipx install "pyscriptc[zig]" --force` for pipx, `pip install ziglang` for a plain venv install. `pyscriptc doctor` prints the same command on its `toolchain:` line.

</details>

Release builds send pseudonymous usage events (PostHog EU) so we learn which unsupported constructs block users. Opt out with `PYSC_NO_TELEMETRY=1`, `DO_NOT_TRACK=1` or `pyscriptc telemetry disable`; details in the [telemetry guide](https://pyscriptc.pages.dev/guide/telemetry/) and the [privacy notice](https://github.com/sigilco/pyscriptc/blob/master/PRIVACY.md).

The examples above need no C toolchain; building a binary needs clang or `zig` on your PATH (`pyscriptc doctor` checks). Windows: the `pyscriptc` binary runs there (experimental) and `coverage` works. Emitted programs are experimental cross-compilation only: `pyscriptc compile FILE --target x86_64-windows-gnu --driver zig` builds a Windows binary from Linux or macOS, but no CI job runs the output and Windows semantics are unverified. Native Windows compiles are not supported yet.

## Documentation

[Documentation site](https://pyscriptc.pages.dev/), including the [CLI reference](https://pyscriptc.pages.dev/reference/cli/), the [Python subset](https://pyscriptc.pages.dev/guide/python-subset/) and how pyscriptc [compares with other tools](https://pyscriptc.pages.dev/guide/comparison/).

The shorter editorial version of that comparison, with the measured baseline and the trade-offs stated, is the [comparison page](https://pyscriptc.pages.dev/compare/).

For agents: [llms.txt](https://pyscriptc.pages.dev/llms.txt) and [llms-full.txt](https://pyscriptc.pages.dev/llms-full.txt).

## Hello world

```python
# hello.py
def main() -> None:
    print("hello from a native binary")


if __name__ == "__main__":
    main()
```

Run it directly, or build a binary:

```bash
pyscriptc run hello.py
pyscriptc compile hello.py --emit bin -o hello && ./hello
```

## Benchmarks

| Group | Time | Peak memory |
| --- | --- | --- |
| Kernels (sum-squares, floor-sum, horner, repeat-len) | 23.9x faster | 5.8x smaller |
| Scripting | 22.2x faster | 6.0x smaller |
| Stdlib calls | 14.4x faster | 5.2x smaller |

Compiled binary versus the same call under CPython 3.14.9, geometric mean per workload group, higher is better. Reference recorded 2026-10-15 on one Linux x86_64 host (8 CPUs, 5 runs per sample).

Source: [benchmarks/baseline/reference.json](https://github.com/sigilco/pyscriptc/blob/master/benchmarks/baseline/reference.json). Fresh numbers are in the job summary of the latest [nightly run](https://github.com/sigilco/pyscriptc/actions/workflows/nightly.yml). Reproduce with `uv run python -m benchmarks.baseline.run --check`.

## What it does not do yet

Code outside the supported subset stops the build with a `PSxxxx` diagnostic that names the exact line. A binary with no island in it carries no interpreter, so dynamic patterns that need one do not run in it; a binary built with `--island` runs them on the embedded CPython, at interpreter speed and with a marshalling cost on every call that crosses the boundary. The concrete fences and their causes are in [Diagnostics](https://pyscriptc.pages.dev/reference/diagnostics/), the behavior differences from CPython are in [Divergences from CPython](https://pyscriptc.pages.dev/reference/divergences/), and the live per-module and per-library status is on the [compat site](https://pyscriptc.pages.dev/compat/).

## Using PyPI packages

We keep track of a pinned corpus of PyPI libraries, and each library's status splits into two planes: what compiles to native code, and what runs on the embedded CPython island.
An untyped dependency is not unusable: it runs on the island, at interpreter speed, with a marshalling cost on every call that crosses the boundary.
Per-module and per-library support status is tracked on the [compat site](https://pyscriptc.pages.dev/compat/), fed by the nightly CI workflow, so it cannot go stale the way a page would.

## Contributing

See [Contributing](https://pyscriptc.pages.dev/project/contributing/) for setup and conventions. Reported behavior is covered by the [Code of Conduct](https://github.com/sigilco/pyscriptc/blob/master/CODE_OF_CONDUCT.md).

## License

Apache License 2.0. See [LICENSE](https://github.com/sigilco/pyscriptc/blob/master/LICENSE).
