# Spike: CLIF/Cranelift dev-tier backend — containment probe (2026-12-19)

## Question
Does the emission fork stay contained, or leak into every lowering? And what
would the driver distribution actually look like?

## Finding 1: the seam already exists — the MIR lane

`src/pyscriptc/miremit.py` + `mirlower`: a strangler lane lowering the typed
IR to a value-shaped SSA 3AC MIR, then re-emitting LLVM byte-identical to the
direct emitter for the covered slice. This is exactly the seam a CLIF emitter
forks at — and CLIF is SSA too, so the CLIF lane is the NATURAL consumer of
the MIR (the LLVM lane is the one that has to re-slotify SSA back into
allocas for byte-identity!). The discovery inverts the expected difficulty:
CLIF emission from the MIR is architecturally cleaner than LLVM emission is.

## Finding 2: emission is contained

Raw LLVM opcode emission lives in ~10 modules, essentially all under
`emit/llvm/` (exceptions: binding.py, miremit.py — both emission-shaped by
design). The other ~179 compiler modules never speak LLVM. A second backend
does not leak into lowering — it forks at one directory boundary.

## Finding 3: the driver distribution is the real cost

Cranelift ships as Rust libraries, not binaries. The shape needed: a small
shim binary (cranelift-codegen + cranelift-object + cranelift-reader — reads
CLIF text, emits .o), ~200-400 lines of Rust, built per-platform and shipped
as a wheel like ziglang. This is a NEW artifact type in the project's
distribution: a Rust-built binary, with a Rust toolchain in the release
pipeline. Honest cost: a new build lane, not just compiler code.

## Finding 4: the wasm32 hole is real but doesn't matter for the dev tier

Cranelift cannot emit wasm32 — but the dev tier doesn't need it: the wasm
lanes (browser, WASI desktop, MCU) are output targets for shipped programs,
not iteration targets. Dev iteration happens on the host triple. The release
lane keeps LLVM for everything, so no target regresses. The two-backends
maintenance cost is bounded IF the MIR is the single input to both — the
lowering never forks, only the final emission dialect.

## Composition with the prebuilt-rt spike

Dev-tier compile, both spikes landed: MIR -> CLIF (fast, no -O2) + prebuilt
runtime objects + link. clang leaves the iteration path entirely; zig remains
as linker only (or even just `ld`/lld — smaller surface). Expected iteration
compile: well under the current ~1s warm, and cold ~= warm.

## Verdict
Feasibility CONFIRMED architecturally — better than the pre-spike estimate,
because the MIR seam already exists and emission is contained. The cost is
concentrated in: (a) extending mirlower coverage beyond its current slice
(the strangler lane's existing program), (b) the CLIF emitter itself
(mechanical dialect mapping, SSA-to-SSA), (c) the Rust shim + distribution
lane (new artifact type). NOT in this spike's scope but measurable next:
prototype the shim + emit CLIF for the mirlower-covered slice, compare
compile times and runtime performance on the probe corpus. Decision input
for ordering against the migration tail: the MIR lane is shared infrastructure
— everything that widens mirlower coverage feeds both byte-identity work
and this tier.
