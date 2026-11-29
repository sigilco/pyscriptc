# SPDX-License-Identifier: Apache-2.0
# Issue #1432: `Iterator[V]` over a TypeVar. The cursor is a template like
# `T | None` (issue #412): the call site specializes it, so
# `count(iter([...]))` binds V from the cursor's element. The probe runs on
# the pinned CPython oracle and on the compiled program: the stdout, stderr
# and exit code must match byte for byte.
# ruff: noqa: UP047 - the TypeVar spelling is the construct under test
from collections.abc import Iterator
from typing import TypeVar

V = TypeVar("V")


def count(xs: Iterator[V]) -> int:
    n = 0
    for _ in xs:
        n += 1
    return n


def main() -> int:
    print(count(iter([1, 2, 3])))
    print(count(iter(["a", "b"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
