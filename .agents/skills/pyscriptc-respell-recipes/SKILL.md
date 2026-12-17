---
name: pyscriptc-respell-recipes
description: Mechanical rewrites that make fenced Python compile under pyscriptc with byte-identical behavior - itertools.product/count/cycle/repeat, unannotated kwargs, input(prompt), argparse usage/metavar, Path.open. Use when a pyscriptc compile refuses a construct (PSxxxx) and the program must keep exact CPython semantics.
---

# Respell recipes: fence -> byte-exact rewrite

Every recipe here is probe-verified against CPython: the rewritten program compiles native and prints byte-identical output. Recipes are ordered by fence frequency measured across the real-script corpus (issue #1863).

## Gatekeeping: respell only what is a fence, never a correct refusal

Some fences are the compiler correctly detecting behavior that diverges or cannot exist natively - do not "fix" those by respelling:

- Imports of CPython internals (`_pylong`, `sys.intern` implementation details) - permanent island or blocked, by design.
- Third-party imports the program does not vendor - the island lane, not a rewrite.
- Upstream bugs the fence exposes (calling an undefined `printf` is a NameError in CPython too) - fix the bug upstream, not the fence.
- Data-only modules compiled as programs (`PS0001 no functions to emit`) - they exist to be imported; compile the importer instead.

## R1. `input()` with a prompt - compiles natively now

`input(prompt)` lowers since #2073: the prompt writes to stdout without a newline, stdout flushes, then the line read happens. No respell needed. The manual shape `print(prompt, end=""); input()` is byte-identical in both worlds and remains valid.

## R2. argparse `usage=` and `metavar=` - compile natively now

Both constructor `usage=` and `add_argument(metavar=)` lower since #2082, including the metavar reaching error messages. No respell needed. `add_mutually_exclusive_group` is still fenced - respell as independent arguments plus a manual conflict check after parsing, matching CPython's error text `argument X: not allowed with argument Y` if the exact message matters.

## R3. `Path.open` - compiles natively now

`path.open(mode, encoding=..., errors=...)` lowers since #2081 with the full mode/encoding/errors surface, returning the same TextIO/BytesIO split as `open`. The `with path.open() as f` idiom compiles. No respell needed; `open(str(path))` remains byte-identical either way.

## R4. `itertools.product` -> nested loops, in order

```python
# fenced
for combo in itertools.product("abc", "12"):
    print(combo)

# respelled - byte-exact, iteration order is outer-then-inner
for a in "abc":
    for b in "12":
        print((a, b))
```

Multiplicative nesting order matters: `product(A, B, C)` iterates A outermost, C innermost. With `repeat=n` the respell is n nested loops over the same iterable. The tuple element order is the argument order, never sorted.

## R5. infinite iterators -> hand-written generators

Generators lower natively, so the infinite itertools trio respells byte-exactly:

```python
from typing import Iterator


# itertools.count(start, step)
def count(start: int, step: int) -> Iterator[int]:
    n = start
    while True:
        yield n
        n = n + step


# itertools.cycle(seq) - the sequence is captured once, then replayed
def cycle(seq: list[str]) -> Iterator[str]:
    saved: list[str] = []
    for x in seq:
        saved.append(x)
        yield x
    while saved:
        for x in saved:
            yield x


# itertools.repeat(x) / repeat(x, n)
def repeat(x: str, n: int) -> Iterator[str]:
    i = 0
    while i < n:
        yield x
        i = i + 1
```

Probe-verified byte-exact (compiled vs CPython stdout identical). The annotation must be parameterised - a bare `Iterator` or bare `list` fences with "a generator is annotated Iterator[T], Iterable[T] or Generator[T, S, R]".

Byte-exactness notes: `count` never terminates - the consumer must break, exactly like itertools. `cycle` yields the first pass lazily while saving (matters only if the source mutates during iteration - respell captures that correctly by iterating the source itself on pass one).

## R6. unannotated `**kwargs` (PS1202) -> annotate the value type

`**kwargs` compiles when annotated: `def f(**kwargs: str)` or whatever the value type is. Homogeneous values only; heterogeneous keyword bundles stay island-side.

## Corollary fences a respeller meets on the first compile

- `print(xs)` where xs is a list does not lower - wrap in `str(xs)`: print is lowered for str/int/float/bool/bytes and list/dict/set VALUES, not a bare list argument. Same for any aggregate.
- Do not reuse a loop variable name across two loops with different element types (`for v in count(...)` then `for v in cycle_of_str(...)`) - the flow typing pins the first type and the second loop fences. Rename the second variable.
- Compiling a directory is package mode: stray files in the directory compile too and their fences land in your output. Compile the single file when probing.

## Cascade-collapse rule

Fix the ROOT fence, never the symptoms. When a compile shows `X is not a field` / `X is not a method` errors, check whether X's registration or assignment carries the real fence one layer up - the symptom fences clear when the root clears, and editing the symptom sites wastes the rewrite. The classic case: an argparse argument failing to register makes every `namespace.field` read complain downstream.
