"""Root conftest: make `pytest -n auto` use the resource-bounded worker count.

`--update-goldens` re-blesses the emitter golden corpus from the current
emitter output. The golden test (`tests/test_emitter_goldens.py`) uses it
after an intentional emitter change, so the corpus diff is the review artifact.
"""

from __future__ import annotations

import os

import pytest
from scripts.pytest_workers import workers

# Issue #2231: the default compile always compiles, but the suite's
# refusal-expectation tests predate the flip and assert the strict
# contract. Setting PYSC_STRICT session-wide keeps every one of those
# compile invocations — subprocess or in-process — on the pre-flip
# semantics they test; the always-compiles behavior is covered by tests
# that pass --no-strict explicitly. `os.environ` mutation here, before
# xdist spawns workers, propagates to every child.
os.environ["PYSC_STRICT"] = "1"


def pytest_xdist_auto_num_workers(config):
    return workers()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--update-goldens",
        action="store_true",
        default=False,
        help="rewrite the emitter golden corpus from the current emitter output",
    )
