# pyscriptc wasm island (issue #2068)

The two-component island for wasm32-wasi output: untyped python running
inside a wasm32-wasi CPython component, crossed through the component
model. This is the only shape an island can have in the wasm lane - a
native libpython cannot embed inside a wasm module - and the in-process
island remains the native lane's answer.

## What is here

- `island.wit` - the crossing vocabulary: scalars, str, bytes and flat
  scalar lists by value; everything else as an owned `pyobject` resource;
  exceptions as typed `error-info`. Mirrors `ps_island.c`'s marshalling
  vocabulary exactly; resource drop is the free operation.
- `island_impl.py` - the island implementation, running inside
  componentize-py's embedded CPython (3.15.2, wasi-sdk clang 23.1).
- `build.sh` - reproducible component build (docker or host, pin
  componentize-py v0.26.0). Produces `island.wasm` (~17 MB).
- `validate/` - a caller component exercising every crossing shape,
  composed with the island by `wasm-tools compose` and run under
  wasmtime 50. Verdict on 2026-12-18: ALL PASS, 7.8 us per crossing
  python-to-python.

## Scope - the spike walls, verbatim from the #2068 verdict

- **Pure-python dependencies only.** The wasm32-wasi build carries no
  threads and no dynamic native-extension loading; deps with C parts or
  threading are out of scope by construction.
- **Composition is static and ahead-of-time** (`wasm-tools compose`):
  the artifact ships one composed component, 18+ MB. There is no dynamic
  linking in wasip2 today.
- **Browser/edge hosting is unproven** for an interpreter-sized component
  and is a non-goal here.

## The remaining lane

This slice is the island component itself - the side of the boundary that
runs untyped python. The lane's remaining slices, in dependency order:

1. **Emitter slice** - the wasm-shaped emitter emits component-model
   imports of `pyscriptc:island/ops` at the island call sites instead of
   `ps_island_*` calls. Blocked on the typed-HIR migration landing (the
   emit lane is mid-migration).
2. **Pack-time composition** - `wasm-tools compose` wired into the wasm
   pack step so a compiled program that uses the island ships as one
   composed component.
3. **Conformance parity** - the native island test suite ported onto the
   composed shape; the crossing semantics are identical by construction,
   so the conformance target already exists.
