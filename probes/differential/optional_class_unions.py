# SPDX-License-Identifier: Apache-2.0
"""Optional unions over class arms: representation, narrowing and spellings."""

from typing import Optional, Union


class Cat:
    def __init__(self) -> None:
        self.name: str = "cat"
        self.lives: int = 0

    def sound(self) -> str:
        return "meow"


class Dog:
    def __init__(self) -> None:
        self.name: str = "dog"

    def sound(self) -> str:
        return "woof"


Pet = Cat | Dog


def describe(x: Cat | Dog | None) -> str:
    if x is None:
        return "none"
    if isinstance(x, Cat):
        return "cat:" + x.sound()
    return "dog:" + x.sound()


def describe_combined(x: Cat | Dog | None) -> str:
    if x is not None and isinstance(x, Cat):
        return "combined-cat:" + x.sound()
    if x is not None and isinstance(x, Dog):
        return "combined-dog:" + x.sound()
    return "combined-none"


def describe_alias(x: Pet | None) -> str:
    if x is not None:
        if isinstance(x, Cat):
            return "alias-cat:" + x.sound()
        return "alias-dog:" + x.sound()
    return "alias-none"


def describe_union(x: Union[Cat, Dog, None]) -> str:
    if x is None:
        return "union-none"
    if isinstance(x, Dog):
        return "union-dog:" + x.sound()
    return "union-cat:" + x.sound()


def describe_optional(x: Optional[Cat | Dog]) -> str:
    if x is not None and isinstance(x, Cat):
        return "optional-cat:" + x.sound()
    if x is not None and isinstance(x, Dog):
        return "optional-dog:" + x.sound()
    return "optional-none"


def describe_false_and(x: Cat | Dog) -> str:
    if isinstance(x, Cat) and x.lives > 0:
        return "positive-cat"
    if isinstance(x, Dog):
        return "false-dog:" + x.sound()
    return "false-cat:" + x.sound()


def make(which: int) -> Cat | Dog | None:
    if which == 0:
        return Cat()
    if which == 1:
        return Dog()
    return None


def plain() -> Cat | Dog:
    return Cat()


def main() -> int:
    x0: Cat | Dog | None = Cat()
    x1: Cat | Dog | None = Dog()
    x2: Cat | Dog | None = None
    print(describe(x0))
    print(describe(x1))
    print(describe(x2))
    print(describe_combined(x0))
    print(describe_combined(x1))
    print(describe_combined(x2))
    print(describe_alias(x0))
    print(describe_alias(x1))
    print(describe_alias(x2))
    print(describe_union(x0))
    print(describe_union(x1))
    print(describe_union(x2))
    print(describe_optional(x0))
    print(describe_optional(x1))
    print(describe_optional(x2))
    print(describe(make(0)))
    print(describe(make(1)))
    print(describe(make(2)))
    u: Cat | Dog = plain()
    x3: Cat | Dog | None = u
    print(describe(x3))
    print(describe_false_and(Cat()))
    print(describe_false_and(Dog()))
    return 0


print(main())
