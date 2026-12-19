# Plan: compiler distribution and the self-compilation program

Inputs: the five spike branches (wasi-parity, wasm-desktop-dist, browser-payload,
selfhost-inventory, win-arm64-release) + the vercel-labs/scriptc architecture study.
Framing question: how does the pyscriptc compiler tool itself reach users on every
desktop platform — and what does self-compilation buy beyond that?

## What scriptc actually does (the transplant candidates)

1. Compiler authored inside its own compilable subset, enforced continuously —
   self-hosting is a property the codebase never loses, not a migration program.
2. Bootstrap trivially: the compiler runs interpreted on its host runtime and
   compiles itself. No seed compiler chain.
3. CI: fixed-point rebuild split at the IR boundary (frontend byte-compares IR
   against the seed; emit links + probes the next generation).
4. Speed: bootstrap-seed artifact cache keyed by input hashes; committed PGO
   profile; self-compile budget as a first-class measured lane.
5. Distribution: per-platform npm optionalDependencies (os/cpu fields) — the
   esbuild/swc model. LLVM vendored per-platform as a peer package, never bundled
   into the compiler binary. No onefile packing anywhere.

## Track A — Windows compiler distribution (the immediate pain)

**A1. Nuitka upgrade probe — days, cheap, do first.**
Pin nuitka 4.4.x in the packaging group, rehearsal-dispatch, read the windows
legs. Hypothesis: 4.4.x has native Python 3.14 structure tables, so the broken
dynamic-extraction path (`nuitka.tools.quality` missing on cache miss) never
runs. Success = windows x86_64 builds green on a COLD cache (clear the
nuitka-dl cache key to force the probe — a warm-cache pass proves nothing).
Kill criteria: extraction still fails, or new 4.4.x regressions. Even partial
success here is a release-robustness fix for x86_64 independent of arm64.

**A2. windows-arm64 proper, after A1 — the clang/MSVC backend probe.**
The mingw64 gcc channel is x86_64-only (spike evidence). Probe: nuitka with
clang backend on windows-11-arm. Half-day. Plus the arch-detection fix already
spelled out in the spike branch (uname lies under Git Bash emulation — use
$RUNNER_ARCH). Do NOT invest here until A1 reads out.

**A3. WASM distribution of the compiler tool — adversarial probe.**
Naive reading of spike 2 says "wasm is the portability vector." Adversarial
check: the compiler is a subprocess-orchestrator (17 modules import subprocess;
it drives zig/clang externally). WASI preview1/0.2 has NO subprocess. So
wasm-distributing the compiler means the browser-playground shape: toolchain
in-process as wasm modules — i.e. the desktop wasm compiler IS the browser
kernel + wasmtime launcher. That makes A3 isomorphic to "ship the browser
playground as a desktop app" — bounded but real work (memfs persistence,
performance vs native subprocess, no LLVM-as-peer possible since everything
is wasm-in-process). Probe verdict BEFORE committing: compile-time overhead
of in-process wasm clang vs native (the browser payload receipt has numbers:
warm compile 0.6s ex-debounce — probably acceptable). The honest position:
A3 is a fallback if A1+A2 both fail, not a primary lane.

## Track B — self-compilation probes (adversarial, with/without architecture change)

**B1. Without architectural change — the brute-force feasibility probe.**
Take the single most-native critical module cluster and attempt compile;
classify the first hard fences. Question: is the residual surface
death-by-thousand-cuts (thousands of distinct shapes → brute force impossible)
or few dominant families (regimented patterns → mechanical program)? The
inventory already hints: top-10 modules are 0% native but the fence FAMILIES
are repetitive (dict-shaped IR access, registry dispatch). Deliverable: fence
family histogram across the top-10 modules, costed per family.

**B2. With minimal architectural change — the migration-tail estimator.**
Spike 5's key finding: the self-hosting critical path IS the typed-migration
construction-purity tail. Probe: classify how many of the 3,863 fences are
dict-shape-driven (would fall with migration completion) vs genuinely dynamic
(need redesign). This is an estimation spike over the assess json + targeted
module reads — cheap, decisive for sequencing.

**B3. The ratchet gate — cheapest scriptc transplant, do regardless.**
CI gate: compiler code changed in a PR must remain native-compilable
(assess-diff: native share never decreases). Prevents backsliding while the
migration tail completes. Adversarial check first: measure how much of the
CURRENT diff traffic violates it — if everything violates, the ratchet starts
as informational-only. Scriptc lesson applied: self-hosting is preserved
prospectively long before it's achieved retrospectively.

**B4. LLVM/zig-as-peer feasibility — the esbuild/swc end-state probe.**
Today zig already ships as a pip extra wheel (`pyscriptc[zig]`); pyrefly as a
wheel. Inventory what a self-compiled compiler needs at runtime: subprocess
to zig (compile+link), pyrefly (check), wasm toolchain pieces. Probe questions:
does subprocess lowering in the subset suffice for zigshim's exact usage
(argv arrays, env, pipes)? What does the pip/uv packaging look like when the
compiler is a native binary per-platform — uv tool install with platform
wheels? Deliverable: the packaging design sketch + the subprocess gap list.

## ROI ordering

**Short (weeks)**: A1 nuitka probe (fixes x86_64 robustness regardless);
B3 ratchet informational; B2 estimator. Total cost ~2-3 probe-days, decisive
information for everything downstream.

**Medium (quarter)**: migration-tail completion — ALREADY the planned
post-release program; spike 5 proved it is simultaneously the self-hosting
unblock. This is the highest-leverage item in the whole plan and it's not new
work. A2 arm64 probe in parallel. B1 brute-force feasibility answers whether
anything beyond the migration tail needs bespoke work.

**Long**: scriptc end-state — native compiler per platform, zig/LLVM/pyrefly
as peer wheels, no nuitka anywhere, fixed-point CI as the shipping gate.
Distribution becomes boring. Browser payload shrinks as a side effect (the
kernel IS the compiler). Only commit after B1+B2 readouts — if brute-force is
impossible AND migration-tail insufficient, the honest verdict may be that
self-compilation stays partial and nuitka/wasm remain the vehicles forever.

## What NOT to do
- No big-bang compiler rewrite into the subset — the subset evolves toward the
  compiler's needs (lowering leverage) rather than the compiler moving all at
  once.
- No WASM compiler distribution as the primary lane — it's the fallback shape,
  and it forecloses LLVM-as-peer (everything wasm-in-process).
- No investment in windows-arm64 onefile until A1 reads out.
