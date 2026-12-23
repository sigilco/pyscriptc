# Shipping plan: the evidence toolchain

Status: spike validated (PR #2451). This plan takes it from experimental
surface to shipped feature. The framing stays as agreed: one evidence
ladder, CPython-compatible contract spellings, spec-independence law,
zero compiler modifications until the mir interface is versioned.

## Learnings extracted from lean-lang.org (Lean 4)

Lean is the most successful verification-ecosystem data point there is;
five transferable lessons, each with a concrete consequence for us:

1. **The decision-procedure lesson.** Lean users rarely write interactive
   proofs for arithmetic: the `omega` tactic (integer arithmetic) and
   `decide` (decidable fragments) close those goals automatically. The
   community verdict is that automation covers the bounded exact
   fragments and humans write proof only past them. Our bounded verifier
   IS the omega analogue for pyscriptc - the consequence: invest in the
   automatic fragment coverage (containers, division, strings) before
   any proof-assistant surface. Interactive proving is not the product.
2. **Proof erasure.** Lean separates Prop (proofs, zero runtime cost,
   erased by the compiler) from computational content, and compiles to
   native code with proofs costing nothing. This is the principled
   version of our "zero-cost disable" idea: contracts verified at
   compile time should erase entirely - no runtime checks in the shipped
   binary at all. The consequence: the end-state integration is the
   compiler discharging contracts statically and emitting NO runtime
   contract code for the proven ones, keeping runtime checks only for
   what it cannot prove. That is a better story than verify-or-crash:
   it is prove-and-erase.
3. **The small-kernel lesson.** Lean's trustworthiness rests on a small
   independent kernel that checks proof objects - automation can be
   buggy, because the kernel re-checks. mirverify.py is already the seed
   of this shape for us. The consequence: if the verifier ever reports
   "verified" for user code, the verdict should be checkable by a small
   independent path (replaying the path conditions), not trusted because
   the tool says so. Cheap to build now, expensive to retrofit.
4. **Mathlib's real lesson: spec independence at scale.** Mathlib works
   because mathematical truth exists independent of any implementation -
   the specs are theorems about reality, not restatements of code. This
   is the spec-independence law confirmed by the largest experiment ever
   run. The consequence stays as decided: proof effort concentrates
   where independent specs exist (language reference, RFCs, math), and
   agent-authored intent contracts cap at bounded checking.
5. **Honest escape valves.** Lean marks `unsafe`/`partial`/`sorry`
   explicitly and the tooling tracks them. Our unsupported/incomplete
   verdicts are the same discipline - keep them loud forever. The
   consequence: the shipped surface must never widen coverage silently;
   a verdict taxonomy with explicit unverified-surface reporting is a
   feature, not a limitation.

## The shipping shape

Three artifacts ship, in this order, each independently useful:

### Artifact 1: the contract spelling + CPython runtime (ship first)

`psccontracts` graduates from experimental into a versioned module:
requires/ensures with documented semantics - valid executable Python,
runtime-enforced under CPython, statically read by pyscriptc tooling.
Contract: semantics first, Python semantics; the same source means the
same thing in both worlds. Ships with the doc page defining the
spelling rules (leading requires, statement-form ensures before return,
len() of list parameters, the comparison/arithmetic vocabulary).

Gate: the spelling doc reviewed; runtime module unit-tested under
CPython; extraction handles the full documented vocabulary or refuses
loudly.

### Artifact 2: `pyscriptc verify` as an opt-in tool (the spike, hardened)

The verifier becomes a CLI surface. Hardening items beyond the spike:

- The mirror-verdict checker (learning 3): every "verified" verdict
  carries the path-condition structure; a small independent checker
  replays it. Spec: the verifier emits a verdict certificate, the
  checker validates certificates never trusts the search.
- Counterexample regression tests: the probe battery becomes the test
  suite, one test per verdict shape, run in CI.
- Container coverage completion: dict cells (same machinery, key array),
  strings as length-only abstraction with loud refusal past it.
- The mir interface versioning: the verifier pins against mirverify's
  structural contract, so a mir vocabulary change fails loudly at the
  boundary instead of silently mis-modeling.
- Loop invariant support (agent-authored invariants as asserts inside
  the loop body - already works; document the pattern for strengthening
  bounded verdicts toward proofs on terminating loops).

Explicitly not in this artifact: containers of non-int elements, string
contents, class instances, closures - the loud-refusal boundary.

### Artifact 3: compiler integration - prove-and-erase (the end state)

This is the Lean lesson made real, and the only piece that touches the
compiler: contracts the verifier discharges emit no runtime code;
contracts it cannot discharge emit the native check (fail-fast) or are
refused at compile time under a strict flag. Design constraint: the
memory program lands first - the emission machinery is mid-rearchitecture,
and proof-of-erasure depends on stable layout semantics.

Dependency order: artifact 1 has no dependencies. Artifact 2 depends on
artifact 1's spelling doc. Artifact 3 depends on the 0.13.0 memory
rearchitecture landing.

## What does not ship

- No theorem-proving surface: decision procedures only (learning 1).
- No verification of pyscriptc-compiler internals: census-style
  structural tests remain the right tool there.
- No dependent types, no interactive proof scripts, no tactic language.
- No coverage extension toward CPython: the runtime module works
  everywhere, but the static machinery is pyscriptc-only by design.
