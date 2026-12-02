# Application receipts

One JSON document per scenario and host, answering: does this application compile, does the artifact behave byte for byte like pinned CPython 3.14, what ships, and what does it cost to start. Issue #1464. The harness lives in `benchmarks/app_receipts/`.

It is separate from the per-target probe receipts ([target-receipts.md](target-receipts.md)). Those are island-free single programs across the cross matrix. These are application scenarios that may use the island, a bundle and dependencies. The two share the oracle resolver, the target matrix and the measurement primitives of `benchmarks/harness.py`, and nothing else.

The harness is not part of the baseline gate. Its numbers have no repeated references yet.

```bash
uv run python -m benchmarks.app_receipts.run                        # every committed scenario
uv run python -m benchmarks.app_receipts.run DIR --variant native --iterations 10
uv run python -m benchmarks.app_receipts.run DIR --deps-site SITE   # a staged site directory
uv run python -m benchmarks.app_receipts.run --validate receipt.json
```

Receipts are written to `nightly/app-receipts/` (`--outdir`) as `<scenario>.<population>.json` plus a markdown summary `<scenario>.<population>.md`. Exit code 0 means every variant passed, 1 means a variant failed, 2 means an invalid scenario, document or command line. A variant with no runner on this host is reported and tolerated unless `--require-runner` is set.

## Scenario directory

A scenario is a directory with a `scenario.toml`. `scenarios/smoke/` is the reference example. Every path is relative to the scenario directory and may not leave it. Unknown keys are errors.

| key | meaning |
| --- | --- |
| `schema` | manifest schema, `1` |
| `name` | receipt name, `[a-z0-9][a-z0-9._-]*` |
| `description` | one line, optional |
| `source` | the source tree directory; it is copied before use |
| `entry` | the file or package directory to compile, relative to `source` |
| `lock` | optional `pylock.toml` or `uv.lock`; recorded by digest |
| `network` | true when preparing the scenario may download locked artifacts; omitted from the default scenario list unless `PYSC_NETWORK_TESTS=1` |
| `iterations` | samples per timed metric, default 5 |
| `timeout`, `compile_timeout` | seconds per program run (60) and per compile (600) |
| `inputs.args` | program arguments, given to the oracle and the artifact |
| `inputs.stdin` | file fed to stdin |
| `inputs.files` | files copied by name into the run directory before every run |
| `inputs.env` | extra environment; `PYTHONPATH`, `PYTHONHOME` and `VIRTUAL_ENV` are refused |
| `oracle.command` | default `["{python}", "{entry}"]`; starts with `{python}`, may use `{entry}` and `{source}`; `inputs.args` are appended |
| `expected.stdout` | file with the expected bytes, required |
| `expected.stderr` | file with the expected bytes, default empty |
| `expected.exit_code` | default 0 |
| `dependencies.site` | an already staged site directory; needs `lock` |
| `variants[]` | one per way of compiling |
| `variants[].name` | unique, same pattern as `name` |
| `variants[].compile` | extra `pyscriptc compile` arguments; `{source}`, `{scenario}`, `{repo}`, `{lock}` and `{deps}` are replaced. `-o`, `--emit`, `--out-dir`, `--run`, `--target`, `--print` and `--specializations` belong to the harness |
| `variants[].target` | a name or triple of the receipt target matrix for a cross build |
| `variants[].planes` | expectations: `requires_libpython`, `module_top_level`, `min_native`, `max_island`, `max_demoted`, `native` and `island` (definition names) |

## How a variant is measured

1. The oracle runs once, as `python -S -B`, with `PYTHONPATH` holding only the source copy and the prepared site directories. It never imports `site`, so no installed `site-packages` is visible to it; the `site` builtins (`exit`, `quit`, `help`) are absent too, so a scenario uses `sys.exit`. Its output has to reproduce `expected`. An oracle that is not CPython 3.14 is refused, including one passed with `--oracle`.
2. The variant is compiled with `--emit bin` from the source copy.
3. Artifact size, dependency payload size, the plane map and `requiresLibpython` are read from the files and the compiler's `.report.json`.
4. The artifact runs once and stdout, stderr and the exit code are byte-compared with the oracle. A bundle is expected to carry its dependency tree; a single-file host-libpython artifact cannot, so the prepared locked site is put on its `PYTHONPATH` for the run.
5. Only a matching variant is timed. Every sample is compared again.

Every run uses the same run directory path, recreated with the input files, a fresh `HOME` (so a onefile artifact extracts on every sample) and a minimal environment that inherits nothing but `PATH`. Output that depends on a temporary path, on the program path in `sys.argv[0]` or in a traceback, or on the clock cannot be an expectation.

## Status and failure kinds

A variant's `status` is `passed` or the kind of its first failure; `unsupported-runner` yields to any other failure. `failures` lists every finding with a detail line, local directories replaced by `<work>`, `<scenario>`, `<repo>` and `~`.

| kind | meaning |
| --- | --- |
| `dependency-failure` | the provider could not prepare the locked dependencies |
| `compile-refusal` | the compiler declined the program (exit 3, or a `PS` code) |
| `compile-error` | the compile crashed, timed out or produced no artifact |
| `oracle-mismatch` | the oracle did not reproduce the committed expectation |
| `run-failure` | the artifact could not start, timed out or died by a signal the oracle did not |
| `byte-mismatch` | stdout, stderr or the exit code differ from the oracle |
| `plane-expectation` | the plane map or `requiresLibpython` is not what the variant declares |
| `measurement-failure` | a measurement that should work failed, or an expectation could not be verified |
| `unsupported-runner` | this host cannot run the build, or has no pinned oracle |

## Document, schema version 1

`schema` is `pyscriptc.app-receipt` and `schemaVersion` is `1`. The validator is `benchmarks/app_receipts/schema.py`. It is strict about keys and checks the rules between fields (a passing row matched a verified oracle, an unmatched row has no timings, sample counts equal the iteration count, the population matches the host and runner, the summary counts the variants). The harness refuses to write a document that does not validate. Any change of shape or meaning bumps the version, with this page and the tests in the same PR.

Top level: `schema`, `schemaVersion`, `generated`, `commit`, `toolchain` (`pyscriptc`, `oracle`, `zig`, `clang`), `host` (`population`, `system`, `release`, `machine`, `cpuCount`), `scenario` (`name`, `description`, `manifestSha256`, `sourceSha256`, `lock`, `iterations`), `dependencies`, `oracle`, `variants`, `summary`.

Variant: `name`, `compileArgs`, `target`, `execution` (`runner`, `population`), `status`, `failures`, `compile`, `parity`, `metrics`.

Every measurement is an object with `status`: `measured` with its fields, or `unavailable` / `failed` with a `reason`. A missing number is never a zero.

| measurement | fields when measured |
| --- | --- |
| `dependencies` | `provider`, `distributions` |

A lock-backed scenario without `dependencies.site` uses the locked artifact provider: the same target-wheel selection, sha256 verification and exact wheel extraction as bundle staging. Its extension evidence `dependencyArtifacts` records every artifact filename, sha256, tag, per-distribution payload size and license-tree presence.
| `oracle` | `exitCode`, `stdoutBytes`, `stdoutSha256`, `stderrBytes`, `stderrSha256`, `matchesExpected` |
| `compile` | `durationMs` |
| `parity` | `stdout`, `stderr`, `exitCode` (booleans), `actualExitCode`, `firstRunMs` |
| `metrics.artifact` | `kind` (`file` or `directory`), `bytes`, `files` |
| `metrics.dependencyPayload` | `source`, `bytes`, `files`, `distributions` (uncompressed, from `lib/python*/site-packages`) |
| `metrics.planes` | `moduleTopLevel`, `native`, `island`, `demoted`, `functions`, `classes`, `nativeShare` |
| `metrics.requiresLibpython` | `value` |
| `metrics.coldStart` | `unit`, `samples`, `median`, `min`, `max`, `processCache`, `pageCache` |
| `metrics.memory` | `unit` (bytes), `method`, `samples`, `median`, `max` |
| `metrics.executedNativeShare` | `value`; `unavailable` until a measurer provides it |
| `metrics.extensions` | one measurement per extra measurer |

`nativeShare` is the static share of definitions in the plane map. It says nothing about which definitions executed.


## Backend-core scenario

`scenarios/backend-core/` is the mixed-plane application receipt. Its sqlite persistence and FTS5 workflow compile through the pyscriptc-sqlite FFI manifest across sibling modules, while YAML configuration, session-key handling and the framework-style dispatch boundary run on the island. The `native-core` variant links host libpython and runs against the prepared locked site; the `mixed-bundle` variant stages the locked PyYAML target wheel through the bundle artifact path. The sqlite amalgamation is not committed; run `uv run python packaging/adapters/pyscriptc-sqlite/fetch_vendor.py` once before compiling that scenario, as the network receipt job does.

## Hermes server-core scenario

`scenarios/hermes-server-core/` is the Hermes-facing server-core island receipt. It keeps sqlite persistence, retention and FTS5 search native through the pyscriptc-sqlite backend, while the Hermes server-core dependency closure runs on the island: ruamel.yaml 0.18.16 parses configuration, croniter 6.2.4 computes the next schedule instant through python-dateutil 2.9.0.post0/six 1.17.0, and snowballstemmer 3.1.1 normalizes search terms. The locked artifact site is the byte-checked dependency evidence; the scenario is a packaging and plane-boundary receipt, not yet a native Hermes offload claim. Third-party imports stay inside island functions so a framework-style module import does not demote the native entry point.

## Reading the numbers

`population` is `<system>-<machine>`, plus `-<label>` with `--host-label` and `+<runner>` under an emulator. Never merge two populations into one reference: use `--host-label` to keep two machines of one platform apart.

Cold start is the wall time of a fresh process with a fresh `HOME`, including spawn. The operating system's page cache is not dropped. `parity.firstRunMs` is the first launch of a freshly linked binary, which on macOS includes code signature checks; it is not one of the samples.

Memory is the peak resident set of the entry process: `wait4` rusage on macOS, a `VmHWM` sampler (built with clang) on Linux. Child processes are not counted. It is `unavailable` under an emulator, without clang on Linux, and on other platforms.

Dependency payload is `unavailable` when the artifact carries no `site-packages` tree. A onefile artifact is sized as the single file, and its payload is read from the staged bundle the compile leaves beside it.

## Extension points

`measure_scenario(..., extensions=Extensions(...))` takes three plug-ins, so dependency staging and scenario-specific evidence do not change the harness.

| extension | contract |
| --- | --- |
| `DependencyProvider.prepare(scenario, workdir)` | returns `PreparedDependencies`: site directories for the oracle, the distribution list, and extra compile arguments, compile environment and run environment. A staging pipeline implements this. Raises `DependencyError` |
| `PayloadReader(artifact)` | returns a `dependencyPayload` measurement, or `None` to defer. A reader of a staged dependency manifest goes here |
| `Measurer` (`name`, `measure(context)`) | runs on a matched variant; the result lands in `metrics.extensions[name]`, or fills `executedNativeShare` |

The built-in provider, `LockedSiteDirectory`, reads a directory that is already staged. It requires every importable entry to belong to a distribution the lock names at that version. It checks membership only: hash and RECORD verification belong to whatever staged the directory. It does not change what the compiler itself reads while bundling.
