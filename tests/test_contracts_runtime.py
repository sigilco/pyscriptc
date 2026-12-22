"""The CPython-runtime half of the contract spelling: enforcement is
fail-fast AssertionError, indistinguishable from plain asserts."""

import pytest

from pyscriptc.contracts import ensures, requires


def test_requires_passes_on_true():
    requires(True)
    requires(1 < 2)


def test_requires_raises_assertionerror_on_false():
    with pytest.raises(AssertionError, match="requires contract violated"):
        requires(False)


def test_ensures_raises_assertionerror_on_false():
    with pytest.raises(AssertionError, match="ensures contract violated"):
        ensures(2 > 3)


def test_contract_inside_function_execution():
    def clamp(x: int, lo: int, hi: int) -> int:
        requires(lo <= hi)
        if x < lo:
            r = lo
        elif x > hi:
            r = hi
        else:
            r = x
        ensures(r >= lo)
        return r

    assert clamp(5, 0, 10) == 5
    assert clamp(-3, 0, 10) == 0
    with pytest.raises(AssertionError):
        clamp(5, 10, 0)


def test_failure_shape_matches_plain_assert():
    try:
        requires(False)
    except AssertionError as exc:
        assert type(exc) is AssertionError
    else:
        raise AssertionError("requires did not fire")
