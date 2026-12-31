"""Scaling exponent estimator noise discipline (issue #2851)."""

from __future__ import annotations

import math

from benchmarks.scaling.run import _exponent


def _rows(values: list[float]) -> list[dict[str, float | int]]:
    return [{"n": n, "native_ms": value} for n, value in zip([2000, 5000, 10000, 20000], values, strict=True)]


def test_endpoint_noise_does_not_fabricate_superlinear_exponent() -> None:
    # The 2026-12-31 nightly json_loads series: the final pair alone is
    # exponent 1.38 because one few-millisecond endpoint was noisy, while the
    # whole series is ordinary linear growth.
    rows = _rows([1.17, 2.15, 3.48, 9.06])
    final_pair = math.log(9.06 / 3.48) / math.log(2)
    assert final_pair > 1.3
    got = _exponent(rows, "native_ms")
    assert got is not None
    assert got < 1.0


def test_consistent_superlinear_series_still_reports_a_high_exponent() -> None:
    rows = _rows([n**1.6 / 100000.0 for n in [2000, 5000, 10000, 20000]])
    got = _exponent(rows, "native_ms")
    assert got is not None
    assert got > 1.5
