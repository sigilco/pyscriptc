# jinjaot: the jinja2-AOT verdict

The outreach doc named jinja2-AOT the hidden cross-cutting blocker:
pelican/mkdocs/sphinx/ansible all template through jinja2, and jinja2's
runtime - dynamic context dicts, runtime template loading, a 72-node
expression language - is exactly the shape the compiled subset forecloses.
**The AOT answer is proven: templates compile ahead-of-time to ordinary
compile-native Python, inheritance flattens statically, and the rendering
is byte-identical with real jinja2 in three worlds - real jinja2 itself,
the generated code interpreted on CPython, and the compiled static
binary.**

## The receipt

The probe template is pelican-shaped on purpose: nested attribute access,
`|e` escaping, if/else, for loops with nested if, the length filter, and
the exact whitespace behavior of block-tag lines. The compiled binary's
output is byte-identical with `jinja2.Environment().from_string(...)`
rendering the same context. The inheritance probe (extends + two block
overrides over a base layout) is byte-identical the same way.

Measured corpus: pelican's own simple theme - the static-site lane's
canonical workload - uses ~20 node types of the 72 in jinja2's AST, and
the dominant 10 (TemplateData, Name, Output, Getattr, If, Block, Filter,
Const, For, Extends) are exactly the v1 coverage. Its filter use is 5
names: count, join, reverse, sort, striptags - all in the v1 filter table.

## The architecture

- jinja2 is a **build-time-only** tool dependency: its parser produces
  the AST, and nothing of it ships. The generated module imports only
  `jinjaot.runtime` - typed helpers (escape/striptags/join_strings) that
  are themselves compile-native Python.
- Inheritance resolves at codegen by **tree merge**: the child's block
  overrides substitute into the parent's parsed tree statically, the
  chain walking up recursively. There is no runtime template loader at
  all - the honest static-binary shape, and a genuine performance
  property (zero parse, zero overlay machinery, rendering is straight-line
  string concatenation).
- Context is **typed dataclasses**. This is the divergence contract, and
  it is the feature, not the compromise: the consumer's content model
  already exists as typed shapes in any compile-native application, and
  the generated renderer type-checks against it. jinja2's silent
  Undefined-on-missing-attribute leniency is a compile error here - the
  failure mode that hides typos in production templates is precisely the
  one worth losing.

## v1 coverage (validated)

Expressions: names, attribute/index chains, constants, comparisons (all
of eq/ne/lt/lteq/gt/gteq/in/notin), and/or/not, arithmetic, ternary,
list/tuple literals, slices. Statements: literal output, interpolation,
if/elif/else, for (Name targets), set-assign, the extends/block merge.
Filters: e/escape, upper, lower, capitalize, trim, striptags, join,
length/count, d/default, reverse, sort, first, last, string, int, abs,
urlencode.

## v1 honesty (the fences, each named)

- `{{ super() }}` in overrides, macro definitions and calls, `{% include %}`,
  imports, tuple-unpacking for targets, tests (`is defined`), inline call
  expressions - all v1.1+, each a mechanical addition to the codegen, none
  architectural. Pelican's theme needs macros and includes for full
  coverage: 2 macro definitions and 1 include across 11 templates.
- Whitespace control (`{%-`/`{%+`) is unhandled - the corpus does not use
  it, and adding it is a lexer-level flag on TemplateData emission.
- Autoescape is explicit: `|e` escapes, bare interpolation is raw - the
  inverse of jinja2's HTML default, chosen because compile-native template
  output should be deliberate about its injection surface. Documented as
  THE migration note for template authors.
- The context-typing contract means template-consuming projects declare
  their context models once per template family - for pelican that is
  Article/Page/Category shapes that already exist in the application.

## What this unblocks

pelican and mkdocs are now lane-blocked only on their remaining machinery
(markdown parsing, yaml config, plugin systems) rather than templating.
The static-site showcase lane's order of work: this AOT compiler, then a
compile-native markdown renderer (typed, table-driven, the mistune-shaped
port), then yamlio-typed front matter. sphinx stays blocked on its deep
docutils dependency regardless.
