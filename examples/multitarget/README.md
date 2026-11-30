# Multi-target examples

One annotated program, three deployment tiers, verified end to end.
The rule behind all of them (issue #496): the compiler never
replicates a platform; it emits compatible output for the toolchain
that already owns the platform.

| Tier | Command (repo root) | Expected output |
| --- | --- | --- |
| CPU server | `uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin -o /tmp/ingest_server && /tmp/ingest_server` | `temp:critical`, `humidity:warn` |
| MCU / gateway (WASI p1) | `uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin --target wasm32-wasi-musl -o /tmp/ingest_wasm.wasm && wasmtime /tmp/ingest_wasm.wasm` | same |
| MCU / component (WASI 0.2) | `uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin --target wasm32-wasi-p2 -o /tmp/ingest_p2.wasm && wasmtime /tmp/ingest_p2.wasm` | same |
| GPU host (extension module) | `mkdir -p /tmp/ib && uv run pyscriptc compile examples/multitarget/kernels.py --emit binding -o /tmp/ib/kern && uv run python examples/multitarget/gpu_host.py /tmp/ib` | three `score=`/`clamped=`/`level=` lines, then `gpu tier: 2 windows over 3 readings` |
| External native runtime (FFI) | `uv run pyscriptc compile examples/multitarget/ffi_accel/kern.py --ffi examples/multitarget/ffi_accel/ffi.toml --emit bin --run` | `dot(a,b) = 20.0`, `scored 4 windows, max 20.0` |

## Files

- `ingest_logic.py` -- the shared typed core. Compiles unchanged to a
  native binary and to both WASI targets; the same source under
  CPython prints the same lines.
- `kernels.py` -- numeric kernels with binding-compatible signatures;
  the GPU tier loads them through the generated ctypes loader.
- `gpu_host.py` -- the GPU tier host: compiled kernels as a C-ABI
  shared library in process, next to the service's own torch/JAX/CUDA
  code (which stays untouched -- that is the seam, not a GPU backend).
- `ffi_accel/` -- the FFI seam: a typed TOML manifest binds an external
  native runtime (stubbed here; a real GPU adapter swaps the shim's
  bodies for the vendor API) and the linker statically links it.

## Binding surface note

The first-cut ctypes binding covers `int`, `float` and `bool`
parameters and `int` / `float` / `bool` / `None` returns, so
`kernels.py` exports cleanly while container-shaped functions (`list`
in, `dict` out, or `str` anywhere) stay host-side until the str/bytes
C ABI is stabilized -- `kernels.py`'s `score` exports,
`ingest_logic.py`'s `classify` does not. Compile with `--debug` to see
the `binding: N exported, M skipped` line naming the counts.
