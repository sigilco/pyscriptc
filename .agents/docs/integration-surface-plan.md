# The integration surface: CLI consolidation and the pyscriptc SDK

Status: 0.13.0 priority #1 — user directive 2026-12-19. Changes how the compiler is integrated; everything else in the 0.13.0 wave builds on this surface.

Umbrella context: the tiered always-compiles ladder ([#2230](https://github.com/sigilco/pyscriptc/issues/2230)) is the strategy. This plan is the surface that makes the ladder consumable by humans and agents. Absorbs [#1756](https://github.com/sigilco/pyscriptc/issues/1756).

## Why now

The CLI has 16 commands and ~150 flags, with three parallel copies of the compile flag family (compile 32, build 23, run 17 — already diverged) and four overlapping analysis commands (assess/coverage/infer/imports). Every command and flag is a compat surface forever; accreting further before consolidating multiplies the migration cost of everything else in the ladder. The evidence base:

- **scriptc** (in-family): 4 commands. **tsn**: ~5, audit+explain first-class.
- **typescript-go**: Microsoft converged multi-mode tooling onto one entrypoint with modes as flags ("promote tsc to main entrypoint").
- **porffor**: `porf app.js` compiles+runs node-style — the zero-new-vocabulary fast loop.
- **perry** (11 commands): the warning — platform breadth inflates command count when differentiation is accidental.
- **esbuild/swc**: the schema is the product, the binary is one consumer — integrators pin the compiler in their own dependency tree; no stdout parsing, no PATH drift.

## Target command set: 7 commands, differentiated by output kind

The load-bearing test: each command answers a grammatically different question. Zero overlap means agents need no disambiguation rules — that is what makes it agent-shaped rather than merely short.

| command | output | intent |
|---|---|---|
| `build <file\|dir>` | an artifact | go-style positional polymorphism: file → single module, dir/pyproject → project mode. Absorbs `compile` + `build`; the ~20 duplicated flags unify once |
| `run <file>` | execution | **the fast-loop command** (porf precedent): compile-cached + execute, diagnostics on failure. The agent loop is `edit → run → edit` |
| `check <file\|dir>` | a verdict | compile diagnostics without artifact or execution — for servers/GUI/CI-sandboxed code that can't run in the loop. NEW capability (the odin gap) |
| `verify <file>` | behavioral proof | compile + both-worlds run + byte-diff in one invocation — the evidence milestone. First-class, not dev tooling: byte-evidence is the point of compiling Python exactly |
| `audit <file\|dir>` | analysis data | absorbs assess+coverage+infer+imports+config — sub-reports as flags, ONE machine-readable JSON envelope |
| `explain <code>` | documentation | already correct, unchanged |
| `doctor` | environment truth | absorbs `logs`; `telemetry`/`deps`/`embed` become doctor operations or SDK-only |

Casualty map: `compile` → `build` (alias shim, one release cycle). `coverage`/`infer`/`imports`/`config` → `audit` sections (alias shims). `reduce` → SDK + hidden `--dev` namespace. `logs`/`telemetry` → `doctor`. `deps`/`embed` stay accessible but leave the primary surface.

## The strictness flag family — designed once, now

Before strictness accretes into tsc-style flag sprawl: `--strict` (global notes→errors), `--strict-modules <list>` (landed in #2268), `--warn`/`--no-warn` for the middle. The naming family ships in one PR even where implementation phases in later.

## The SDK — the rustc layer

The SDK is the stable programmatic surface; compiler internals move freely underneath; the CLI degrades into a thin shim over it. This captures the cargo/rustc driver-model benefit without a hidden second binary.

```python
from pyscriptc import build, run, check, verify, audit

result = build("app.py", emit="bin", target="wasm32-wasi", strict="modules")
result.ok          # bool
result.notes       # structured audit stream — the SAME schema as audit's JSON envelope
result.artifact    # path
result.fences      # typed diagnostic records: code, span, message, rewrite hint
```

Design disciplines:

1. **One schema, two surfaces.** CLI `--json` output and SDK return types are generated from the same schema definitions. If they can drift, they will.
2. **esbuild/swc reproducibility mechanics**: consumers pin the compiler in their dependency tree; integration bugs become reproducible scripts, not environment descriptions. mypy.api is the in-Python precedent; ts.createProgram is the ecosystem-scale proof.
3. **Codemode composition**: agents write compile → inspect notes → respell → recompile → diff audit snapshots as scripts, without parsing stdout. The test harness's `compile_run` helpers are the informal v0 of this — the SDK formalizes what the house already does.

## Phasing for 0.13.0

1. **Schema first** (foundation): define the diagnostic/note/audit envelope schema; generate both the SDK types and CLI JSON from it. Everything else keys off this.
2. **SDK core**: build/check/run/verify/audit as functions over the existing compiler entry points. Thin, no behavior change.
3. **`check` command**: the new capability, small — compile pipeline stopping before codegen, diagnostics in the envelope.
4. **CLI consolidation**: build-merge, audit-merge, alias shims with deprecation pointers. One big-bang surface PR rather than piecemeal — the surface change is the unit of review.
5. **Strictness family naming**: flag surface in one PR even where profiles phase in later.
6. **Doctor consolidation**: lowest risk, last.

Non-goals: no config-file format invention (pyproject keys that exist stay; precedence is CLI > pyproject, documented); no hidden second binary; no plugin system (the python-shim/drop-in-runtime idea is parked as a spike — it becomes a thin SDK client anyone can write once the SDK exists).

## Interactions with the ladder epics

- [#2231](https://github.com/sigilco/pyscriptc/issues/2231) always-compiles audit stream: the notes stream IS the schema's diagnostic envelope — #2231 implements the producer side, this plan's schema is the transport. Do schema first so #2231 emits into it.
- [#2233](https://github.com/sigilco/pyscriptc/issues/2233) strictness API: the SDK keyword arguments are the API-first surface the issue asks for; the flag family is its CLI projection.
- [#2232](https://github.com/sigilco/pyscriptc/issues/2232) lowering rows: unaffected — orthogonal layer.
- The 7-command surface is where tier selection becomes user-visible: `--fallback`/`--island`/`--embed-python` remain flags on `build`/`run`, spelled once.
