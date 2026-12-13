"""Implicit union aliases and the str-mixin enum spelling.

`Pet = Union[Cat, Dog]` and `Pet = Cat | Dog` bind in the annotation
namespace exactly like PEP 613's explicit `: TypeAlias` spelling, and the
`Union[...]` typing spelling means the same tagged sum the `|` spelling
means. `class Status(str, Enum)` is CPython's documented StrEnum spelling:
the mixin members answer as strs.
"""

from enum import Enum
from typing import Union


class Cat:
    def sound(self) -> str:
        return "meow"


class Dog:
    def sound(self) -> str:
        return "woof"


Pet = Union[Cat, Dog]
PetOr = Cat | Dog


class Status(str, Enum):
    OK = "ok"
    BAD = "bad"


def describe(p: Pet) -> str:
    if isinstance(p, Cat):
        return "cat says " + p.sound()
    return "dog says " + p.sound()


def describe_or(p: PetOr) -> str:
    if isinstance(p, Dog):
        return "dog says " + p.sound()
    return "cat says " + p.sound()


def main() -> int:
    c: Pet = Cat()
    d: Pet = Dog()
    print(describe(c))
    print(describe(d))
    print(describe_or(c))
    print(describe_or(d))
    print(isinstance(c, Cat), isinstance(c, Dog))
    print(Status.OK.value)
    print(len(Status.BAD.value))
    print(Status.OK.value + "!")
    # Value-shaped lookalikes never enter the alias namespace.
    xs: list[int] = [10, 20]
    x = xs[0]
    print(x)
    a = 1
    b = 2
    print(a | b)
    return 0


print(main())
