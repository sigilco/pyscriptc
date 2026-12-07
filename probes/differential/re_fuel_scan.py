# SPDX-License-Identifier: Apache-2.0
"""The regex fuel budget scales with the scan length (issue #1591).

A fixed budget exhausted on megabyte-scale texts whose scans are cheap
per position, because every scanned position burns a few steps per
pattern op even when the match fails at once. The budget now carries a
linear allowance per position and op, so long scans complete the way
CPython finishes them, while the exponential-backtracking patterns the
guard exists for still exhaust it at small sizes.
"""

import re


def main() -> None:
    text: str = "x" * 1000000
    hits: list[str] = re.findall(r"(?:abc|def|ghi)", text)
    print(len(hits))
    hits2: list[str] = re.findall(r"needle|haystack|thread", text)
    print(len(hits2))


main()
