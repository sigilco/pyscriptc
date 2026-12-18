# Spike: self-hosting status and path (2026-12-18, fresh measurement)

## Method
Regenerated the inventory on current master:
`uv run pyscriptc assess src/pyscriptc --json --skip-check` +
`packaging/wasm/build_selfhost_inventory.py` — committed inventory refreshed
in this branch.

## Numbers (browser kernel, 133 modules)

| metric | stored baseline | fresh | delta |
|---|---|---|---|
| native definitions | 827/2702 (30.6%) | 827/2702 (30.6%) | **0** |
| fences | 3,893 | 3,863 | −30 (noise) |
| fully-native modules | 6 | 6 | 0 |
| requires libpython | — | **true** | — |

## Finding 1: a week of lowering work moved self-hosting by zero

The hermes-census lowering train (stdlib lowerings, dynval truthiness, dict
constructors, callable fold — five merges this week) did not move the
self-hosting share at all. **The earlier assumption that self-hosting rides
the user-program leverage train is wrong.** Those lowerings serve shapes in
compiled user programs; the compiler's own code uses different shapes
(registry dispatch, dict-shaped IR nodes, dynamic construction). Self-hosting
is its own program.

## Finding 2: the critical path is concentrated and totally native-empty

Top-10 fence-heavy modules — 1,516 of 3,863 fences (39%), **every one at 0%
native definitions**:

```
356  pyscriptc.coro            167  pyscriptc.emit._ir
163  pyscriptc.tirserde        151  pyscriptc.restlower
132  pyscriptc.emit.llvm._exprs  126  pyscriptc.lower
125  pyscriptc.lower._core     124  pyscriptc.emit.llvm._ndarray
119  pyscriptc.emit.llvm._stmts  113  pyscriptc.ctfe
```

This is the heart of the compiler: coroutine lowering, IR emission, the
typed-IR serde, the restlower registry, ctfe. There is no long-tail path
around them — a self-hosted compile exercises exactly these modules.

## Finding 3: the gate is the same surface as the migration tail

The fence-heavy modules are precisely the ones manipulating the IR as
dynamic dict shapes — the typed-HIR migration's unfinished construction-purity
tail (the stage-2 fixpoint lane finding). Self-hosting critical path and
migration completion are **the same program**: finish the typed migration in
coro/emit/tirserde/restlower, and the dominant fence families (dynamic-shape
reads, registry dispatch over dict nodes) fall with it.

## Verdict / sequencing
1. Finish the construction-purity migration tail first (already the planned
   post-release program) — it is simultaneously correctness-debt retirement
   AND the self-hosting unblock. Measure with this inventory as the
   regression-visible metric.
2. Then re-measure: the inventory regen ritual works and is cheap-ish
   (minutes); wire it as a tracked receipt like the compat census.
3. `requiresLibpython: true` means even a fully-native compiler still links
   the CPython island today — the zero-island browser path needs the island
   uses (setuptools-style fallback, ctfe dynamic cases) audited separately.
   Not blocker-ordered; measure after step 1.
4. Realistic threshold is not 100%: only the modules a compile exercises
   matter, but that set IS the top-10 — there is no shortcut subset.
