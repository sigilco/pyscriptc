# T3 numeric tier retrospective: the buffer yes, the replica no

Owner decision 2026-11-28. This doc is the evidence record for killing the T3 numeric replication tier: what was built, what was measured, what was learned, and what direction replaced it. Tickets: #496 (ndarray, direction-updated), #497 (frame, killed), #1209 (Arrow adapter, reframed), #1236 (extension-module output mode, the adoption path), #372 (the IR buffer type, the substrate that continues).

## What was built

The `pyscriptc-ndarray` M1 pack (#496, closed 2026-11-23, PRs through #1353): a contiguous typed buffer backed by flat bytes, a numpy-spelled subset surface (array constructors, elementwise arithmetic, reductions, reshape, slicing, boolean masks), a conformance suite diffed against real numpy, a demo, and a speed receipt. Issue #497 planned the next tier up: `pyscriptc-frame`, a columnar frame over the ndarray buffer replicating a pandas subset, sized XL.

## What was measured

- **#1429: memory.** The pack holds about 820 MB where NumPy holds about 72 MB on the same 1M float64 arithmetic workload, roughly 11x, because the M1 buffers copy per operation.
- **#1430: the receipt measured the wrong thing.** The published speed figure timed whole processes, interpreter startup and import included. Timed inside the process, NumPy is faster on the same workload. The pack never beat NumPy at arithmetic; it beat it at process launch.
- **#1436: the import redirect was already a mistake.** The pack originally carried `replaces = "numpy"` so `import numpy` silently resolved onto the replica. That redirect was removed: silent substitution of the ecosystem's most important library is not a compat feature, it is a trap.

## What was learned

**The buffer primitive and the numpy product are different topics, and they have opposite verdicts.** A flat typed buffer the compiler can vectorize is infrastructure: the IR buffer type (#372), the runtime arithmetic in C, the data-ABI layouts. It serves every interop path below. The replicated numpy-spelled surface is a product, and a bad one: it forces users to change their imports, so no existing numeric code ports; it is measured against NumPy on every axis forever; and it is a permanent maintenance surface for a small project, replicating a library whose tuned kernel base is millions of lines.

**The parity contract is the moat, and replication dilutes it.** pyscriptc's defensible difference from Codon and Mojo is honest CPython parity. Every replicated library surface is neither CPython nor the real library: a third thing the project must design, document and support, and a divergence farm by construction.

**The market evidence agrees.** Codon is exactly the whole-replacement bet (whole-program compiler plus replicated library surfaces) and its adoption after years is negligible; Mojo retreated from the same position. Where usage actually exists is kernel acceleration inside the real ecosystem: Numba, Cython, mypy. Users keep numpy, keep CPython, and accelerate the hot leaf.

**Data ABIs are stable; compute APIs are not.** numpy/pandas/scipy expose no non-CPython compute C API. Arrow C Data / C Stream and DLPack are the vendor-neutral handshakes: Polars exposes `__arrow_c_stream__`, every columnar engine reads it. Interop at the data-ABI layer is zero-copy and commits the project to no one's object model.

**External evidence: the extension bundle is a moat.** An independent assessment of pyscriptc as an inference backend for a realtime-audio stack concluded it is not viable there today, and named why: it cannot bundle compiled extensions such as numpy/MLX/onnxruntime. That missing capability, interfacing with the real native cores rather than replacing them, is exactly the moat the replacement surfaces were a poor substitute for. The same assessment confirmed typed orchestration over a C ABI shim as the viable role.

## The direction that replaces it

**Positioning contract (owner, 2026-11-28): keep what you use, add the tool for added benefits, customize it if needed.** pyscriptc composes with the user's existing ecosystem instead of replacing any part of it. The user keeps CPython, keeps numpy and pandas, keeps the whole dependency tree, and adds one build step.

The numeric adoption paths, in order of availability:

1. **Island-side real numpy for coarse batch ops.** Works today with zero new surface. numpy users do not write per-element loops; batch operations dominate, so one marshalling boundary per batch is cheap precisely where numpy matters.
2. **The extension-module output mode (#1236).** Compile the hot kernel as a native extension importable from unmodified CPython. The adoption friction inverts: instead of a pyscriptc program struggling to use numpy, a numpy user accelerates a kernel without leaving anything.
3. **Data-ABI interchange seams (#1209).** Arrow C Data / C Stream over vendored nanoarrow, DLPack later, as the zero-copy exchange format for both directions. The adapter is the interchange seam for the two paths above, not the data plane for a native frame tier.

**Explicitly out of scope as a product target:** the self-contained small native binary doing numerics with no libpython and no host ecosystem. That user exists (edge deployments, numeric CLI tools, wasm) but is rare, is already served by Rust/C++/Go, and winning them by replication costs the parity-contract identity. The architecture stays extensible so that interop plus ecosystem effects can produce that option later without the project building a replacement surface to get there.

## Standing rules

- The shipped ndarray M1 pack is frozen at its current subset. Bug fixes are welcome; no surface growth toward numpy parity, ever.
- `import numpy` never resolves onto the pack again. The #1436 redirect removal is permanent.
- The buffer substrate (representation, arithmetic kernels, vectorization) continues as infrastructure under #372, #1209 and #1236.
- #497 is closed as killed. No pyscriptc-native frame tier in the pandas spelling, in any spelling, as a product.
