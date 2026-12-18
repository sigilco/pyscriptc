"""Issue #2158: the scan memo answers contained-suffix reads.

A consuming loop slices a moving window out of one backing (`rest = rest[50:]`
then the next read), so the exact (p, n) memo key never repeats and every round
re-scanned the shrinking rest: O(n^2) on the volume, measured ~100x against the
equivalent bytes decode on the vtlib feed. The memo now answers any cached
extent's contained range whose start sits past the extent's last non-ASCII byte
- that range is all ASCII, so its code-point count is its byte count. These
probes pin the correctness surface of that answer byte-exactly against the
CPython oracle: front-chop consumption over pure-ASCII and mixed backings, and
windows that cross a non-ASCII byte (the contained-suffix answer must refuse
those, and the scan still runs).
"""

from __future__ import annotations

import shutil

import pytest
from tests.test_runtime_divergences import compile_and_run, oracle_run

ZIG = shutil.which("zig") is not None

PROBES = {
    "front_chop_ascii": """
def main() -> None:
    s: str = "x" * 70 + "tail"
    big: str = s * 30
    rest: str = big
    total: int = 0
    pieces: int = 0
    while len(rest) > 60:
        total += len(rest[:50])
        pieces += 1
        rest = rest[50:]
    print(total)
    print(pieces)
    print(len(rest))

main()
""",
    "front_chop_mixed": """
def main() -> None:
    s: str = "ab" + "é" + "cd" + "ü" + "efgh" + "x" * 60
    big: str = s * 20
    rest: str = big
    total: int = 0
    pieces: int = 0
    while len(rest) > 7:
        total += len(rest[:5])
        pieces += 1
        rest = rest[3:]
    print(total)
    print(pieces)
    print(len(rest))

main()
""",
    "window_crossing": """
def main() -> None:
    s: str = "abcdefghij" + "x" * 60
    big: str = s * 10
    acc: int = 0
    word: str = ""
    i: int = 0
    while i + 10 <= len(big):
        chunk: str = big[i:i + 10]
        acc += len(chunk)
        if i == 0:
            word = chunk
        i += 10
    print(acc)
    print(word)
    mixed: str = "y" * 100 + "é" + "z" * 100
    mid: str = mixed[99:102]
    print(len(mid))
    print(mid)

main()
""",
}


@pytest.mark.skipif(not ZIG, reason="zig is required for the bin emit")
@pytest.mark.parametrize("name", sorted(PROBES))
def test_front_chop_matches_oracle(tmp_path, name: str) -> None:
    got = compile_and_run(tmp_path, name + ".py", PROBES[name])
    want = oracle_run(tmp_path, name + ".py", PROBES[name])
    assert got == want
