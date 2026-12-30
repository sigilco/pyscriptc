# SPDX-License-Identifier: Apache-2.0
from collections.abc import Iterator


def probe_main() -> None:
    xs: list[int] = [5, 6, 7]
    it: Iterator[int] = iter(xs)
    same: Iterator[int] = iter(it)
    fresh: Iterator[int] = iter(xs)
    print(it is same)
    print(it is fresh)
    print(it is not fresh)
    print(fresh is iter(fresh))


probe_main()
