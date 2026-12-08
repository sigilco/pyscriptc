# Extension-module output (`--emit ext`)

`pyscriptc compile FILE --emit ext` compiles a typed module into a CPython extension module: one `<name>.abi3.so` artifact that unmodified CPython imports directly, with no ctypes loader and no runtime Python shim.

```
pyscriptc compile kern.py --emit ext
python3.14 -c "import kern; print(kern.add(2, 3))"
```

The artifact is a real extension module: every exported function is a `PyCFunction` over the C API, so calls cost what any C extension call costs, not what a ctypes round trip costs.

## Exported surface

The exported functions are the same typed subset `--emit binding` exports: top-level functions whose parameters are `int`, `float`, `bool`, `str` or `bytes` and whose return is one of those or `None`. Functions, classes and methods outside the subset are skipped with a named note in the compile summary. Default parameter values are honored: an omitted positional argument materializes the compile-time default, for scalar and string types alike.

## Calling conventions and divergences from a pure-Python module

These are the boundary semantics of an extension module written in C; they are not the compile-time divergence ledger, and a probe never exercises them because probe inputs are always well-typed.

- Calls are positional-only. Keyword arguments raise `TypeError` (`takes no keyword arguments`).
- `int` arguments parse with the C `long long` contract: a bool is accepted (it is an int), and a Python int outside the signed 64-bit range raises `OverflowError` at the boundary, because compiled integers are 64-bit.
- `bool` arguments apply truthiness (the `p` format unit), matching how CPython's own C-implemented builtins parse flag arguments.
- `str` arguments must be exactly str-typed; `bytes` arguments exactly bytes-typed. A wrong type raises `TypeError` naming the parameter. There is no buffer-protocol or `__str__` coercion.
- The module imports on CPython 3.11 and every later minor: the glue compiles against the limited C API with a 3.11 floor (`abi3`). Importing it on an older minor fails at load time with missing symbols. The artifact's behavior does not depend on the host minor: the runtime is statically linked and the semantics are the compiler's pinned oracle, so a module behaves identically on every supported host.
- Cross-compilation is refused: the module targets the importing interpreter on the build host.

## Errors

A raise inside compiled code never unwinds through the host interpreter's C frames. Every exported call runs under the runtime's setjmp guard at the ABI edge, and the caller sees the Python exception class of the same name (`ZeroDivisionError`, `ValueError`, ...) with the compiled message. A user-defined exception class has no builtin counterpart, so it arrives as `<module>.CompiledError` (a `RuntimeError` subclass) whose message carries the compiled class name.

A raise in module-level code fails the import with that exception, matching what `import` of a pure-Python module does.

## Plane contract

Extension modules are zero-island, exactly like foreign bindings: if module initialization or an exported call is planned for the embedded-CPython island, compilation fails. Embedding a second interpreter inside a module that itself runs inside CPython is meaningless by construction.

## Relationship to `--emit binding`

`--emit binding` is the foreign-language surface: a shared library plus a ctypes loader, consumable from Swift, Rust or anything else with a C FFI, without `Python.h`. `--emit ext` is the CPython-native surface: one importable artifact, real exceptions, real module type, no Python shim code. Both share the same scalar-ABI shim inside the library, the same exception guard, and the same exported-subset analysis, so the two modes never disagree about what a module exports.
