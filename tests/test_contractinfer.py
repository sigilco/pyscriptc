# SPDX-License-Identifier: Apache-2.0
"""The draft-contract inference contract: rules fire on justified shapes only."""

from __future__ import annotations

from pyscriptc.contractinfer import contract_infer_version, infer_contracts, render_suggestions

DIVISOR = """def ratio(total: int, count: int) -> float:
    return total / count
"""

INDEX = """def pick(xs: list[int], i: int) -> int:
    return xs[i]
"""

RANGE_LOOP = """def total(xs: list[int], n: int) -> int:
    acc = 0
    for i in range(n):
        acc = acc + xs[i]
    return acc
"""

QUIET = """def greet(name: str) -> str:
    return "hello " + name
"""

UNANNOTATED = """def ratio(total, count):
    return total / count
"""


def test_divisor_rule_fires_with_evidence_line() -> None:
    suggestions = infer_contracts(DIVISOR)
    assert len(suggestions) == 1
    s = suggestions[0]
    assert s.function == "ratio"
    assert s.clause == "requires(count != 0)"
    assert s.rule == "divisor-nonzero"
    assert s.evidence_line == 2


def test_index_rule_fires() -> None:
    suggestions = infer_contracts(INDEX)
    assert [s.clause for s in suggestions] == ["requires(0 <= i and i < len(xs))"]


def test_range_loop_rule_fires_the_provable_bound() -> None:
    suggestions = infer_contracts(RANGE_LOOP)
    clauses = [s.clause for s in suggestions]
    assert "requires(0 <= n and n <= len(xs))" in clauses
    # No weaker twin, no duplicate.
    assert len(clauses) == len(set(clauses))


def test_silence_on_shapes_rules_do_not_know() -> None:
    assert infer_contracts(QUIET) == []
    assert infer_contracts(UNANNOTATED) == []


def test_render_is_review_shaped() -> None:
    text = render_suggestions(infer_contracts(DIVISOR))
    assert "ratio:2: requires(count != 0)  # divisor-nonzero" in text


def test_version_is_positive() -> None:
    assert contract_infer_version() >= 1
