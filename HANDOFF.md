# Typed-HIR migration — handoff to main thread

Branch `devin/hir-migration` in this worktree, 9 commits ahead of master. W1–W4 all landed and verified. Ready for review.

## Commits (oldest → newest)

- `362903cc` M1 mirlower typed consumption (tacc access layer)
- `99897d8b` M2 emit lane
- `a550d429` M3 restlower/ctfe/coro
- `cb98ee87` M4 lowerer reads+writes
- `ab576fe0` M5 the flip — construction stays typed end-to-end
- `8946ccd4` M6 pins+tmerge
- `e5ca51f0` W1 narrowing fix + W2 extra side-channel
- `25ac91af` W3 coro full typed conversion
- `f6ed439e` W4 access-layer fast paths + typed mir cost walker

## Verification (all green on head)

- corpus 20/20 byte-identical LLVM vs master — including binary_trees (W1 regression fixed)
- MIR byte-identical at 4k and 47k literals
- gates + compat_mir_flip 32/32
- async suites match master's exact pass/fail shape (5 failures in async_with/asyncgen_xunit are pre-existing on clean master — verified, not regressions)
- conversions retired: `node_to_dict`/`dict_to_node` cumulate to ~7ms in a 4k-literal compile — effectively zero outside serde boundaries. The core #1922 objective is met.

## Honest perf posture (the one rubric item not fully met)

Wall clock is parity-to-slightly-worse vs master: 0.56s vs ~0.48s at 4k literals; 5.1s vs 4.1s at 47k. The residual gap is access-layer dispatch spread across millions of `tacc`/`tget`/`thas` calls in the lowerer/mirlower walks. Closing it needs systematic direct-attribute thinning of hot paths — mechanical but wide. Recommend follow-up rather than merge blocker: the conversion retirement (the actual #1922 objective) is done.

## Bonus finding — possibly the biggest compile-perf issue in the repo

The `_reads_stdin` fold walk is quadratic in tree shape and dominates BOTH worlds at scale: ~3.9s of master's own 4.1s at 47k literals. Pre-existing, orthogonal to the migration. Prototyped fixes that do NOT work: naive identity memoization (reify re-copies roots → low hit rates) and `_module_closed` memoization (changes fold behavior — constants mutate during folding → stale verdicts → 2x slowdown). The correct fix is fusing the stdin detection into `_module_closed`'s single walk, or memoizing at the right granularity. Worth its own ticket.

## Merge guidance

The diff is wide (lowerer/mirlower/emit/coro/tirserde/tacc). Hold compiler-core PRs while reviewing/merging; non-compiler work (adapters, ffi lanes, runtime C) doesn't conflict. This closes #1922/#1774 — the last two v0.12.0 items — so it gates the release.

Not pushed anywhere — local branch only, reviewer decides whether to push.
