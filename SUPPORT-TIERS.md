# Support tiers

The maintenance surface is the project's biggest long-term risk for a small team. This document makes the support contract explicit: what is tier-1, what is experimental, what is parked, and what each of those means in maintenance terms. The 0.13.0 rearchitecture epic ([#2337](https://github.com/sigilco/pyscriptc/issues/2337)) governs changes to this file — it is the freeze reference, and amending it mid-cycle requires an owner decision on the epic.

## Tier 1 — the supported core

| Platform | CI leg | Contract |
| --- | --- | --- |
| linux x86_64 (ubuntu-24) | unit shards, smoke, sanitizers | every merge green; regressions block |
| macOS arm64 (macos-26) | compile + smoke | every merge green; regressions block |

Tier-1 means: a byte-exactness or correctness regression on the platform is a release blocker, performance regressions are measured and reviewed on it, and every stage gate of the rearchitecture evaluates on it. Feature work that cannot keep tier-1 green does not merge.

## Experimental legs

| Platform | CI leg | What "experimental" means |
| --- | --- | --- |
| windows x86_64 (windows-2022) | compile + smoke | kept compiling and smoke-passing; semantic parity best-effort |
| windows arm64 (windows-11-arm) | compile + smoke | same; known island-runtime issues tracked in #2264 |
| WASI (wasm32-wasi) | cross-compile | the runtime falls back to system malloc (no windowed allocator); no threads; the platform gap list in the wasm reference applies |
| multitarget cross-compiles | link-time smoke | proves the emitted objects link for the target; says nothing about runtime behavior on it |

Experimental means exactly this: CI keeps the leg building and smoke-passing so the surface does not rot, but a semantic divergence on an experimental leg is filed, not blocking, and the fix is scheduled by priority rather than merged-at-any-cost. Promoting a leg to tier-1 requires the full unit suite running green on it in CI plus an owner decision.

## The 0.13.0 platform freeze

No new platform targets in 0.13.0. The rearchitecture touches object layout, allocation, and destruction — every platform multiplies the validation cost of each stage, so the platform set is frozen for the cycle. This freeze is the explicit scope line: proposals for new targets (new OS, new architecture, new libc) are parked until after the rearchitecture ships, however small the port looks.

## The ratchet: new surface retires surface

New compatibility surface requires retiring equivalent surface, recorded in the PR body. "Surface" means anything the project must maintain byte-parity for: stdlib module surface, platform-specific runtime paths, emission contracts, public compiler flags. The ratchet exists because surface grows monotonically otherwise, and every unit of it is a permanent maintenance tax on a small team. The PR body of a surface-adding change names what it retires or consolidates — most often an island-routed path subsuming a handwritten one, or a generated-rows family replacing per-function implementations.

## The island-first rule

The default answer to any new compatibility surface is island routing. A native implementation PR requires a receipt-criticality justification in its issue: which user-facing receipt, benchmark, or workload fails if the feature stays on the island. The reasoning, in one paragraph: the island is the surface-control mechanism. Every feature absorbed into island execution is surface the project never maintains natively — no emission paths, no runtime lowering, no byte-parity matrix entries of its own. The rows-as-data program is the second lever: generated data beats handwritten surface because it is regenerated, not maintained. Between the two, new handwritten surface should be the rare, argued exception.

## Parked lanes — reproducible state

Parked lanes are not abandoned; they are documented so a third-party contributor can pick them up cold. Each entry: current status, entry points, reproduction instructions.

### Browser selfhost (parked, must not rot)

The compiler running in the browser as a WASM payload, proven end to end in the playground. Entry points: `apps/web/` (the playground app), `docs/reference/browser-playground.md`, `src/pyscriptc/webcompiler.py` and `tests/test_webcompiler.py`. The lane matters beyond the playground: it is the foundation for cloud-edge deployment shapes (a compiler or compiled tooling running on edge workers). Reproduce: `pnpm --dir apps/web test` for the asset tests; the playground deploys the wasm payload built by the selfhost track. Status: functional proof complete; not a shipping product surface.

### WASM component model (parked)

The component-model emission backend, complementary to the core wasm evaluation. Entry points: `docs/reference/wasm-backend-evaluation.md` for the evaluation and the decision record. Reproduce: the evaluation document carries the probe inventory and the harness. Status: evaluated, not adopted; the backend decision is revisited when edge deployment becomes a product requirement.

### Mobile (parked)

Mobile form-factor shells of the compiler tooling. Status: exploratory only, no reproducible harness in-repo yet — the lane's first contribution should be exactly that harness.

## Amending this file

Tier changes, platform additions, lane unparking: owner decision recorded on the epic or its linked issues. Everything else — status updates, repro instruction fixes — is ordinary docs maintenance.
