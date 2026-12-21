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
