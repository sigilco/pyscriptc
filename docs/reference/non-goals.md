---
title: What pyscriptc does not do
description: The non-goals - the design decisions pyscriptc refuses on purpose - and the compile ladder every module sits on.
---

# What pyscriptc does not do

These are refusals, not gaps. Each one closes a door that looks cheaper in
the short term and costs correctness or trust in the long term, and each is
load-bearing enough that a contribution opening the door again is a design
conversation, not a PR.

## No reimplemented dynamic object model

Dynamism is real CPython, always. When a program does something the subset
cannot prove - dynamic attribute access, runtime-generated types,
reflection over shapes the compiler cannot see - that code runs on an
embedded CPython interpreter inside the same binary, with CPython's exact
semantics. pyscriptc never grows a parallel dynamic runtime of its own: a
reimplemented object model is a second Python to design, a second Python
to keep honest, and a perpetual source of almost-right behavior. The
island is the honest answer precisely because it is not a reimplementation.

## No implicit-Any inference

The compiler does not guess types. A value the annotations and the
inference cannot pin does not silently become a boxed dynamic object in
native code - the boundary between native and island is a representation
decision the compiler makes explicitly, per unit, not a type it pretends
to have inferred. This is what keeps native output native: there is no
slow leak of untypedness into the compiled plane, and no hidden
deoptimization story to debug.

## No semantic divergence for coverage

The subset grows by exact reimplementation, never by approximation. A
feature that cannot match CPython's observable behavior does not compile
in a weakened form to raise the coverage number; it stays refused (or
island-routed) until it can be exact. The parity contract is tiered -
stdout byte-exact always, error text best-effort, performance never - and
it is in [Divergences from CPython](divergences.md). Anything not listed
there is claimed identical, so an approximation smuggled in for coverage
is a bug by definition.

## No eval or runtime codegen in native code

`eval`, `exec` and their kin never compile to a native partial evaluator.
Native code cannot see the source they would evaluate, and guessing at
their contents is exactly the implicit-Any refusal above. They run on the
island, deterministically, or the compile refuses them - there is no third
shape.

## The compile ladder

Every module of a program sits on one of three rungs, and moving a module
up the ladder is the entire migration story:

| | What it is | What it guarantees | Cost |
|---|---|---|---|
| **T1 - whole-program island** | The unmodified program runs on embedded CPython inside the binary. | Zero source edits; CPython-exact behavior everywhere; a shippable artifact. | Interpreter speed everywhere; the binary carries the interpreter. |
| **T2 - mixed** | Native where proven, island at module/function granularity elsewhere. | Same output either way - parity is not optional at any rung - plus machine-readable notes naming what is on the island and why. | Island units run at interpreter speed and pay marshalling at the boundary. |
| **T3 - strict compile-native** | The whole unit lowers to machine code. | No interpreter in the artifact for that unit, native performance, the smallest binaries. | The subset contract: annotations required, dynamic shapes refused. |

Since 0.13 T2 is the default compile: what cannot lower natively routes to
the island with a note in the audit stream, and the compile always produces
its artifact. T3 is the opt-in strictness - `--strict` (or `PYSC_STRICT`)
promotes every note to the pre-0.13 refusal. A module moves up by rewrite:
the audit notes name the construct keeping it down, the respell recipes
rewrite the mechanical ones, and `coverage` reports what remains. The
ladder's shape is the tiered plan in the umbrella epic
([#2230](https://github.com/sigilco/pyscriptc/issues/2230)), and every
guarantee in the table is one the compiler keeps today.
