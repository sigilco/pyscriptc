# markdownnative: the static-site lane's markdown verdict

The jinjaot verdict named the compile-native markdown renderer as the next
piece blocking the pelican/mkdocs/sphinx lanes. The question: does a
markdown renderer compile native? **Yes - the full block+inline pipeline
compiles clean and renders byte-identical in both worlds across an
11-fixture battery covering every in-scope shape.**

## The receipt

`tests/test_two_worlds.py` compiles the harness program against the
package and diffs the compiled binary's output against the interpreted
package on every fixture: headings (ATX+setext), the inline fleet,
fenced/indented code, nested blockquotes, nested tight/loose lists,
hard/soft breaks, entities and escapes, thematic breaks, autolinks,
nested emphasis. Every fixture byte-identical.

## What the renderer is

A hand-rolled block-then-inline pipeline, ~350 lines, no regex - pure
string scanning, which means the hot loop is exactly the typed-transform
shape the compiler exists for. The design choices that make it compile
native:

- **No generator expressions inside `all()`/`any()`** - the compiler's
  comprehension surface covers displays, not nested generator arguments;
  the respell is plain loops, no semantic cost.
- **Tuple returns with full annotations** - `atx_of`/`list_marker` answer
  `tuple[...] | None`, the optional-tuple shape the subset lowers.
- **No positional-start `str.startswith`** - the two-argument form does
  not lower; the slice comparison `text[i:i+2] == ch*2` is the compilable
  spelling, same cost.
- Lists nest by indent comparison against the list's base indent: a
  marker deeper than the base is continuation content, a marker at or
  below it is a sibling, a flipped ordered/unordered type closes the list.

## Divergence contract (honest v1 scope)

In scope: the commonmark core that static-site content actually uses.
Out: raw embedded HTML blocks, reference-style links, tables, footnotes,
smart punctuation. python-markdown (pelican's incumbent) and commonmark
differ among themselves on edge whitespace and lazy continuation; the
oracle here is the spec's intent, not either implementation's bytes.
Content using out-of-scope shapes renders degraded, never crashes.

## Why this shape and not a port

mistune/markdown-it-py are regex-machine ports of the JS originals -
thousands of lines of pattern tables driving a token stream through
plugin hooks. None of that shape survives compilation (the hook registries
are exactly the dynamic-dispatch wall), and none of it is needed: the
static-site corpus is closed-world markdown. The pelican lane now needs
only the yaml front-matter piece (the libyaml typed-decode answer already
in the yaml verdict) to assemble a full compile-native static-site build.
