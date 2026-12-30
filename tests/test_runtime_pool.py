# SPDX-License-Identifier: Apache-2.0
"""The pure-Python half of the worker-pool veneer (issue #2751)."""

from __future__ import annotations

import pytest

from pyscriptc._runtime_pool import pool_map


def square(value: int) -> int:
    if value == 4:
        raise ValueError("bad four")
    return value * value


def test_pool_map_orders_results_by_input() -> None:
    assert pool_map(square, [1, 2, 3, 5], 3) == [1, 4, 9, 25]


def test_pool_map_supports_keywords_and_empty_input() -> None:
    assert pool_map(fn=square, xs=[], workers=2) == []


def test_pool_map_rejects_zero_workers() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        pool_map(square, [1], 0)


def test_pool_map_reraises_the_input_order_exception_after_join() -> None:
    with pytest.raises(ValueError, match="bad four"):
        pool_map(square, [1, 2, 3, 4, 5], 2)
