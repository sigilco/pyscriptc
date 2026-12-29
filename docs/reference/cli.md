---
title: CLI
description: Every pyscriptc subcommand and flag.
---

# CLI

Install once (`uv tool install pyscriptc`) and every subcommand is `pyscriptc COMMAND [options]`.
`-v` / `--verbose` turns on DEBUG audit records for any subcommand; the log is what `pyscriptc logs` prints.
Exit codes and the stability contract are in [Stability and contracts](stability.md), the diagnostic codes in [Diagnostics](diagnostics.md).

<!-- gen:flags -->
### `compile`

```sh
pyscriptc compile SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--program` |  | treat the directory as a program (`python -m pkg` parity): `__main__.py` is the entry point even when the directory has an `__init__.py`, and its modules are namespaced under the directory name |
| `--emit EMIT` | `ir\|mir\|llvm\|asm\|obj\|bin\|lib\|binding\|ext` | output artifact: ir (JSON IR), mir (textual MIR of the leaf slice), llvm (textual LLVM), asm, obj, bin (the executable artifact; required for a runnable WASI module or component), lib, binding or ext (a CPython extension module); default llvm |
| `--out-dir DIR` | `DIR` | write artifacts to DIR/<source name> instead of beside the source (useful for directory compiles) |
| `-o PATH` | `PATH` | output path; defaults to the source stem |
| `--ffi MANIFEST` | `MANIFEST` | bind a typed extern manifest (TOML) and link its C sources; repeatable. Also read from the `ffi` key of pyscriptc.toml / PEP 723 metadata |
| `--allow-read PATH` | `PATH` | bake a read permission for PATH into the artifact: opens outside every allowed root raise PermissionError at run time (issue #1686; repeatable, enforcement is per-dimension opt-in) |
| `--allow-write PATH` | `PATH` | bake a write permission for PATH into the artifact; repeatable |
| `--allow-net HOST[:PORT]` | `HOST[:PORT]` | bake a network egress permission for HOST (any port) or HOST:PORT into the artifact; repeatable |
| `--deny-exec` |  | bake a subprocess denial into the artifact: every spawn raises PermissionError at run time |
| `--delegate NAME|DESCRIPTOR.toml` | `NAME|DESCRIPTOR.toml` | hand compilation to a foreign target descriptor (builtin: codon, micropython, mojo) |
| `--kernel NAME[.loop]=DECORATOR` | `NAME[.loop]=DECORATOR` | inject a delegate kernel marker into the handoff source; repeatable |
| `--fallback TIER` | `cpython` | route a function pyscriptc cannot compile to embedded CPython (fallback mode); the only tier is cpython. Needs libpython and the packages on the host |
| `--island` |  | deprecated alias of --fallback=cpython (the tiers vocabulary wins, issue #2369): route every import outside the closed table and every function pyscriptc cannot compile to embedded CPython (fallback mode) |
| `--force-island` |  | route the whole program to embedded CPython: no compile-native lowering of any module. For vendored closures whose modules would split across the planes and refuse at the seam |
| `--strict STRICT`, `--no-strict STRICT` |  | promote every compile note to an error: a construct pyscriptc cannot lower natively refuses the compile (the pre-0.13 behavior) instead of routing to the embedded-CPython island with a note in the audit stream (issue #2231); defaults to the PYSC_STRICT environment variable |
| `--warn[=SPEC]` | `SPEC` | print the human warning lines of a compile (default). The optional SPEC is a comma list selecting diagnostic families, repeatable and applied in order: `all` or `none` reset the base, a bare PS-code enables that family, `-PSxxxx` disables it (glue the value with =, e.g. --warn=-PS2007); a selection of only bare codes implies a none base, so --warn=PS2002 prints just that family (issue #2316). The report stream is machine data, not warnings, and stays complete either way |
| `--no-warn WARN` |  | silence every human warning line - shorthand for --warn=none |
| `--strict-modules NAMES` | `NAMES` | comma-separated module names whose compile notes promote to errors while everything else keeps the tiered default: the migration-funnel spelling - pin strict on the modules already migrated, the rest rides the island loudly but uncharged (issue #2233). Mutually exclusive with --strict |
| `--embed-python MODE` | `host\|bundle\|auto` | libpython embedded CPython links: host (the compiler interpreter), bundle (the pinned runtime pack, relocatable output) or auto (host when this interpreter has a shared libpython, bundle otherwise; the default). Also read from the `embed` key of [tool.pyscriptc.island] |
| `--embed-stdlib TRIM` | `safe\|minimal` | stdlib trim of a bundle: safe (the default; everything except test, idlelib, tkinter, turtledemo, ensurepip, pydoc_data, __phello__) or minimal (an opt-in frozen closure plus allowlist). Also read from the `stdlib` key of [tool.pyscriptc.island] |
| `--bundle-exclude ROOT` | `ROOT` | import root a bundle does not carry: the host must provide it (an optional or native-backed dependency); repeatable |
| `--no-host-deps` |  | do not stage dependency roots from the compiler host's site-packages: locked artifacts still stage, and imports missing from the vendored closure fail as they would in the source environment |
| `--island-engine ENGINE` | `ENGINE` | island engine descriptor to use (a TOML path, a name searched in PYSC_ISLAND_ENGINES, or cpython for the built-in embedded-CPython engine); resolved, validated and recorded in the debug summary. Also read from the `engine` key of [tool.pyscriptc.island] |
| `--embed-headers` |  | stage the runtime pack's CPython headers into a bundle: a bundle that is itself a compiler (the self-compiled pyscriptc) needs Python.h to compile island programs at run time |
| `--onefile` |  | write the bundle as one executable: the payload travels appended to a small stub, which extracts it into the cache (keyed by the payload's sha256) on the first run and execs it on every run. Needs --embed-python=bundle |
| `--strip-runtime` |  | strip the staged libpython of a bundle: the dynamic symbols the interpreter exports stay, the debug and static symbols go (about 12 MB on Linux) |
| `--allow-host-libpython` |  | deprecated spelling of `--embed-python host` (issue #2369), which is the acceptance itself: the post-link audit warns instead of refusing (issue #1247). The binary then runs only where that exact interpreter library exists |
| `--call FUNC` | `FUNC` | function the generated main calls |
| `--args ARGS` | `ARGS` | Python literal list of arguments for --call, parsed with ast.literal_eval (default `[]`) |
| `--run` |  | compile a binary and run it; arguments after `--` go to the binary |
| `--driver DRIVER` | `clang\|zig` | C toolchain driver; zig means `zig cc` (preferred, required for --target); env PYSC_CC, defaults to zig if found, else clang |
| `--target TRIPLE` | `TRIPLE` | cross-compilation triple for `zig cc`, e.g. aarch64-linux-gnu.2.39; WASI builds use `--emit bin`: `wasm32-wasi-musl` emits a WASI preview1 module and `wasm32-wasi-p2` wraps it into a WASI 0.2 component (needs `wasm-tools` on PATH); `wasm32-wasip2` and `wasm32-wasip3` link components directly through the pinned wasi-sdk, no wrapper step. The WASI lane is native-only: embedded-CPython island code, subprocesses and dynamic loading are refused (env PYSC_TARGET) |
| `--linker LINKER` | `clang\|zig` | deprecated override of --driver for the final link step (issue #2369: zig cc drives both steps, so one vocabulary wins); env PYSC_LINKER, defaults to --driver |
| `--sanitize LIST` | `LIST` | comma list of sanitizers for the C runtime and the emitted code, e.g. address,undefined (env PYSC_SANITIZE); needs a binary, so --emit bin only |
| `--debug-info` |  | emit DWARF debug metadata (source file and line per function and statement) so lldb/gdb can step in the Python source (env PYSC_DEBUG_INFO) |
| `--specializations` |  | print the specialization report after lowering: per @specialize-marked definition, the concrete copies the compiler emitted and the TypeVar substitution each copy took; exits 0 without linking |
| `--print PRINT_WHAT` | `diagnostics` | print JSON instead of compiling: diagnostics is the coverage report; exit 3 on a refusal |
| `--skip-check` |  | skip the type-checker preflight |
| `--checker CHECKER` | `pyrefly\|mypy\|pyright` | type-checker preflight; mypy and pyright are deprecated (default `pyrefly`) |
| `--bridge BRIDGE` | `mypy\|pyrefly` | feed the checker's inferred-type map to the compiler so unannotated code compiles; needs mypy installed, or pyrefly for --bridge pyrefly |
| `--debug[=WHAT]` | `WHAT` | print a compact stage table to stderr; WHAT is a comma list of stages,fences,cc,paths,all (also via PYSC_DEBUG) |
| `--debug-dir DIR` | `DIR` | write debug artifacts (ir.json, out.ll, cc.sh, summary.json) to DIR |
| `--timings` |  | deprecated spelling of `--debug timings` (issue #2369): print per-stage wall times (parse, check, lower, emit, cc/link) to stderr |

### `check`

```sh
pyscriptc check SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--program` |  | treat the directory as a program (`python -m pkg` parity): `__main__.py` is the entry point even when the directory has an `__init__.py`, and its modules are namespaced under the directory name |
| `--emit EMIT` | `ir\|mir\|llvm\|asm\|obj\|bin\|lib\|binding\|ext` | output artifact: ir (JSON IR), mir (textual MIR of the leaf slice), llvm (textual LLVM), asm, obj, bin (the executable artifact; required for a runnable WASI module or component), lib, binding or ext (a CPython extension module); default llvm |
| `--out-dir DIR` | `DIR` | write artifacts to DIR/<source name> instead of beside the source (useful for directory compiles) |
| `-o PATH` | `PATH` | output path; defaults to the source stem |
| `--ffi MANIFEST` | `MANIFEST` | bind a typed extern manifest (TOML) and link its C sources; repeatable. Also read from the `ffi` key of pyscriptc.toml / PEP 723 metadata |
| `--allow-read PATH` | `PATH` | bake a read permission for PATH into the artifact: opens outside every allowed root raise PermissionError at run time (issue #1686; repeatable, enforcement is per-dimension opt-in) |
| `--allow-write PATH` | `PATH` | bake a write permission for PATH into the artifact; repeatable |
| `--allow-net HOST[:PORT]` | `HOST[:PORT]` | bake a network egress permission for HOST (any port) or HOST:PORT into the artifact; repeatable |
| `--deny-exec` |  | bake a subprocess denial into the artifact: every spawn raises PermissionError at run time |
| `--delegate NAME|DESCRIPTOR.toml` | `NAME|DESCRIPTOR.toml` | hand compilation to a foreign target descriptor (builtin: codon, micropython, mojo) |
| `--kernel NAME[.loop]=DECORATOR` | `NAME[.loop]=DECORATOR` | inject a delegate kernel marker into the handoff source; repeatable |
| `--fallback TIER` | `cpython` | route a function pyscriptc cannot compile to embedded CPython (fallback mode); the only tier is cpython. Needs libpython and the packages on the host |
| `--island` |  | deprecated alias of --fallback=cpython (the tiers vocabulary wins, issue #2369): route every import outside the closed table and every function pyscriptc cannot compile to embedded CPython (fallback mode) |
| `--force-island` |  | route the whole program to embedded CPython: no compile-native lowering of any module. For vendored closures whose modules would split across the planes and refuse at the seam |
| `--strict STRICT`, `--no-strict STRICT` |  | promote every compile note to an error: a construct pyscriptc cannot lower natively refuses the compile (the pre-0.13 behavior) instead of routing to the embedded-CPython island with a note in the audit stream (issue #2231); defaults to the PYSC_STRICT environment variable |
| `--warn[=SPEC]` | `SPEC` | print the human warning lines of a compile (default). The optional SPEC is a comma list selecting diagnostic families, repeatable and applied in order: `all` or `none` reset the base, a bare PS-code enables that family, `-PSxxxx` disables it (glue the value with =, e.g. --warn=-PS2007); a selection of only bare codes implies a none base, so --warn=PS2002 prints just that family (issue #2316). The report stream is machine data, not warnings, and stays complete either way |
| `--no-warn WARN` |  | silence every human warning line - shorthand for --warn=none |
| `--strict-modules NAMES` | `NAMES` | comma-separated module names whose compile notes promote to errors while everything else keeps the tiered default: the migration-funnel spelling - pin strict on the modules already migrated, the rest rides the island loudly but uncharged (issue #2233). Mutually exclusive with --strict |
| `--embed-python MODE` | `host\|bundle\|auto` | libpython embedded CPython links: host (the compiler interpreter), bundle (the pinned runtime pack, relocatable output) or auto (host when this interpreter has a shared libpython, bundle otherwise; the default). Also read from the `embed` key of [tool.pyscriptc.island] |
| `--embed-stdlib TRIM` | `safe\|minimal` | stdlib trim of a bundle: safe (the default; everything except test, idlelib, tkinter, turtledemo, ensurepip, pydoc_data, __phello__) or minimal (an opt-in frozen closure plus allowlist). Also read from the `stdlib` key of [tool.pyscriptc.island] |
| `--bundle-exclude ROOT` | `ROOT` | import root a bundle does not carry: the host must provide it (an optional or native-backed dependency); repeatable |
| `--no-host-deps` |  | do not stage dependency roots from the compiler host's site-packages: locked artifacts still stage, and imports missing from the vendored closure fail as they would in the source environment |
| `--island-engine ENGINE` | `ENGINE` | island engine descriptor to use (a TOML path, a name searched in PYSC_ISLAND_ENGINES, or cpython for the built-in embedded-CPython engine); resolved, validated and recorded in the debug summary. Also read from the `engine` key of [tool.pyscriptc.island] |
| `--embed-headers` |  | stage the runtime pack's CPython headers into a bundle: a bundle that is itself a compiler (the self-compiled pyscriptc) needs Python.h to compile island programs at run time |
| `--onefile` |  | write the bundle as one executable: the payload travels appended to a small stub, which extracts it into the cache (keyed by the payload's sha256) on the first run and execs it on every run. Needs --embed-python=bundle |
| `--strip-runtime` |  | strip the staged libpython of a bundle: the dynamic symbols the interpreter exports stay, the debug and static symbols go (about 12 MB on Linux) |
| `--allow-host-libpython` |  | deprecated spelling of `--embed-python host` (issue #2369), which is the acceptance itself: the post-link audit warns instead of refusing (issue #1247). The binary then runs only where that exact interpreter library exists |
| `--call FUNC` | `FUNC` | function the generated main calls |
| `--args ARGS` | `ARGS` | Python literal list of arguments for --call, parsed with ast.literal_eval (default `[]`) |
| `--run` |  | compile a binary and run it; arguments after `--` go to the binary |
| `--driver DRIVER` | `clang\|zig` | C toolchain driver; zig means `zig cc` (preferred, required for --target); env PYSC_CC, defaults to zig if found, else clang |
| `--target TRIPLE` | `TRIPLE` | cross-compilation triple for `zig cc`, e.g. aarch64-linux-gnu.2.39; WASI builds use `--emit bin`: `wasm32-wasi-musl` emits a WASI preview1 module and `wasm32-wasi-p2` wraps it into a WASI 0.2 component (needs `wasm-tools` on PATH); `wasm32-wasip2` and `wasm32-wasip3` link components directly through the pinned wasi-sdk, no wrapper step. The WASI lane is native-only: embedded-CPython island code, subprocesses and dynamic loading are refused (env PYSC_TARGET) |
| `--linker LINKER` | `clang\|zig` | deprecated override of --driver for the final link step (issue #2369: zig cc drives both steps, so one vocabulary wins); env PYSC_LINKER, defaults to --driver |
| `--sanitize LIST` | `LIST` | comma list of sanitizers for the C runtime and the emitted code, e.g. address,undefined (env PYSC_SANITIZE); needs a binary, so --emit bin only |
| `--debug-info` |  | emit DWARF debug metadata (source file and line per function and statement) so lldb/gdb can step in the Python source (env PYSC_DEBUG_INFO) |
| `--specializations` |  | print the specialization report after lowering: per @specialize-marked definition, the concrete copies the compiler emitted and the TypeVar substitution each copy took; exits 0 without linking |
| `--print PRINT_WHAT` | `diagnostics` | print JSON instead of compiling: diagnostics is the coverage report; exit 3 on a refusal |
| `--skip-check` |  | skip the type-checker preflight |
| `--checker CHECKER` | `pyrefly\|mypy\|pyright` | type-checker preflight; mypy and pyright are deprecated (default `pyrefly`) |
| `--bridge BRIDGE` | `mypy\|pyrefly` | feed the checker's inferred-type map to the compiler so unannotated code compiles; needs mypy installed, or pyrefly for --bridge pyrefly |
| `--debug[=WHAT]` | `WHAT` | print a compact stage table to stderr; WHAT is a comma list of stages,fences,cc,paths,all (also via PYSC_DEBUG) |
| `--debug-dir DIR` | `DIR` | write debug artifacts (ir.json, out.ll, cc.sh, summary.json) to DIR |
| `--timings` |  | deprecated spelling of `--debug timings` (issue #2369): print per-stage wall times (parse, check, lower, emit, cc/link) to stderr |
| `--json` |  | print the verdict report as JSON |

### `run`

```sh
pyscriptc run SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--program` |  | treat the directory as a program (see compile) |
| `--fallback TIER` | `cpython` | route a function pyscriptc cannot compile to embedded CPython (fallback mode); the only tier is cpython |
| `--island` |  | alias of --fallback=cpython |
| `--strict STRICT`, `--no-strict STRICT` |  | promote compile notes to errors (see compile --strict) |
| `--strict-modules NAMES` | `NAMES` | comma-separated module names whose notes promote to errors (see compile --strict-modules) |
| `--embed-python MODE` | `host\|bundle\|auto` | libpython embedded CPython links (see compile); the run cache keys on it |
| `--report[=FILE.json]` | `FILE.json` | print or write the executed plane map after the run (default: silent) |
| `--call FUNC` | `FUNC` | function the generated main calls |
| `--args ARGS` | `ARGS` | Python literal list of arguments for --call (default `[]`) |
| `--driver DRIVER` | `clang\|zig` | C toolchain driver (see compile) |
| `--target TRIPLE` | `TRIPLE` | cross-compilation triple for `zig cc` (see compile) |
| `--linker DRIVER` | `clang\|zig` | link driver (see compile) |
| `--sanitize LIST` | `LIST` | comma list of sanitizers for the C runtime and the emitted code (env PYSC_SANITIZE) |
| `--skip-check` |  | skip the type-checker preflight |
| `--checker CHECKER` | `pyrefly\|mypy\|pyright` | type-checker preflight (default `pyrefly`) |
| `--no-cache` |  | always recompile (env PYSC_NO_RUN_CACHE=1) |
| `--ffi MANIFEST` | `MANIFEST` | bind a typed extern manifest (TOML) and link its C sources; repeatable |
| `--allow-read PATH` | `PATH` | bake a read permission for PATH into the artifact (see compile --allow-read); repeatable |
| `--allow-write PATH` | `PATH` | bake a write permission for PATH into the artifact; repeatable |
| `--allow-net HOST[:PORT]` | `HOST[:PORT]` | bake a network egress permission for HOST[:PORT] into the artifact; repeatable |
| `--deny-exec` |  | bake a subprocess denial into the artifact |
| `--delegate NAME|DESCRIPTOR.toml` | `NAME|DESCRIPTOR.toml` | run through a foreign target descriptor instead of compiling with pyscriptc |
| `--kernel NAME[.loop]=DECORATOR` | `NAME[.loop]=DECORATOR` | inject a delegate kernel marker into the handoff source; repeatable |

### `verify`

```sh
pyscriptc verify SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--call FUNC` | `FUNC` | function to call on both sides, not the program entry |
| `--args ARGS` | `ARGS` | Python literal args list for --call (default `[]`) |
| `--input FILE` | `FILE` | feed FILE's bytes on stdin to both runs (default: an empty stdin, so input() sees EOF) |
| `--json` |  | print the receipt as JSON instead of text |
| `--timeout S` | `S` | seconds each run may take before it is a divergence (default 60) |
| `--program` |  | treat the directory as a program (see compile) |
| `--driver DRIVER` | `clang\|zig` | C toolchain driver (see compile) |
| `--target TRIPLE` | `TRIPLE` | cross-compilation triple for `zig cc` (see compile) |
| `--linker DRIVER` | `clang\|zig` | link driver (see compile) |
| `--skip-check` |  | skip the type-checker preflight |
| `--checker CHECKER` | `pyrefly\|mypy\|pyright` | type-checker preflight (default `pyrefly`) |
| `--no-cache` |  | always recompile (env PYSC_NO_RUN_CACHE=1) |
| `--oracle-version X.Y` | `X.Y` | use an oracle of that CPython minor instead of the pinned 3.14 (3.11 through 3.13; parity is then meaningful only for the subset both share) |
| `--ffi MANIFEST` | `MANIFEST` | bind a typed extern manifest (TOML) and link its C sources; repeatable |
| `--allow-read PATH` | `PATH` | bake a read permission for PATH into the artifact (see compile --allow-read); repeatable |
| `--allow-write PATH` | `PATH` | bake a write permission for PATH into the artifact; repeatable |
| `--allow-net HOST[:PORT]` | `HOST[:PORT]` | bake a network egress permission for HOST[:PORT] into the artifact; repeatable |
| `--deny-exec` |  | bake a subprocess denial into the artifact |

### `prove`

```sh
pyscriptc prove SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--bound N` | `N` | per-block loop activation bound (default 8); loops past it report incomplete, never silent |

### `assess`

```sh
pyscriptc assess SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--json` |  | print the assessment report as JSON |
| `--all` |  | print the full report without capping refusals (default top-3 per root cause) |
| `--island-engine ENGINE` | `ENGINE` | island engine to report the capability surface against (same syntax as compile --island-engine); when the engine carries a manifest, the report gains an engine capability section; also read from [tool.pyscriptc.island] engine |
| `--bench` |  | time CPython against native binary on compilable entry points and print ratio |
| `--verify` |  | run differential verify on compilable entry points and show receipt inline |
| `--call FUNC` | `FUNC` | function to call on entry points, not the program entry |
| `--args ARGS` | `ARGS` | Python literal args list for --call (default `[]`) |
| `--input FILE` | `FILE` | feed FILE's bytes on stdin to verify and bench |
| `--timeout S` | `S` | seconds each run may take (default 60) |
| `--program` |  | treat the directory as a program |
| `--driver DRIVER` | `clang\|zig` | C toolchain driver (see compile) |
| `--target TRIPLE` | `TRIPLE` | cross-compilation triple for `zig cc` (see compile) |
| `--linker DRIVER` | `clang\|zig` | link driver (see compile) |
| `--exclude PATH` | `PATH` | drop PATH (a file or directory, relative to the source) from the assessment; repeatable. Fixture trees, test venvs and generated code are the intended rows - they are not the app, and measuring them inverts the verdict |
| `--skip-check` |  | skip the type-checker preflight |
| `--checker CHECKER` | `pyrefly\|mypy\|pyright` | type-checker preflight (default `pyrefly`) |
| `--no-cache` |  | always recompile (env PYSC_NO_RUN_CACHE=1) |
| `--ffi MANIFEST` | `MANIFEST` | bind a typed extern manifest (TOML) and link its C sources; repeatable |
| `--allow-read PATH` | `PATH` | bake a read permission for PATH into the artifact (see compile --allow-read); repeatable |
| `--allow-write PATH` | `PATH` | bake a write permission for PATH into the artifact; repeatable |
| `--allow-net HOST[:PORT]` | `HOST[:PORT]` | bake a network egress permission for HOST[:PORT] into the artifact; repeatable |
| `--deny-exec` |  | bake a subprocess denial into the artifact |

### `audit`

```sh
pyscriptc audit SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--json` |  | print the envelope as JSON (default when several sections run) |
| `--assess` |  | include the assess section (default when no selector is given) |
| `--coverage` |  | include the fence-census section |
| `--imports` |  | include the import-lane section |
| `--config` |  | include the resolved-configuration section |
| `--infer` |  | include the checker-pin coverage section |
| `--bench` |  | assess section: time CPython against native on compilable entry points |
| `--verify` |  | assess section: run differential verify on compilable entry points |
| `--call FUNC` | `FUNC` | assess section: function to call on entry points |
| `--args ARGS` | `ARGS` | assess section: Python literal args list for --call (default `[]`) |
| `--input FILE` | `FILE` | assess section: feed FILE's bytes on stdin to verify and bench |
| `--timeout S` | `S` | seconds each assess-section run may take (default 60) |
| `--exclude PATH` | `PATH` | drop PATH from the assess section; repeatable |

### `coverage`

```sh
pyscriptc coverage SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--json` |  | print the report as JSON |
| `--fail-on FAIL_ON` | `blockers\|any` | exit 1 when root refusals (blockers) or any refusal (any) exist; default always exits 0 |

### `infer`

```sh
pyscriptc infer SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--json` |  | print the report as JSON |
| `--report` |  | print the inference coverage report: unannotated, pinned and unpinned parameters and the pin rate per module plus a tree total, plus the typing findings section (diagnostics only, no behavior change) |
| `--overlay FILE` | `FILE` | write the inferred annotations to FILE as a sidecar the user can apply |
| `--bridge BRIDGE` | `pyrefly\|own` | inference arm to run (default: pyrefly) (default `pyrefly`) |

### `config`

```sh
pyscriptc config SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--json` |  | print the resolved config as JSON |

### `explain`

```sh
pyscriptc explain CODE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--json` |  | print the entry as JSON |
| `--message LINE` | `LINE` | the raw fence line; the entry's message-keyed triggers pick the exact recipe |

### `imports`

```sh
pyscriptc imports SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--json` |  | print the report as JSON |
| `--reach FILE` | `FILE` | append the embedded-CPython reach share to a JSON file (the compat ledger reads it) |
| `--island-engine ENGINE` | `ENGINE` | island engine to report the capability surface against (same syntax as compile --island-engine); when the engine carries a manifest, imports gain an engine availability note; also read from [tool.pyscriptc.island] engine |

### `reduce`

```sh
pyscriptc reduce SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--predicate CMD` | `CMD` | shell command run on each candidate file; it exits 0 when the candidate still reproduces (the candidate path arrives in $PSC_SOURCE) |
| `--fence CODE` | `CODE` | shorthand: compiling still reports a refusal with this code |
| `--crash` |  | shorthand: compiling still raises a non-refusal error |
| `--timeout TIMEOUT` |  | seconds per --predicate command (default 120) |
| `--steps STEPS` |  | cap on removal attempts (default 10000) |
| `--print` |  | print the reduced source instead of writing FILE.min.py |
| `--json` |  | print the removal log as JSON |

### `build`

```sh
pyscriptc build FILE|DIR [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--script SCRIPT` |  | build only this console script; default every script |
| `--out-dir DIR` | `DIR` | write the binaries to DIR instead of <project>/build |
| `--driver DRIVER` | `clang\|zig` | C toolchain driver (see compile) |
| `--target TRIPLE` | `TRIPLE` | cross-compilation triple for `zig cc`, e.g. aarch64-linux-gnu.2.39; WASI builds use `--emit bin`: `wasm32-wasi-musl` emits a WASI preview1 module and `wasm32-wasi-p2` wraps it into a WASI 0.2 component (needs `wasm-tools` on PATH); `wasm32-wasip2` and `wasm32-wasip3` link components directly through the pinned wasi-sdk, no wrapper step. The WASI lane is native-only: embedded-CPython island code, subprocesses and dynamic loading are refused (env PYSC_TARGET) |
| `--linker DRIVER` | `clang\|zig` | link driver (see compile) |
| `--ffi MANIFEST` | `MANIFEST` | bind a typed extern manifest (TOML) and link its C sources; repeatable (see compile --ffi) |
| `--allow-read PATH` | `PATH` | bake a read permission for PATH into the artifact (see compile --allow-read); repeatable |
| `--allow-write PATH` | `PATH` | bake a write permission for PATH into the artifact; repeatable |
| `--allow-net HOST[:PORT]` | `HOST[:PORT]` | bake a network egress permission for HOST[:PORT] into the artifact; repeatable |
| `--deny-exec` |  | bake a subprocess denial into the artifact |
| `--fallback TIER` | `cpython` | route unlowered code to embedded CPython (see compile --fallback) |
| `--island` |  | alias of --fallback=cpython (see compile --island) |
| `--force-island` |  | route the whole program to embedded CPython (see compile --force-island) |
| `--strict STRICT`, `--no-strict STRICT` |  | promote compile notes to errors (see compile --strict) |
| `--warn[=SPEC]` | `SPEC` | print the human warning lines of a compile (default). The optional SPEC is a comma list selecting diagnostic families, repeatable and applied in order: `all` or `none` reset the base, a bare PS-code enables that family, `-PSxxxx` disables it (glue the value with =, e.g. --warn=-PS2007); a selection of only bare codes implies a none base, so --warn=PS2002 prints just that family (issue #2316). The report stream is machine data, not warnings, and stays complete either way |
| `--no-warn WARN` |  | silence every human warning line - shorthand for --warn=none |
| `--strict-modules NAMES` | `NAMES` | comma-separated module names whose notes promote to errors (see compile --strict-modules) |
| `--embed-python MODE` | `host\|bundle\|auto` | libpython embedded CPython links (see compile --embed-python) |
| `--embed-stdlib TRIM` | `safe\|minimal` | stdlib trim of a bundle (see compile --embed-stdlib) |
| `--bundle-exclude ROOT` | `ROOT` | import root a bundle does not carry; repeatable (see compile --bundle-exclude) |
| `--no-host-deps` |  | do not stage dependencies from compiler host site-packages (see compile --no-host-deps) |
| `--island-engine ENGINE` | `ENGINE` | island engine descriptor to use (see compile --island-engine) |
| `--embed-headers` |  | stage the runtime pack's CPython headers into a bundle (see compile --embed-headers) |
| `--onefile` |  | write each bundle as one executable; needs --embed-python=bundle (see compile --onefile) |
| `--strip-runtime` |  | strip the staged libpython of a bundle (see compile --strip-runtime) |
| `--allow-host-libpython` |  | accept a binary that links the build host's libpython (see compile --allow-host-libpython) |
| `--sanitize LIST` | `LIST` | comma list of sanitizers for the C runtime and the emitted code (see compile --sanitize) |
| `--debug-info` |  | emit DWARF debug metadata (see compile --debug-info) |
| `--debug[=WHAT]` | `WHAT` | print a compact stage table to stderr (see compile --debug) |
| `--debug-dir DIR` | `DIR` | write debug artifacts (ir.json, out.ll, cc.sh, summary.json) to DIR |
| `--timings` |  | print per-stage wall times to stderr (see compile --timings) |
| `--skip-check` |  | skip the type-checker preflight |
| `--checker CHECKER` | `pyrefly\|mypy\|pyright` | type-checker preflight (default `pyrefly`) |
| `-o PATH` | `PATH` | output path; defaults to the source stem |
| `--emit EMIT` | `ir\|mir\|llvm\|asm\|obj\|bin\|lib\|binding\|ext` | output artifact: ir (JSON IR), mir (textual MIR of the leaf slice), llvm (textual LLVM), asm, obj, bin (the executable artifact; required for a runnable WASI module or component), lib, binding or ext (a CPython extension module); default llvm |
| `--run` |  | compile a binary and run it; arguments after `--` go to the binary |
| `--print PRINT_WHAT` | `diagnostics` | print JSON instead of compiling: diagnostics is the coverage report; exit 3 on a refusal |
| `--args ARGS` | `ARGS` | Python literal list of arguments for --call, parsed with ast.literal_eval (default `[]`) |
| `--bridge BRIDGE` | `mypy\|pyrefly` | feed the checker's inferred-type map to the compiler so unannotated code compiles; needs mypy installed, or pyrefly for --bridge pyrefly |
| `--call FUNC` | `FUNC` | function the generated main calls |
| `--delegate NAME|DESCRIPTOR.toml` | `NAME|DESCRIPTOR.toml` | hand compilation to a foreign target descriptor (builtin: codon, micropython, mojo) |
| `--kernel NAME[.loop]=DECORATOR` | `NAME[.loop]=DECORATOR` | inject a delegate kernel marker into the handoff source; repeatable |
| `--program` |  | treat the directory as a program (`python -m pkg` parity): `__main__.py` is the entry point even when the directory has an `__init__.py`, and its modules are namespaced under the directory name |
| `--specializations` |  | print the specialization report after lowering: per @specialize-marked definition, the concrete copies the compiler emitted and the TypeVar substitution each copy took; exits 0 without linking |

### `logs`

```sh
pyscriptc logs [options]
```

### `telemetry`

```sh
pyscriptc telemetry ACTION [options]
```

### `doctor`

```sh
pyscriptc doctor [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--json` |  | print the report as JSON |
| `--logs` |  | print the audit-log path and its last lines instead of the environment report |
| `--telemetry[=VALUE]` | `disable\|enable\|status\|reset-id` | read or set usage-metrics consent (the telemetry command's operations) |

### `deps`

```sh
pyscriptc deps SOURCE [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--json` |  | print the report as JSON |
| `--frozen` |  | use the existing lock, never resolve |
| `--upgrade` |  | re-resolve to the newest allowed versions |
| `--offline` |  | no network: uv offline, cached wheels only |
| `--no-download` |  | classify from wheel tags only |
| `--cache-dir DIR` | `DIR` | cache root (env PYSC_CACHE_DIR, default ~/.cache/pyscriptc) |

### `embed`

```sh
pyscriptc embed fetch [options]
```

#### `embed fetch`

```sh
pyscriptc embed fetch [options]
```
| Flag | Value | Effect |
| ---- | ----- | ------ |
| `--platform PLATFORM` | `PLATFORM` | pack platform (default: this machine) |
| `--force` |  | re-download even when the pack is cached |
| `--pypy` |  | fetch the pinned PyPy runtime pack (the island engine's) |
<!-- /gen:flags -->

## Notes on `compile`

`--emit bin` and `--run` refuse mobile targets with `PS4101` (see `pyscriptc explain PS4101`).
When compilation stops on unsupported constructs, pyscriptc prints the root cause and counts the cascade (`and N more`) rather than printing every consequence.
Use `pyscriptc coverage FILE` to see every individual code.

`PYSC_CC`, `PYSC_LINKER` and `PYSC_TARGET` fill `--driver`, `--linker` and `--target` when the flag is absent; an explicit flag always wins. `PYSC_STRICT` is the ambient spelling of `--strict`: set it to promote compile notes to errors in every compile of the environment, and pass `--no-strict` to win over it. `--strict-modules` is the granular spelling: a comma-separated list of module names whose island notes promote to errors while every other unit keeps the tiered default - the migration-funnel posture, pinning strict on the modules already migrated. An explicit `--strict-modules` wins over `PYSC_STRICT` the same way `--no-strict` does; `--strict` and `--strict-modules` on one command line are an error.
The WASI triples of `--target` produce device-runnable artifacts rather than host binaries when `--emit bin` is present: `wasm32-wasi-musl` emits a preview1 module, `wasm32-wasi-p2` wraps it into a WASI 0.2 component with `wasm-tools`, and `wasm32-wasip2`/`wasm32-wasip3` link components directly through the pinned wasi-sdk. Without `--emit bin` the compile writes the default textual LLVM artifact. [mcu-wasi-hosting.md](mcu-wasi-hosting.md) covers which runtime fits which device class, the preopen filesystem contract and the host ABI the artifact expects.

## Notes on `infer`

Inference runs when the source needs it: every compile lowers the tree once with no bridge, and the pin engine runs only when a fence asks for a type the checker could prove (issue #1305). An unannotated parameter whose call sites all agree on one type lowers without the source being annotated; so does an unannotated local or return the engine can prove. A tree that needs no proof, and a tree fenced on something the engine cannot type, both lower once with no checker server started. The pins never override a written annotation; a parameter no pin reaches keeps its PS1001 fence.

The per-module call-site facts are cached under `~/.cache/pyscriptc/infer/` (the cache root moves with `PYSC_CACHE_DIR`), keyed on the module's own content hash, the compiler digest, the checker identity and the content hashes of the in-tree modules it imports from. A module whose key still matches contributes its stored call sites without a checker round trip, so a repeat compile of an unchanged tree pays the checker once, not once per compile. The pins are still reduced tree-wide from the merged per-module lists, so a cached fact can only contribute to the same all-or-nothing agreement the checker proved; it never widens what compiles. `PYSC_NO_INFER_CACHE=1` turns the cache off.

There is no `--infer` option any more and no `--no-infer`: the references do not offer an inference switch. The only disable path is the debug topic `PYSC_DEBUG=noinfer`, a developer bisect tool (not in `--help`); it records `infer.skipped = "disabled"` in `summary.json` so a run with the topic set is never silent.

## Notes on `verify`

Exit codes: 0 when every check matches, 1 on a divergence, 3 when the compiler refuses the program, 4 when no CPython 3.14 oracle is available.

The oracle is resolved from `PYSC_ORACLE` (an explicit path), `PYSC_ORACLE_DIR`, `python3.14` on PATH, `uv python find 3.14`, then the interpreter running pyscriptc.
It is probed before use: verify never compares a binary against the wrong interpreter.
Any CPython 3.14.x patch is accepted silently: the patch of the declared target is informational, so an oracle at 3.14.10 draws no warning against a 3.14.9 target.

An older oracle (3.11 through 3.13) is opt-in: `--oracle-version 3.12` names the minor, and `PYSC_ORACLE_ANY=1` accepts whichever older interpreter is around.
The run then warns that parity is meaningful only for the subset the two interpreters share, and the receipt records the oracle it ran against (its version, its minor and the subset-only flag).
A newer oracle (3.15) is refused.
The PS3001 refusal names the exact fix: `uv python install 3.14`.

Verify is a differential smoke test, not a proof.
It covers the paths the argv and stdin exercised in that run.
Code either compiles to native code or runs through embedded CPython (fallback mode), so a divergence is evidence to inspect, not automatically a compiler bug.

`--call` compares the call, not the module body: the compiled main runs the global initializers and then the function, so the oracle side hides the output of the module's top-level statements.

## Notes on `assess`

On a single script, assess reports whether it compiles fully, partly, or is refused, and `--bench` prints the measured speedup against CPython when an entry point exists.
On a library directory it inspects every module without needing an entry point.
On an application directory (one with `__main__.py` or `main.py`) it evaluates the whole package tree and prints the `[tool.pyscriptc.imports]` lines that route the unsupported imports to embedded CPython.
See [Config](config.md) for what those lines go into.

A class whose base does not lower is reported as a per-class demotion plan: one entry per refusal, naming the class, the base, the base kind (`island-defined`, `typing`, `enum`, `stdlib`, `cascade`) and the demotion the class takes on the island.
The `--json` report carries them under `demotionPlans`; the text report prints them as "Class demotion plans".
The plan is analysis: the fence stays a fence and the compile is unchanged.

## Notes on `coverage`

Needs no C toolchain.
The text view carries a capability line per definition: `native` (compiles), `fenced` (a rewrite clears it) or `island` (routes to embedded CPython).
The JSON has the same split under `capabilities.byFile` and `capabilities.totals`.

## Notes on `reduce`

The result is written to `FILE.min.py` beside the input; the input is never modified.
Exit code is 0 when the final variant still satisfies the predicate.

## Notes on `doctor`

`doctor` reports the type checker it found (argv, version, how it was resolved), clang and zig paths and versions, the cache and log directories, the default target, and the install shape (`wheel`, `tool`, `pipx`, `binary`, `source`).

The `toolchain:` line says whether a C toolchain resolves at all. When it does not, it carries the exact command that adds one to this install, shaped to the install shape: `uv tool install pyscriptc --with ziglang --force` for a uv tool environment, `pipx install "pyscriptc[zig]" --force` for pipx, `pip install ziglang` for a plain venv install. `doctor --json` carries the same command in `toolchain.fix`.
Paste this when filing an issue.

## Notes on `embed`

`embed fetch` downloads the runtime pack recorded in the runtime lock, verifies its sha256, and unpacks it under `~/.cache/pyscriptc/runtime/`.
A `--embed-python=bundle` compile without a cached pack names this command before downloading.
`--force` re-downloads a cached pack; `--platform` fetches for another machine.
The pack itself, its pinned versions and the licenses that travel with it are on [Runtime pack](runtime-pack.md).
