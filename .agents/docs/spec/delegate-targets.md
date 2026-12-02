# Delegate targets contract (issue #1477)

The delegate lane is a controlled handoff, outside boxed/island code. A descriptor is the complete contract between pyscriptc and the foreign engine: schema version, engine name, handoff kind, compile command, artifact shape, run command and argv forwarding.

Contract rules:

- descriptors are TOML, strict-key validated and schema-pinned (`schema = 1`);
- built-ins are package data under `pyscriptc/delegates/`; custom descriptors are explicit file paths;
- `{handoff}` is always a copy, never the user's source;
- compile kinds produce an artifact that must exist and must not end in `.py`;
- run kinds stream process output rather than capturing it;
- binding kinds reuse the existing `--emit binding` pipeline and accept no kernel markers;
- directory programs are outside this first surface.

The Codon descriptor sets `[gate] skip = true` because loop pragmas such as `@par` are valid Codon input but not valid CPython grammar. The MicroPython descriptor compiles `.mpy` and executes it with `micropython -m {module}` from the artifact directory; direct `micropython file.mpy` is not the portable invocation. The Mojo descriptor is intentionally a binding descriptor: pyscriptc exports the zero-island C ABI and the Mojo side consumes it through its dynamic-library FFI. The regression suite includes a conditional Mojo consumer that dlopens the emitted library and calls the exported integer ABI when a Mojo toolchain is installed.

Differential evidence is target-conditional rather than part of the pyscriptc lowering probe lane. `tests/test_delegate.py` byte-compares `probes/delegates/scalar.py` against CPython when `codon` or `mpy-cross` plus `micropython` are installed. This separation is deliberate: once delegated, execution semantics belong to the foreign engine.
