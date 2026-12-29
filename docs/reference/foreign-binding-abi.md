# Foreign binding ABI v1

`pyscriptc compile FILE --emit binding` exports top-level scalar, string and bytes functions through a shared-library ABI that does not require `Python.h` in the caller.

## Scalars

`int` is a signed 64-bit integer, `float` is a double, `bool` is a C boolean, and `None` is void.

## Strings and bytes

`str` and `bytes` use the same 32-byte carrier: byte length, data pointer, code-point count and flags.
Input is copied before the compiled call because compiled values may be retained by module state.
A returned string or byte buffer is copied into caller-owned memory.
Call `ps_bind_free(ptr)` on the returned data pointer exactly once; the generated ctypes loader does this automatically.
`ps_bind_alloc(len)` allocates memory inside the compiled module when the host cannot do so itself, which is the normal case for a browser WebAssembly host; release that memory with `ps_bind_free(ptr)`.
The allocation length is `size_t` because it is an address-space size, not a fixed-width scalar argument.
On `wasm32` this makes the allocation length, the returned pointer and the `ps_bind_free` argument wasm `i32` values, so JavaScript passes and receives ordinary Numbers for the carrier; fixed `int64` scalar export arguments are still wasm `i64` values and still cross JavaScript as BigInts.

Strings are UTF-8.
Bytes may contain arbitrary NUL bytes because length is explicit.

## Errors

Exported calls run under the ABI exception guard.
A compiled exception is parked at the boundary and re-raised by the generated ctypes loader; it never unwinds through the foreign host frame or exits the process.

## Plane contract

Foreign bindings are zero-island.
If module initialization or an exported call is planned for the embedded-CPython island, compilation fails with `PS4310`.
