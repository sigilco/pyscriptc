---
title: Programmatic pipeline API (unstable)
description: The blessed-unstable importable surface for researchers — typed facade over parse-to-mir, plus the mir schema epoch.
---

# Programmatic pipeline API (unstable)

`pyscriptc.pipeline` is the supported way to drive the compiler pipeline from Python: lowering, mir construction, mir verification, and the canonical mir text forms, as typed records instead of subprocess invocations.

**This surface is unstable.** Any signature in the module may change in any release, including patch releases. Pin the exact pyscriptc version when you depend on it. This is the same posture as rustc's `rustc_private`: the compiler is importable because it is plain Python, the facade is the blessed seam, and the instability is the price of the compiler being able to evolve.

## What the facade is for

- Out-of-tree analyses and passes over mir, built as ordinary Python programs.
- Researcher tooling: verification experiments, memory-model instrumentation, alternative lowering prototypes — without forking the compiler.
- Producing mir for a backend descriptor or consuming mir from one (the epoch contract below).

## What the facade is not

- Not a driver. Object emission, linking, island bridging, FFI manifests, delegates and project discovery stay with the CLI. The facade covers the pipeline stages — source in, mir out — not the orchestration around them.
- Not stable data structures. `LowerResult.module` is the compiler's own HIR object, not a copy and not a stable schema; it is whatever the compiler's internals are at the pinned version. The mir arena types (`MirModule`, `MirFunction`) are typed records, but their construction API is compiler-internal — construct mir through `lower` + `mir_lower`, or through the epoch contract below if you produce mir out-of-tree.
- Not a checker. `lower()` does not run the type-checker preflight the CLI compile does; pass already-checked source or accept the lowerer reading annotations as written.

## Usage shape

```python
from pyscriptc.pipeline import lower, mir_lower, mir_verify, mir_print

result = lower("def add(a: int, b: int) -> int:\n    return a + b\n", "probe.py")
if result.island_source:
    raise SystemExit("module routed to the island plane: no mir lane")
for fence in result.fences:
    print(f"{fence.span.file}:{fence.span.line}: {fence.code}: {fence.message}")

mir_result = mir_lower(result)
diagnostics = mir_verify(mir_result)
assert not diagnostics, [f"{d.code}: {d.message}" for d in diagnostics]
print(mir_print(mir_result))
```

Hard refusals raise `pyscriptc.pipeline.Fence` (the compiler's own exception, re-exported); soft fences arrive as data on the result, matching what the CLI prints.

## The mir schema epoch

`MIR_SCHEMA_VERSION` (mirrored by `pyscriptc.pipeline.mir_schema_version()`) is the one stability contract in the pipeline. It freezes, as one unit:

- the op-id vocabulary (`MIR_ADDW` is 4 and stays 4 at epoch 1),
- the type-tag space (`MIR_W`, `MIR_D`, `MIR_B`, `MIR_VOID`, `MIR_S`, `MIR_P`),
- the operand encoding (nonnegative = value reference, negative = constant-pool index),
- the canonical serializer bytes (`mir.serialize`), which are the hash gate's byte source.

Rules:

1. **Bumping requires a recorded decision.** A change that moves existing op ids, reinterprets an encoding, or alters serializer byte order bumps the epoch. Pure additions at the tail of the op space that change nothing existing do not.
2. **`mirverify` is the compliance gate at every epoch.** Externally produced mir that fails verification is not valid input, full stop. Verification is structural — types, defined-before-use, control flow — and does not certify semantics.
3. **Trust never crosses the schema boundary unchecked.** Discharge of runtime checks (overflow, bounds) happens inside the pipeline, after verification. External mir must arrive with checks intact: mirverify treats check-required ops as check-required, and a producer that pre-strips them is producing invalid input. This is what lets out-of-tree backends exist without becoming a soundness hole.

## Epochs at a glance

| epoch | name | meaning |
|---|---|---|
| `PIPELINE_API_EPOCH` | facade surface | which records and entry points `pyscriptc.pipeline` has |
| `MIR_SCHEMA_VERSION` | mir bytes | what the mir ops, tags, encoding and serializer mean |

They move independently: the facade can grow entry points without touching mir semantics, and mir can bump epoch without the facade's shape changing.
