"""The CPython-runtime half of the contract spelling.

The contract forms are valid executable Python in both worlds. Under
CPython this module is what the names resolve to: `requires` enforces
its condition at runtime, turning contract violations into fail-fast
AssertionError crashes exactly like a plain assert. Under pyscriptc's
verifier (experimental/pscverify.py) the same statements are read
statically as assumptions and discharged or refuted before the binary
ever ships - same source, same meaning, different cost assignment.

The vocabulary is deliberately minimal. `requires` covers preconditions
as leading statement-level calls, which is the spelling the verifier
extracts. Richer forms (ensures, loop invariants beyond plain asserts)
are spike follow-ups; anything imported from here and used in a way the
verifier cannot read is a loud refusal there, never a silent weakening.
"""

from __future__ import annotations


def requires(condition: bool) -> None:
    """Precondition, runtime-enforced under CPython.

    Executed where written: at function entry, before the body. A false
    condition raises AssertionError, the same failure shape a plain
    assert produces, so callers cannot tell which spelling fired - that
    indistinguishability is the compatibility contract.
    """
    if not condition:
        raise AssertionError("requires contract violated")


def ensures(condition: bool) -> None:
    """Postcondition spelled as a statement before return.

    Postconditions as leading decorators are the classic form, but the
    decorator spelling either captures closures (outside the pyscriptc
    lane) or needs decorator-specific extraction. The statement form -
    write ensures(...) on the value about to be returned - reads
    naturally in both worlds today and verifies against the same
    machinery as plain asserts.
    """
    if not condition:
        raise AssertionError("ensures contract violated")
