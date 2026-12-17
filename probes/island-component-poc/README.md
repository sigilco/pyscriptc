# wasm component-model island PoC (issue #2068)

Hands-on proof of the two-component island shape: a wasm32-wasi CPython
(componentize-py v0.26.0, embedded CPython 3.15.2) exports the island
interface (`island.wit`); a caller component imports it; `wasm-tools compose`
links them statically; the composed component runs under wasmtime 50.

Build and run (needs docker, wasmtime >= 50, wasm-tools):

```bash
# in a directory with the four files plus a componentize-py binary at /cpy
docker run --rm -v $PWD:/work -w /work ubuntu:24.04 /cpy/componentize-py \
    -d island.wit -w island componentize island_impl -o island.wasm
docker run --rm -v $PWD:/work -w /work ubuntu:24.04 /cpy/componentize-py \
    -d cwit -w caller componentize caller_impl -o caller.wasm
wasm-tools compose caller.wasm -d island.wasm -o composed.wasm
wasmtime run --invoke 'run()' composed.wasm
```

The caller world file layout: `cwit/caller.wit` plus `cwit/deps/pyscriptc-island.wit`
(a copy of island.wit). Result on 2026-12-17: every check PASS — see the
verdict comment on issue #2068. The one implementation trap: componentize-py
result types take the bare value on the success path (raise `Err(...)` for
the error case); returning `Ok(...)` wrappers panics the marshalling runtime.
