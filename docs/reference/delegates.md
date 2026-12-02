---
title: Foreign delegate targets
description: Delegate compilation or execution to a foreign Python engine through a reviewed descriptor.
---

# Foreign delegate targets

`--delegate NAME` hands a source file to a foreign Python engine instead of compiling it with pyscriptc's own lowering. This is an explicit target selection, not a compatibility claim: the foreign engine owns execution semantics, diagnostics, optimization and runtime behavior. Use it for kernels and artifacts where Codon, MicroPython or another engine is the intended authority.

Built-in descriptors:

| Delegate | Kind | Toolchain | Meaning |
|---|---|---|---|
| `codon` | compile | `codon` | compile the handoff source with `codon build`; `pyscriptc run` executes the produced binary |
| `micropython` | compile | `mpy-cross` + `micropython` | compile the handoff source to `.mpy`; `pyscriptc run` executes it as a MicroPython module |
| `mojo` | binding | pyscriptc binding lane | reuse `--emit binding`, producing the C ABI artifacts a Mojo consumer can load |

A custom descriptor is a TOML path:

```toml
[delegate]
schema = 1
name = "example"
kind = "compile" # or "binding"

[gate]
skip = false

[compile]
argv = ["tool", "{handoff}", "-o", "{artifact}"]
artifact_suffix = ".out"

[run]
argv = ["{artifact}"]
pass_argv = true
```

`schema` is pinned and unknown keys are refused. Command placeholders are `{handoff}`, `{artifact}`, `{source}`, `{artifact_dir}` and `{module}`. `{handoff}` is never the original file: pyscriptc copies the source into a private handoff directory before optional kernel-marker injection, so descriptors cannot mutate the user's source in place. Program stdout and stderr stream directly.

`--kernel NAME=DECORATOR` injects `DECORATOR` immediately before `def NAME`; `--kernel NAME.loop=DECORATOR` injects it immediately before the first `for` loop in that function. This exists for foreign pragmas such as Codon's `@par`. Marker injection is deliberately textual and target-owned; pyscriptc does not type-check or interpret the pragma. A repeated function name, a missing function or a function without a loop is a `PS4308` refusal.

`[gate] skip = true` admits source that is already outside CPython grammar. Codon needs it because loop pragmas such as `@par` before a loop are not valid CPython syntax. The default `false` first validates the handoff source with CPython's parser, before kernel injection.

Compile artifacts must not overwrite or masquerade as Python source and must use the descriptor's declared artifact suffix. A `.py` artifact path, a wrong suffix, a missing declared artifact, or a directory program on this first surface is `PS4309`. Missing or failing foreign tools are `PS4307`; malformed descriptors are `PS4306`.

## Semantic boundary

A delegated run is not pyscriptc output and is not covered by the pyscriptc/CPython divergence ledger. Codon and MicroPython each have their own language subset, numeric behavior and library support. In particular, parallel reductions can combine floating-point additions in a different order; Codon documents that the low bits of a floating-point reduction can differ from a serial execution. Treat that as target semantics, not as a pyscriptc lowering divergence.

`mpy-cross` and `micropython` must come from matching MicroPython releases; otherwise the runtime refuses the `.mpy` artifact as incompatible.

`probes/delegates/scalar.py` is the shared conformance seed: the test suite byte-compares it against CPython when the relevant foreign tools are installed. The Mojo lane is covered separately by a conditional consumer that dlopens the emitted binding library and calls the exported integer ABI. The corpus is intentionally small in this first contract; grow it per delegate rather than implying whole-Python compatibility.
