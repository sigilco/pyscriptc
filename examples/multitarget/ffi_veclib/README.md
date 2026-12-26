# ffi_veclib: the seam against a real vector library

The manifest here binds Apple Accelerate's real `vDSP_vmul` and
`vDSP_sve`: the vendor's own symbols, typed py signatures, the
adapter C only marshals the runtime's list handles into the float
arrays the library wants. That is the whole point of the seam: the
vector work is the platform library's, reached through the same
surface a CUDA or TensorRT adapter uses.

The manifest scopes the platform link with `[link.macos]`: on macOS
`frameworks = ["Accelerate"]` becomes `-framework Accelerate` on the
link line, while other targets do not carry the macOS-only flag. On
macOS the adapter calls the real vDSP symbols; on other platforms the
same conformance program uses the adapter's scalar fallback so the
manifest still compiles and links there. The same schema key carries
Metal, MetalPerformanceShaders and the other macOS ecosystem libraries.

The working siblings, which do link real libraries today:

- `../ffi_sqlite/` -- the system SQLite, `libs = ["sqlite3"]`, the
  library's own symbols on the rows, byte-matched against CPython's
  `sqlite3` on the same SQL.
- `../ffi_omp/` -- OpenMP (libomp), `libs = ["omp"]`, the runtime's
  own thread-pool API.

Compile and run (on macOS this links Accelerate):

    uv run pyscriptc compile examples/multitarget/ffi_veclib/kern.py \
        --ffi examples/multitarget/ffi_veclib/ffi.toml --emit bin --run

Expected output (matched against CPython's own list arithmetic):

    vmul: [5.0, 12.0, 21.0, 32.0]
    sum: 10.0
