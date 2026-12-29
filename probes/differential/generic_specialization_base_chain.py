# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: UP046, UP047 - the PEP 484 TypeVar spelling is the construct under test
"""Differential probe: a specialized generic class keeps its base chain (issue #2517).

The program lane compiles one file, so this mirrors the class graph of the
cross-module regression in tests/test_cross_module_base.py: a generic class
inherits through an intermediate base, specializes at a call site, and reads
the transitive base's method through the specialized instance.
"""

from typing import Generic, TypeVar

T = TypeVar("T")


class Base:
    def value(self) -> int:
        return 7


class Mid(Base):
    pass


class G(Mid, Generic[T]):
    def __init__(self, item: T) -> None:
        self.item = item


def make() -> G[int]:
    return G(3)


print(make().value())
