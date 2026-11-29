# SPDX-License-Identifier: Apache-2.0
"""The ndarray perf receipt must report both lanes and claim no arithmetic win (issue #1430).

The published figure timed whole processes, so it read as an arithmetic
comparison it never was. The receipt now prints both the process wall and
the in-process arithmetic time, labels which is which, and makes no claim
that the pack's arithmetic beats numpy's. These tests pin that shape
without running the workload: numpy is not a project dependency and the
receipt is a receipt, not a CI gate.
"""

from __future__ import annotations

import re
from pathlib import Path

from benchmarks.ndarray import receipt

ROOT = Path(__file__).resolve().parents[1]


def test_workload_scripts_time_the_arithmetic_in_process() -> None:
    """Each workload prints its own arithmetic time, measured around the loop."""
    for name, src in (
        ("compiled", receipt.COMPILED_SRC),
        ("numpy", receipt.NUMPY_SRC),
        ("list", receipt.LIST_SRC),
    ):
        assert "time.perf_counter()" in src, f"{name} lane times nothing"
        assert re.search(r"print\(f?\"\{elapsed", src), f"{name} lane prints no elapsed time"


def test_output_labels_both_lanes_and_never_claims_an_arithmetic_win() -> None:
    """The process wall is never presented as the arithmetic comparison."""
    source = (ROOT / "benchmarks" / "ndarray" / "receipt.py").read_text(encoding="utf-8")
    assert "NOT an arithmetic comparison" in source
    assert "the arithmetic receipt" in source
    # The arithmetic lane prints the true relation, whichever way it goes.
    assert "numpy's arithmetic is" in source
    assert "the pack's arithmetic is" in source


def test_the_pack_is_not_claimed_to_beat_numpy_on_arithmetic() -> None:
    """The receipt's failure bars are the launch-dominant ones, not arithmetic."""
    source = (ROOT / "benchmarks" / "ndarray" / "receipt.py").read_text(encoding="utf-8")
    assert "does not beat numpy on the process wall" in source
    assert "does not clear the list floor on the process wall" in source
