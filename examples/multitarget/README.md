# Multi-target examples

One annotated program, several deployment tiers, every leg verified end
to end. The rule behind all of them (issue #496): the compiler never
replicates a platform and never invents one. Each tier reaches the
ecosystem library or the runtime that already owns that platform, and
the example links or loads the real thing.

| Tier | What it reaches | Command (repo root) | Expected output |
| --- | --- | --- | --- |
| CPU server | the native toolchain | `uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin -o /tmp/ingest_server && /tmp/ingest_server` | `temp:critical`, `humidity:warn` |
| MCU / gateway (WASI p1) | the real wasmtime runtime | `uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin --target wasm32-wasi-musl -o /tmp/ingest.wasm && wasmtime /tmp/ingest.wasm` | same |
| MCU / gateway (WASI 0.2) | the real wasmtime runtime, component | `uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin --target wasm32-wasi-p2 -o /tmp/ingest_p2.wasm && wasmtime /tmp/ingest_p2.wasm` | same |
| MCU / gateway (embedded host) | the runtime as a library | `uv run pyscriptc compile examples/multitarget/ingest_logic.py --emit bin --target wasm32-wasi-musl -o /tmp/ingest.wasm && uv run --with wasmtime python examples/multitarget/wasi_host/host.py /tmp/ingest.wasm` | same |
| GPU host | real numpy, in process | `mkdir -p /tmp/ib && uv run pyscriptc compile examples/multitarget/kernels.py --emit binding -o /tmp/ib/kern && uv run --with numpy python examples/multitarget/gpu_host.py /tmp/ib` | the kernel lines, then `numpy agrees on every value: True` |
| External native runtime (FFI) | the real system SQLite | `CPATH=/opt/homebrew/opt/sqlite/include LIBRARY_PATH=/opt/homebrew/opt/sqlite/lib uv run pyscriptc compile examples/multitarget/ffi_sqlite/kern.py --ffi examples/multitarget/ffi_sqlite/ffi.toml --emit bin --run` | `hello from sqlite` |
| External native runtime (FFI) | the real OpenMP runtime | `uv run pyscriptc compile examples/multitarget/ffi_omp/kern.py --ffi examples/multitarget/ffi_omp/ffi.toml --emit bin --run` | `max threads: 10`, `num threads: 1` |

## Files

- `ingest_logic.py` -- the shared typed core. Compiles unchanged to a
  native binary and to both WASI targets; the same source under
  CPython prints the same lines.
- `wasi_host/host.py` -- the embedded-device host: the runtime as a
  library, the compiled module as the artifact, the compiler absent
  from the device.
- `kernels.py` -- numeric kernels with binding-compatible signatures.
- `gpu_host.py` -- the GPU tier host: the compiled kernels as a C-ABI
  shared library in process, next to real numpy (and, in a real
  service, real torch/JAX/CUDA). The example compares the compiled
  kernel's numbers against numpy's, so the claim is checked rather
  than asserted.
- `ffi_sqlite/` -- the FFI seam against the real system SQLite: the
  manifest links libsqlite3 and binds its own symbols.
- `ffi_omp/` -- the FFI seam against the real OpenMP runtime: the
  manifest links libomp and binds its thread-pool API.
- `ffi_veclib/` -- the target-scoped vector seam: macOS links Apple
  Accelerate's vDSP and binds the library's vector API, while other
  platforms use the adapter's scalar fallback so the same manifest
  passes the link there.

## What each seam does and does not prove

The SQLite, OpenMP and macOS Accelerate FFI legs link the vendor's own
library and call the vendor's own symbols, so the library does the real
work and the compiled program cannot pass by having invented it. The
compiled artifact's load commands name the system library (`otool -L` shows
`/usr/lib/libsqlite3.dylib`), which is the receipt.

The GPU leg does not make pyscriptc a GPU compiler. It proves the
seam: the compiled core and the ecosystem library are two producers of
the same numbers, running in one process, and they agree.

The WASI legs prove the artifact contract: the module loads in a real
WASI runtime (wasmtime, as a subprocess and as an embedded library)
and prints what CPython prints. The p2 target is a real component
(`wasm-tools component wit` reads its `wasi:cli/run` import).

## Binding surface note

The first-cut ctypes binding covers `int`, `float` and `bool`
parameters and `int` / `float` / `bool` / `None` returns, so
`kernels.py` exports cleanly while container-shaped functions (`list`
in, `dict` out, or `str` anywhere) stay host-side until the str/bytes
C ABI is stabilized. Compile with `--debug` to see the
`binding: N exported, M skipped` line naming the counts.
