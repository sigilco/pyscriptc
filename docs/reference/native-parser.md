---
title: The native parser lane
---

# The native parser lane (#2366)

The parser lane writes a full-Python-3.14 frontend in the compilable subset, so the same files run under `python3` in development and compile native for deployment.
It exists for the browser kernel (retiring the pyodide boot cost) and the zero-dependency standalone bundle; the PyPI distribution can always parse through the host CPython.

## What exists today

The tokenizer: `pyscriptc.parser.tokenizer` scans full Python source, including the PEP 701 f-string grammar (nested same-quote f-strings, format specs with nested replacement fields, debug `=`, conversions), into a token stream that mirrors `tokenize.generate_tokens` exactly - kind, text, and both coordinate pairs per token.
`tests/test_parser_tokenizer.py` proves the byte-exactness two ways: a probe matrix of the tricky shapes, and the self-referential corpus (every compiler source file diffed against the oracle with zero divergences).

## The two parity instruments

Per the lane architecture, parity is not one mechanism but two:

1. The vendored `Python.asdl` (to land with the parser proper) generates the typed node records, so schema drift is impossible by construction and version bumps are reviewable ASDL diffs.
2. The differential harness (`pyscriptc.parser.oracle`) compares output against CPython byte-for-byte over the corpus, so semantic drift is a measurement rather than a hope.

## The compile-native receipt

`scripts/parser_inline_driver.py` merges the parser modules into one self-contained driver, and the slow-marked receipt test compiles it with `--strict` into a zero-island binary whose token dumps are byte-identical to the CPython oracle.
The inline shape exists because multi-module native compilation is the import-closure work item: single-file compiles cannot close over sibling modules natively yet.
The parser modules are written to the subset discipline regardless - the class-based f-string scanner instead of mutually recursive closures is the visible example - so the receipt tracks the true compatibility of the code as the import-closure work lands.

## Subset lessons the lane already taught

- Mutually recursive closures do not lower; method dispatch on a scanner class carries the same recursion natively.
- `in` lowers for `str`, `bytes`, `list` and `dict` - not for tuple membership tests.
- `str.startswith` with an offset argument is not lowered; a slice comparison is.
- `str.splitlines` is wrong for a Python tokenizer: it breaks on unicode line boundaries (`\x85`, `\u2028`) that are ordinary string content to the language.
- Module-level constants read from functions belong in compile-time-constant shapes (tuples), not mutable list bindings.

## The node store

The parser's output layer is `pyscriptc/parser/nodes.py`, generated from the vendored `Python.asdl` (CPython 3.14.9) by `scripts/gen_parser_nodes.py`.
A node is an integer id: `KIND` tags its constructor, `ROW` indexes its per-constructor payload, and the payload tables row inside a handful of table-of-tables globals, one per storage class.
The shape is forced twice over: the subset's monomorphic storage refuses the class-per-node hierarchy CPython's ast uses (a base-typed slot never holds a subclass value), and the runtime's 64 global slots refuse one module-level table per field, which the 196 field tables of the full schema would blow past in the first ten constructors.

Sequences of nodes are rows in a shared rows table; optional scalars carry presence rows; the ASDL `constant` type interns into a tagged area covering None, bool, int, float, complex, str, bytes (latin-1 through the str table) and Ellipsis.
The generated dump walker reproduces `ast.dump` byte-for-byte, including the two omission rules: None-valued optionals and empty sequences vanish from the output entirely.
`tests/test_parser_nodes.py` pins the byte-equality against the CPython oracle, the byte-stability of the generation itself, and the vendored schema pin.

The store is compilable subset end to end: the same file runs under `python3` for development and strict-compiles to a zero-island static binary whose dumps are byte-identical to the oracle.
The differential harness the parser proper is validated against is exactly this surface: construct or parse with both implementations, compare dumps.

## The expression parser

`pyscriptc/parser/parser.py` is the recursive-descent expression grammar plus the simple statements needed to host it: expression statements, assign chains, annassign and augassign.
The precedence ladder follows CPython exactly (lambda, conditional, or/and/not, comparison chains, the bitwise and arithmetic tiers, unary, power right-associative with the unary-on-the-left case, await, the trailer chain), because the differential instrument is byte-exact `ast.dump` equality and nothing less.
Atoms cover the full literal zoo, all three comprehensions plus generator expressions, starred call arguments, keyword arguments, subscript slices and the tuple/displays disambiguation; assignment targets rewrite their context to Store in place through the generated setters, comprehension targets included.

The subset shaping rules the lane discovered, each pinned by a failure seen in the compile-native receipt: tuple membership (`x in (a, b)`) does not lower, so membership helpers chain equality; tuple-valued returns do not unpack at call sites, so `parse_module` returns the node id and the error rides a module global read through `parse_err()`; `list.clear` does not lower on module globals, so the store resets rebind under a `global` declaration.
`tests/test_parser_expr.py` carries the byte-exact corpus and the compile-native receipt: the merged inline driver strict-compiles zero-island and parses byte-identically to the oracle.

Compound statements (if/while/for/def/class/with/try/match), f-string internals and the type-parameter grammar are the next slices.

## Compound statements

The statement grammar covers the compound forms byte-exactly: if/elif/else chains (elif nests in orelse the way CPython builds it), while and for with their else clauses, def with the full parameter shape (posonly `/`, defaults, annotations, `*args`, keyword-only, `**kw`), decorators, class with bases and metaclass keywords, with items and their `as` targets, try/except/else/finally including `except*` as TryStar, the async variants of def/for/with, and the small statements: return, yield and yield from, raise/from, assert, del (with the Del context rewrite), global, nonlocal, import and from-import with relative levels.
Suites accept both the indented block and the inline same-line forms; semicolons separate small statements into sibling body entries exactly the way the compound statement grammar produces them.

Two structural decisions the corpus forced, both measured on the repo's own sources: NL and COMMENT tokens are non-semantic and filtered at parser construction (they exist only inside brackets where whitespace is free), and starred entries parse in every display position.
The corpus measure as of this slice: 41 of the first 237 src files parse end-to-end byte-exact, zero silent diffs anywhere, and every remaining error is inside the documented f-string divergence, which the PEP 701 tokenizer slice retires next.

## F-strings (PEP 701)

The tokenizer scans f-strings in the full PEP 701 shape byte-exactly (FSTRING_START, the middle and replacement-field stream, FSTRING_END), and the parser builds them into JoinedStr and FormattedValue: conversions (`!r`/`!s`/`!a` as their codepoints), nested format specs as inner JoinedStr values, the `=` debug form (source-text middle plus a repr conversion, single-line slice), doubled-brace collapsing, and escape decoding with raw-string awareness.
Implicit concatenation merges pieces in order with adjacent constants coalescing, exactly the way CPython builds mixed plain-and-f sequences.
With this slice the corpus measure reached full parity: all 237 measured src files parse end-to-end byte-exact, zero errors, zero diffs, and the compile-native receipt parses a 108KB-dump real compiler module byte-identically.

## Match statements and type parameters

The match grammar covers the full pattern language byte-exactly: literal, singleton (None/True/False), capture, wildcard, dotted value, sequence (both bracket shapes with starred entries), mapping with `**rest`, class patterns with positional and keyword sub-patterns, or-patterns, as-bindings and guards, negative literals as unary-op values.
`match` and `case` are soft keywords: the parser speculates the match shape and backtracks to a plain statement when the shape does not hold, so `match` stays a valid variable name everywhere else.
Type parameters cover the whole PEP 695 surface: `type X = ...` aliases with their own bracketed parameter lists, TypeVar bounds and defaults, TypeVarTuple and ParamSpec, on type statements, function definitions and class definitions, with `type` likewise staying a valid name outside the alias shape.
