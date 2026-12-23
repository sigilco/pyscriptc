# Contract verification (experimental)

`pyscriptc prove` statically discharges contracts through bounded mir verification: it reads the mir the compiler already produces, encodes it into Z3 bitvectors with exact i64 semantics, and reports one verdict per function.
The same contract spellings are valid executable Python - under CPython `pyscriptc.contracts` enforces them at runtime, so one source means the same thing in both worlds and only the cost assignment differs.

Status: experimental surface.
The verdict taxonomy is stable; the coverage boundary grows incrementally and never silently.

## The spelling

```python
from pyscriptc.contracts import requires, ensures


def clamp(x: int, lo: int, hi: int) -> int:
    requires(lo <= hi)
    if x < lo:
        r = lo
    elif x > hi:
        r = hi
    else:
        r = x
    ensures(r >= lo)
    return r
```

Rules:

- `requires(condition)` statements lead the function body, after the docstring if there is one.
  The vocabulary is comparisons, arithmetic, boolean operators, and `len()` of a list parameter.
- `ensures(condition)` is a statement before return, written on the value about to be returned.
- Plain `assert` is the core spelling everywhere else - asserts are proof targets statically and runtime checks in both worlds.
- Loop invariants are plain asserts inside the loop body.

Under CPython the import resolves to `pyscriptc/contracts.py` in the installed package and violations raise `AssertionError`, indistinguishable from a plain assert firing.

## Running

```
pip install z3-solver   # the only dependency, and only of this command
pyscriptc prove file.py [more.py ...] [--bound N]
```

One line per function: `VERIFIED`, `COUNTEREXAMPLE`, `INCOMPLETE`, or `UNSUPPORTED`.
Exit code answers exactly one question - did anything provably break: 1 if any counterexample surfaced, 0 otherwise, 2 on usage errors or a missing z3.

## What the verdicts mean

- `VERIFIED`: no contract violation and no runtime-guard crash on any path within the loop bound.
  For straight-line code and loops bounded by the contract (say `requires(len(xs) <= 4)`), the exploration is exhaustive - this is a proof for those inputs, not a sample.
- `COUNTEREXAMPLE`: a violation or crash is reachable, with concrete inputs.
  This includes the runtime's own crash semantics: checked-arithmetic `OverflowError`, `IndexError`, `KeyError`, division-by-zero.
  The concrete inputs are real: the machine arithmetic is modeled exactly, including the i64-min edge cases.
- `INCOMPLETE`: the loop bound or path cap cut exploration short.
  Nothing within the explored space breaks, but the verdict never claims more than that.
- `UNSUPPORTED`: the function uses machinery outside the modeled slice.
  Always loud, never a silent weakening.

## The modeled slice

- i64 scalar arithmetic, comparisons, boolean logic - exact, including checked-arithmetic overflow crashes (no silent wraparound anywhere in the model).
- `//` and `%` with exact Python floor semantics.
- `list[int]`: construction, indexing (negative indexes exact), append, len, mutation through aliases.
  Contents are quantified lazily - verification covers every list of every length within the capacity assumption below.
- `dict[int, int]`: construction, reads, writes, `in`, len, with exact insert-length semantics.
- Loops up to the per-block activation bound (default 8).

Outside the slice, functions refuse loudly: strings, non-int container elements, class instances, closures, most runtime calls.

## The capacity assumption

List and dict lengths are constrained to `[0, 2^31)`.
Without it every append is a theoretical overflow at i64-max that no machine can reach - noise, not signal.
This is the one place the model is stronger than the machine, and it is documented rather than hidden.

## Design notes

The verifier consumes the mir in-process and never invokes the native toolchain.
Checked arithmetic is modeled as the crash it is: pyscriptc's runtime raises on overflow, so wrapping behavior is not sound to assume, and modeling it would report false violations past the crash point.
The path machinery is a textbook bounded exploration with per-fork feasibility pruning - the strength comes from the exactness of the encoding, not from novel search.
