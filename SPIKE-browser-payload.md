# Spike: browser payload minimization (2026-12-18)

## Measured composition (this spike's numbers, uncompressed)

| asset | compressed | uncompressed | code section | data section |
|---|---|---|---|---|
| clang22.zst | 10.66 MB | **36.0 MB** | 29.3 MB | 6.5 MB |
| lld22.zst | 6.07 MB | 19.1 MB | 16.8 MB | 2.2 MB |
| runtime tar | 1.11 MB | 3.6 MB | — | — |
| pyscriptc-web (the actual compiler) | **0.46 MB** | 2.8 MB | — | — |

The compiler itself is 2.4% of first-activation transfer. The toolchain is 87%.

## New finding: the clang frontend is dead weight in the browser flow

`toolchain-worker.js` invokes clang exactly once per compile, always as:
`clang -cc1 -emit-obj -triple wasm32-wasip1 -O2 -x ir input.ll`

Input is **always LLVM IR** (`-x ir`), output always a wasm object. Therefore
inside the 29.3 MB code section, three entire subsystems are never exercised:

1. **the clang C/C++ frontend** — lexer/parser/sema/AST, historically roughly
   half of clang-the-binary
2. **every non-WebAssembly LLVM backend** — X86/ARM/etc codegen, asm parsers,
   object writers
3. **the clang driver** — the browser bypasses it with `-cc1` directly

The wasm-backend-evaluation doc priced "emit a wasm object" as *writing a new
code generator* — but that row assumed bypassing LLVM. The sharper lever
keeps LLVM and shrinks the artifact: the browser needs `opt` + wasm-only
`llc`, not clang. A wasm-backend-only, frontend-less build is a **build-config
project** (`LLVM_TARGETS_TO_BUILD=WebAssembly`, no clang), not a compiler
project — pyscriptc's codegen does not change at all. Plausible outcome
(based on the section math): 36 MB → 8–14 MB uncompressed, 10.7 → ~3–5 MB
compressed, with the optimization pipeline preserved via `opt`.

## Lever audit (vs the evaluation doc's list)

- **Asset splitting / warmup: ALREADY DONE.** `warmCompilerModules` fires
  clang+lld downloads in the background the moment the toolchain worker
  boots; the frontend compile overlaps the clang transfer. `ready` is not
  gated on clang. Remaining gap: first-compile-still-waits if the user hits
  run instantly — intrinsic, not fixable by splitting.
- **Caching: partially done** — Cache API in the worker; verify preload
  hints on the playground page (cheap win if absent).
- **Compression: marginal.** zstd already applied; brotli-11 would shave
  perhaps 10–15% off 10.7 MB — small vs the composition lever.
- **Direct wasm emission: unchanged verdict** — still a rewrite, still
  refused by the evaluation.

## Verdict
Ordered by bytes-per-effort: (1) the **llc-shaped artifact swap** is the
lever — biggest byte win, bounded build work, zero compiler work, and it
de-risks the evaluation doc's 5 MiB-savings precondition for ever
revisiting direct emission; (2) preload hints/service-worker — hours;
(3) brotli — marginal. Concrete next step: a wasm-only LLVM+llc build in CI
(many-hours compile, one-time), then a compile-receipt diff proving the
wasm object output is bit-identical through the same link.
