# ffi_veclib: the seam against a real vector library (blocked on #1481)

The manifest here binds Apple Accelerate's real `vDSP_vmul` and
`vDSP_sve`: the vendor's own symbols, typed py signatures, the
adapter C only marshals the runtime's list handles into the float
arrays the library wants. That is the whole point of the seam: the
vector work is the platform library's, reached through the same
surface a CUDA or TensorRT adapter uses.

It does not link yet. The manifest schema can spell `-l<name>`
(`libs`) but not `-framework <name>`, and macOS frameworks (Accelerate,
Metal, MetalPerformanceShaders) are framework links; the Accelerate
binary also lives in the dyld shared cache, so no symlink stands in
for it. Tracked as #1481.

The working siblings, which do link real libraries today:

- `../ffi_sqlite/` -- the system SQLite, `libs = ["sqlite3"]`, the
  library's own symbols on the rows, byte-matched against CPython's
  `sqlite3` on the same SQL.
- `../ffi_omp/` -- OpenMP (libomp), `libs = ["omp"]`, the runtime's
  own thread-pool API.

Compile and run (once #1481 lands):

    uv run pyscriptc compile examples/multitarget/ffi_veclib/kern.py \
        --ffi examples/multitarget/ffi_veclib/ffi.toml --emit bin --run

Expected output (matched against CPython's own list arithmetic):

    vmul: [5.0, 12.0, 21.0, 32.0]
    sum: 10.0
