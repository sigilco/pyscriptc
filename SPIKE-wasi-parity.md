# Spike: WASI parity battery (2026-12-18)

## Question
Can the win-parity probe corpus measure cross-platform parity through the
platform-independent wasm artifact — and what does it measure today?

## Method
`scripts/wasi_parity.py`: same 18 probes, same pinned CPython oracle,
byte-compare. Compiles each probe once to wasm32-wasi-musl, executes under
wasmtime v50 with the case directory preopened. Failures are classified not
skipped — COMPILE-FAIL/DIFF rows are the parity data.

## Result: 16/18 byte-exact on first measurement

```
OK           arith strings containers jsonuse mathuse exceptions classes
OK           dataclass comprehension fileio ospath reuse fstring pathlibuse
OK           argv bigmix
COMPILE-FAIL threads   — honestly fenced: "the wasm32-wasi-musl target has no
                         working pthreads" (the documented boundary, correctly
                         a compile error rather than a runtime surprise)
COMPILE-FAIL randomuse — REAL BUG: ps_rand.o references undefined `clock` at
                         wasm-ld time. The WASI musl surface lacks clock(3);
                         the runtime object needs the clock_time_get spelling.
```

## Verdicts
1. **The instrument works and is cheap** — full battery in ~4 minutes
   locally, dominated by compile time. The platform-independent artifact
   means one compile serves every host OS: write-once is measured directly,
   not inferred.
2. **16/18 of the language-surface corpus is byte-exact through WASM today**
   — including fileio, pathlib, argv, json, dataclasses, exceptions.
3. **Two rows, both informative**: threads is the documented fence behaving
   correctly; randomuse is a genuine runtime-port bug the battery caught on
   its first run — exactly its purpose. Small fix: ps_rand needs the WASI
   clock spelling.
4. **Next steps if adopted**: CI leg mirroring the wasm smoke (wasmtime is
   already cached there); the same battery runs unmodified on windows/macos
   wasmtime for the cross-host matrix.

## Cost evidence
Full local run: 18 compiles + oracle records + wasmtime runs in one command.
