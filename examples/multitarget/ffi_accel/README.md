# The FFI seam: compiled code calling an external native runtime

This is the sanctioned path for compiled code to reach an external
native library (a GPU runtime like CUDA or TensorRT in a real
deployment): a typed TOML manifest declares the extern functions, and
the linker compiles and statically links the manifest's C sources.

This example stubs the external library with a tiny C shim so the demo
runs on any machine; a real adapter points `[[source]]` at the
vendor's own translation unit instead. The compiler surface is the
same either way -- that is the point.

## Files

- `kern.py`      the typed core program that calls into the library
- `ffi.toml`     the typed manifest (module `gpuapi`)
- `gpu_shim.c`   the stand-in for the external runtime's entry points

## Build and run

From the repo root:

    uv run pyscriptc compile examples/multitarget/ffi_accel/kern.py \
        --ffi examples/multitarget/ffi_accel/ffi.toml --emit bin --run

Expected output:

    dot(a,b) = 32.0
    scored 4 windows, max 32.0
