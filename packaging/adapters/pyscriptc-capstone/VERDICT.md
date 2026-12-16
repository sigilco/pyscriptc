# pyscriptc-capstone: the pwndbg-lane FFI verdict

> **Status: frozen few-shot example, not a maintained product.** This
> package is a learning exemplar of the FFI lane (ffi.toml, ctypes twin, ps_rt_stub recipe) recipe family - a
> worked example of the compile-native migration shape. It is frozen as
> of the 0.12.0 ecosystem triage and does not track upstream. Copy the
> recipe into your own project; do not depend on the package.


The outreach doc named pwndbg "the textbook FFI case - capstone/unicorn ARE
C libraries, bind directly" and the cleanest FFI story in the list. The
question: does disassembly ride the FFI lane behind one thin typed seam?
**Yes - proven end-to-end in both worlds: the compiled static binary
disassembles x86-64 through vendored capstone, byte-identical to the
CPython ctypes twin.**

## The receipt

The probe program decodes the classic pwndbg example buffer
(`55 48 8b 05 b8 13 00 00 48 89 e5 5d c3` at base 0x1000) through
`capstoneio.disassemble` and prints the typed rows:

```
0x1000 push rbp
0x1001 mov rax, qword ptr [rip + 0x13b8]
0x1008 mov rbp, rsp
0x100b pop rbp
0x100c ret
```

byte-identical between the compiled static binary and the CPython twin
(ctypes against a shared build of the same shim + capstone archive).

## The seam shape (the STT lane's recipe, confirmed again)

- **One coarse crossing per buffer**: arch/mode/addr/code in, typed rows
  out. Buffer-per-crossing is the coarsest granularity a disassembler has;
  the boundary cost is noise by construction.
- **No memoization needed**: unlike the GB-class whisper model, a capstone
  engine handle is cheap - the shim opens and closes per crossing and the
  decode is the work.
- **Pure C means no runtime archives**: capstone links with just `-lm
  -lpthread` - the libstdc++-as-objects recipe the STT lane needed does
  not apply. The textbook C-FFI candidate is genuinely simpler than the
  C++ one.
- **The row encoding is the typed seam**: tab-separated
  addr/mnemonic/operands rows inside the 'T'/'E' frame, decoded into the
  Insn dataclass inside the composer - the package owns its semantics,
  including row formatting, because cross-module dataclass field export
  does not prime off consumer modules (#1897, confirmed again here).

## What this unlocks for pwndbg

pwndbg's disassembly is exactly this shape - a buffer and an architecture,
typed rows out - and it runs inside GDB's embedded Python, which is the
extmod lane (#1685): the compiled extension module loads into the GDB
interpreter, capstone statically inside, zero pip-installable dependency
on the target. pyelftools is pure-python compile-native; unicorn is the
same FFI shape as capstone with one more archive. The remaining pwndbg
cost is migration volume of its command surface, not fences.

## v1 scope (honest)

x86-32/64, ARM, ARM64 constants exposed - the archs the capstone build
covers are all available through the same seam (the vendored archive is
the full all-arch build, 11MB); the receipt validates x86-64. No detail
mode (the operand decomposition structs would cross as wider frames -
mechanical, not a fence). Unicorn (emulation) is a separate adapter when
pwndbg's lane actually needs it.
