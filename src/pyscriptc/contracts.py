"""Contract spellings for pyscriptc-verified programs - the runtime half.

The contract forms are valid executable Python in both worlds. Under
CPython this module is what the names resolve to: requires and ensures
enforce their conditions at runtime as fail-fast AssertionError crashes,
the exact failure shape a plain assert produces. Under pyscriptc's
verifier the same statements are read statically - requires as
assumptions, ensures as proof targets - and discharged or refuted with
concrete counterexample inputs before the binary ever ships. Same
source, same meaning, different cost assignment: that is the
compatibility contract, and nothing in this module may ever diverge
from plain-Python semantics.

Spelling rules:

- requires(condition) statements lead the function body, after the
  docstring if there is one. The vocabulary is comparisons, arithmetic,
  boolean operators, and len() of a list parameter.
- ensures(condition) is a statement form - write it on the value about
  to be returned. Postconditions in decorator form would need closures,
  which sit outside the compilable lane; the statement form reads
  naturally in both worlds.
- Loop invariants are plain asserts inside the loop body.

Anything the verifier cannot read is a loud refusal there, never a
silent weakening - the same discipline as the compiler's fences.
"""

from __future__ import annotations

__all__ = ["requires", "ensures"]

_SPELLING_VERSION = 1


def requires(condition: bool) -> None:
    """Precondition, runtime-enforced under CPython.

    Executed where written: at function entry, before the body. A false
    condition raises AssertionError, indistinguishable from a plain
    assert firing - that indistinguishability is the point.
    """
    if not condition:
        raise AssertionError("requires contract violated")


def ensures(condition: bool) -> None:
    """Postcondition spelled as a statement before return.

    Runtime-enforced under CPython exactly like requires. Under the
    verifier the statement rewrites to the assert target, so the proof
    machinery treats it identically to a plain assert at the same
    position.
    """
    if not condition:
        raise AssertionError("ensures contract violated")
