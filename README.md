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

Live per-module and per-library support status: the [compat site](https://pyscriptc.dev/compat/).

How pyscriptc compares with the bundlers, the other Python compilers and PyPy: the [comparison page](https://pyscriptc.dev/compare/).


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
Install pyscriptc from https://pyscriptc.dev/llms.txt, run `pyscriptc doctor`,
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

The extra pulls the `ziglang` wheel; pyscriptc installs a `zig` PATH shim over it, so `--driver zig` and cross-compilation work with no other setup. See [Getting started](https://pyscriptc.dev/getting-started/) for the full toolchain setup.

A plain install carries no C toolchain (the wheel is about 100 MB per platform). If the first compile finds neither `zig` nor `clang`, it stops and names the command for your install: `uv tool install pyscriptc --with ziglang --force` for a tool install, `pipx install "pyscriptc[zig]" --force` for pipx, `pip install ziglang` for a plain venv install. `pyscriptc doctor` prints the same command on its `toolchain:` line.

</details>

Release builds send pseudonymous usage events (PostHog EU) so we learn which unsupported constructs block users. Opt out with `PYSC_NO_TELEMETRY=1`, `DO_NOT_TRACK=1` or `pyscriptc telemetry disable`; details in the [telemetry guide](https://pyscriptc.dev/guide/telemetry/) and the [privacy notice](https://github.com/sigilco/pyscriptc/blob/master/PRIVACY.md).

The examples above need no C toolchain; building a binary needs clang or `zig` on your PATH (`pyscriptc doctor` checks). Windows: the `pyscriptc` binary runs there (experimental) and `coverage` works. Emitted programs are experimental cross-compilation only: `pyscriptc build FILE --target x86_64-windows-gnu --driver zig` builds a Windows binary from Linux or macOS, but no CI job runs the output and Windows semantics are unverified. Native Windows compiles are not supported yet.

## Documentation

[Documentation site](https://pyscriptc.dev/), including the [CLI reference](https://pyscriptc.dev/reference/cli/), the [Python subset](https://pyscriptc.dev/guide/python-subset/) and how pyscriptc [compares with other tools](https://pyscriptc.dev/guide/comparison/).

The shorter editorial version of that comparison, with the measured baseline and the trade-offs stated, is the [comparison page](https://pyscriptc.dev/compare/).

For agents: [llms.txt](https://pyscriptc.dev/llms.txt) and [llms-full.txt](https://pyscriptc.dev/llms-full.txt).

## Try it in five minutes

One real script, one command to turn it into a native binary, one benchmark against CPython.

Install pyscriptc, then save this as `log_tally.py` (it is also [examples/log_tally.py](https://github.com/sigilco/pyscriptc/blob/master/examples/log_tally.py)):

```python
# SPDX-License-Identifier: Apache-2.0
"""Tally HTTP status codes in a generated JSON-lines access log.

Usage: log_tally [RECORDS]   (default 1000000)
"""

import json
import sys


def build_log(n: int) -> list[str]:
    lines: list[str] = []
    state: int = 99
    paths: list[str] = ["/api/health", "/api/users", "/static/app.js", "/login"]
    for _ in range(n):
        state = (state * 1103515245 + 12345) % 2147483648
        rec: dict[str, str] = {
            "method": "GET",
            "path": paths[state % len(paths)],
            "status": str(200 + (state % 5)),
        }
        lines.append(json.dumps(rec))
    return lines


def tally(lines: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for line in lines:
        rec: dict[str, str] = json.loads(line)
        status: str = rec["status"]
        if status in counts:
            counts[status] = counts[status] + 1
        else:
            counts[status] = 1
    return counts


def main() -> None:
    n: int = 1000000
    if len(sys.argv) > 1:
        n = int(sys.argv[1])
    counts: dict[str, int] = tally(build_log(n))
    for status in sorted(counts.keys()):
        print(status, counts[status])


if __name__ == "__main__":
    main()
```

Compile it to a native binary and run it:

```bash
pyscriptc compile log_tally.py --emit bin -o log_tally && ./log_tally
```

On master the same command is `pyscriptc build log_tally.py --emit bin -o log_tally`; the 0.12.0 wheel's `build` accepts only a project directory, so `compile` is the spelling that works on both the release and master. (This exact gap is why the trial matters: the command this section used to print failed with exit 2 on the released wheel.)

The same script under CPython 3.14.9 and as the pyscriptc binary, measured 2026-12-21:

| Records | CPython wall | pyscriptc wall | Wall speedup | CPython peak RSS | pyscriptc peak RSS | Memory ratio |
| --- | --- | --- | --- | --- | --- | --- |
| 100,000 | 0.166 s | 0.077 s | 2.17x | 30.4 MB | 99.6 MB | 3.3x |
| 500,000 | 0.786 s | 0.377 s | 2.09x | 79.2 MB | 491.4 MB | 6.2x |
| 1,000,000 | 1.588 s | 0.772 s | 2.06x | 137.8 MB | 978.3 MB | 7.1x |

Apple M4 (10 CPU, 24 GB), macOS 27.2.1, pyscriptc built from master at `91640500`, CPython 3.14.9, `zig 0.17.1` driver, arm64-darwin. Wall time is the median of 7 runs; peak RSS is the median of 3 via `/usr/bin/time -l`. The released 0.12.0 wheel measures within noise of master on this script. To reproduce, time `./log_tally N` against `python3.14 log_tally.py N` for each N; the script's output is byte-identical under both.

Two readings of that table, stated plainly because they are the point of measuring a real script instead of a kernel:

- String, dict and JSON work spends its time in allocation and hashing, where CPython is already good, so the speedup on scripting-shaped work is around 2x, not the kernel-group numbers in the [benchmarks](#benchmarks) section. A compute-bound loop fed the same argv way (sum of squares up to 2e8) runs ~25x faster (0.21 s vs 5.32 s), which is the ceiling those group numbers describe.
- The native binary currently uses 3 to 7 times CPython's peak memory on this workload. Container reclamation past the current runtime is active design work (#2330); re-measure before quoting memory figures anywhere.

One benchmarking caveat the script is written around: a loop over constants can be evaluated at compile time, so a fixed-size workload prints its answer without doing the work at run time. The record count here comes from `argv`, which keeps the work in the measured run.

## Benchmarks

| Group | Time | Peak memory |
| --- | --- | --- |
| Kernels (sum-squares, floor-sum, horner, repeat-len) | 23.9x faster | 5.8x smaller |
| Scripting | 22.2x faster | 6.0x smaller |
| Stdlib calls | 14.4x faster | 5.2x smaller |

Compiled binary versus the same call under CPython 3.14.9, geometric mean per workload group, higher is better. Reference recorded 2026-10-15 on one Linux x86_64 host (8 CPUs, 5 runs per sample).

Source: [benchmarks/baseline/reference.json](https://github.com/sigilco/pyscriptc/blob/master/benchmarks/baseline/reference.json). Fresh numbers are in the job summary of the latest [nightly run](https://github.com/sigilco/pyscriptc/actions/workflows/nightly.yml). Reproduce with `uv run python -m benchmarks.baseline.run --check`.

## Known limitations

Everything in this section was hit by running the [trial](#try-it-in-five-minutes) above against the 0.12.0 wheel and against master on 2026-12-21, not estimated. The [compat site](https://pyscriptc.dev/compat/) carries the live per-module and per-library status.

- Everyday scripting compiles. f-strings, comprehensions, classes, file I/O, `json`, `re`, `urllib` and `asyncio` all compiled native and ran byte-identical to CPython 3.14.9. The items below are what actually stopped a build or broke an expectation; they are not the common case.
- Dynamic code does not compile. `eval("1 + 1")` stops the build with `PS2002: call to eval is not lowered`, naming the line. A pure-native binary carries no interpreter, so there is nothing to evaluate against at run time.
- Threads are not there yet. `threading.Thread(...)` fails the checker's preflight with `No attribute Thread in module threading`, and with `--skip-check` the build stops at `PS2002: threading.Thread args needs a tuple, even when it is empty`.
- Untyped third-party packages route to the island, and the island is not self-contained. With `requests` or `numpy` imported, the build notes `PS2002 ... routes to the island lane (requires libpython)` and the binary dynamically links the build host's libpython (`PS4304`), so it runs only where that exact interpreter library exists. Imports resolve against the host interpreter at run time: a package present in the build venv but absent from the host environment is a run-time `ModuleNotFoundError`. `--embed-python=bundle` does not help for these: `PS4302: the dependency ... cannot be bundled: the installed distribution carries a compiled extension; a bundle carries pure Python only`. Island code runs at interpreter speed plus a marshalling cost per boundary call, so an island-heavy program is not faster than CPython, only packaged differently.
- Performance and memory on real scripting work are the trial table, not the kernel group numbers: about 2x faster and 3 to 7 times the peak memory there. Reproduce before quoting either figure; both move release to release.
- These numbers are one machine (Apple M4, macOS 27.2.1). The project's own reference numbers come from a Linux x86_64 host, and the nightly job tracks drift; a number without its host attached is not meaningful.
- Native Windows compiles are not supported, and cross-built Windows binaries run unverified: CI builds them but no job executes them.

## What it does not do yet

Code outside the supported subset stops the build with a `PSxxxx` diagnostic that names the exact line. A binary with no island in it carries no interpreter, so dynamic patterns that need one do not run in it; a binary built with `--island` runs them on the embedded CPython, at interpreter speed and with a marshalling cost on every call that crosses the boundary. The concrete fences and their causes are in [Diagnostics](https://pyscriptc.dev/reference/diagnostics/), the behavior differences from CPython are in [Divergences from CPython](https://pyscriptc.dev/reference/divergences/), and the live per-module and per-library status is on the [compat site](https://pyscriptc.dev/compat/).

## Using PyPI packages

We keep track of a pinned corpus of PyPI libraries, and each library's status splits into two planes: what compiles to native code, and what runs on the embedded CPython island.
An untyped dependency is not unusable: it runs on the island, at interpreter speed, with a marshalling cost on every call that crosses the boundary.
Per-module and per-library support status is tracked on the [compat site](https://pyscriptc.dev/compat/), fed by the nightly CI workflow, so it cannot go stale the way a page would.

## Contributing

See [Contributing](https://pyscriptc.dev/project/contributing/) for setup and conventions. Reported behavior is covered by the [Code of Conduct](https://github.com/sigilco/pyscriptc/blob/master/CODE_OF_CONDUCT.md).

## License

Apache License 2.0. See [LICENSE](https://github.com/sigilco/pyscriptc/blob/master/LICENSE).
