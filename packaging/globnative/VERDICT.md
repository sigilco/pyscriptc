# globnative: the glob/fnmatch lane verdict

The showcase-tier scoping (#1917) named glob among the stdlib lanes the
meson/aws-cli migrations need. The verdict: **the matching semantics are
pure string scanning — the exact typed-transform shape the compiler
exists for — and the whole core compiles native, byte-identical both
worlds, oracle-validated against CPython's own fnmatch and glob.**

## What the package is

- `fnmatchcase` — the case-sensitive matcher as a two-cursor scan with
  star backtracking, no regex: `*`, `?`, `[seq]`/`[!seq]` with ranges
- `glob(pattern, root)` — the materialized match list over os.walk
  (already in the lowered subset), component-wise matching so `*` never
  crosses a separator and `**` spans zero or more components

The compile-native answer for a "missing stdlib lane" turns out to need
no compiler work at all: the package-shape rule covers it. A migration
respells `glob.glob` → `globnative.glob` mechanically, and the same file
runs under CPython for debugging.

## The receipt

`tests/test_two_worlds.py` — the 16-case matcher battery byte-identical
both worlds, tree globs (`src/**/*.py` incl. the zero-segment `**`
semantics, `src/*.py`, `**/g.md`) byte-identical, plus direct oracle
agreement with `fnmatch.fnmatchcase` and `glob.glob(recursive=True)`.

## Lane recipes surfaced

- **Slice-assignment mutation doesn't lower** (`dirnames[:] = []`,
  `del x[:]`) — but the pruning was pointless anyway: os.walk in the
  subset *materializes the whole tree* before iterating, so walk-descent
  pruning is dead code in the compiled world. One walk serves recursive
  and plain patterns; the component matcher enforces depth.
- **Recursion lowers fine** — the star-backtracking matcher is naturally
  recursive at pattern-length depth; no respell needed.

## Scope honesty

Backslash escapes (posix fnmatch treats them as literals anyway), brace
expansion (bash, not glob), hidden-file dot-rules (CPython glob's
`include_hidden` semantics) are out of v1 scope — real build/config
tooling patterns are the center of gravity, and exotic-pattern consumers
should fence loudly rather than silently mismatch (future work: a
`strict` probe).
