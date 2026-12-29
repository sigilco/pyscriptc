---
title: Direct WASM backend evaluation
description: Cost and payoff assessment for emitting WASM without the browser LLVM toolchain.
---

# Direct WASM backend evaluation

Issue [#1522](https://github.com/sigilco/pyscriptc/issues/1522) asked whether pyscriptc should replace the browser compiler's WASM clang/lld stage with a direct IR-to-WASM backend.
The evaluation conclusion is no for the current browser milestone: a direct final-module backend is a second compiler backend plus a nontrivial linker, while the measured warm compile path is already inside budget.
A narrower wasm-object emitter is the only worth revisiting later, and only after the compiler-kernel work in [#1521](https://github.com/sigilco/pyscriptc/issues/1521) has a clearer self-hosting boundary.

## Measured baseline

The current browser lane uses the existing LLVM emitter, a pinned wasm-only LLVM ir2obj 22 artifact, pinned wasm-ld 22, and prebuilt runtime objects.

| Measure | Current value | Source |
|---|---:|---|
| Compressed first activation estimate | 20.5 MiB | `wasm-compiler-payload-receipt.json` |
| Compressed ir2obj asset | 5.67 MiB | browser asset manifest |
| Compressed lld asset | 5.79 MiB | browser asset manifest |
| Compressed runtime object pack | 1.35 MiB | browser asset manifest |
| Production warm edit-to-output | 1.313 s, including 0.700 s debounce | `wasm-compiler-live-preview-receipt.json` |
| Warm compile+run budget | 3 s target, 7 s hard cap | WASM compiler spec |

The payload motive is real: ir2obj plus lld contribute about 11.5 MiB, roughly half of estimated first activation transfer.
The latency motive is weak for warm editing: excluding debounce, the measured compile/link/run pipeline is already around 0.6 s in the live-preview receipt.
The largest user-facing cost is first activation transfer, not warm instruction selection.

## What direct emission must replace

A direct backend does not replace only clang's final instruction-selection step.
The current LLVM emitter owns about 5.7k lines of backend area code under `src/pyscriptc/emit/llvm/`, plus shared emitter helpers.
It lowers pyscriptc IR operations, runtime calls, object layout, strings, containers, exceptions, generators, numeric behavior, printf-style output, target ABI details, and exported entry shape into LLVM IR.
LLVM then performs legalization, instruction selection, register allocation, relocation generation, optimization, and object emission.

wasm-ld is also doing real work.
The browser link currently combines the generated object, the WASI CRT, and 51 prebuilt pyscriptc runtime objects, then lays out memory, resolves relocations, builds the indirect function table, applies the stack and memory limits, and produces the final command module.
A direct final-module backend must reproduce enough of that linker behavior even if its code generation is correct.

The MIR lane is not a ready replacement.
`mir.py`, `mirlower.py`, `miremit.py`, `mirprint.py`, and `mirverify.py` are a leaf-slice compiler experiment of roughly 5.8k lines, not a complete backend for the browser-supported Python subset.
They do not cover the same runtime surface, object model, exception surface, or wasm linking contract.

## Options

| Option | Payload effect | Compiler work | Verdict |
|---|---|---|---|
| Keep the LLVM ir2obj+lld artifacts | None | None | Correct default now |
| Emit a wasm object, keep wasm-ld | Can remove ir2obj's 5.67 MiB asset | New code generator plus wasm object symbols, relocations, data, tables, and linking metadata | Revisit only as a bounded prototype |
| Emit a final wasm module | Can remove ir2obj+lld's 11.46 MiB | Object generation plus linker memory layout, relocation resolution, CRT/runtime composition, tables, and exports | Not justified now |
| Emit LLVM bitcode instead of text | No meaningful asset reduction | Requires LLVM bitcode writer and still needs LLVM instruction selection | Dead end for this goal |
| Optimize the current lane | Incremental | Asset splitting, caching, warmup, and payload discipline | Preferred near-term lane |

## Adversarial assessment

The direct backend sounds aligned with self-hosting because it removes external clang, but it does not remove an external runtime contract.
The compiler still depends on the C runtime objects, WASI CRT behavior, memory layout, and linker semantics unless those are also redesigned.
That makes the first direct-backend version a parallel implementation of the riskiest part of the compiler, contrary to the browser milestone's architecture constraint.

The correctness cost is also asymmetric.
LLVM gives the project mature wasm instruction selection and object emission for free; a hand-written backend must prove the same behavior through the probe matrix, differential tests, runtime ABI tests, browser smoke, and performance receipts before it can replace even one clang invocation.
A bug in relocation or layout can produce corrupt modules rather than clean compile errors.

The strongest argument for direct emission is first-load size, but that can be attacked first with lower-risk work: payload pruning, more aggressive asset splitting, cache reuse, compilation warmup, and eventually kernel self-hosting.
The strongest argument against it is not implementation difficulty alone; it is that the project would carry a second backend before the first compiler kernel has been isolated enough to self-host.

## Re-entry criteria

Reconsider a bounded wasm-object emitter only when all of these are true:

1. The browser compiler payload still needs at least 5 MiB of savings after cheaper payload work.
2. The kernel module boundary is explicit enough that the backend can be self-hosted rather than forever Pyodide-hosted.
3. A prototype can compile a numeric leaf function to a valid wasm object and link it with the unmodified wasm-ld/runtime pack.
4. The prototype carries object-format tests for symbols, relocations, data segments, indirect calls, memory limits, and WASI entry shape.
5. The full differential/probe/browser matrix can run against both LLVM and direct-object lanes without weakening existing refusal diagnostics.

Until then, the direct backend is deferred as a strategic option, not accepted as the next implementation lane.
