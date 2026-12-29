# SPDX-License-Identifier: Apache-2.0
"""Closed-dispatch protocol slice: a common method over a class union."""


class Cat:
    def __init__(self) -> None:
        self.name: str = "cat"
        self.count: int = 0

    def sound(self, loud: bool = False) -> str:
        if loud:
            return "MEOW"
        return "meow"

    def touch(self) -> None:
        self.count = self.count + 1


class Dog:
    def __init__(self) -> None:
        self.name: str = "dog"
        self.count: int = 0

    def sound(self, loud: bool = False) -> str:
        if loud:
            return "WOOF"
        return "woof"

    def touch(self) -> None:
        self.count = self.count + 2


def make(which: int) -> Cat | Dog:
    print("make", which)
    if which == 0:
        return Cat()
    return Dog()


def side() -> bool:
    print("side")
    return True


def render(x: Cat | Dog, loud: bool) -> str:
    return x.sound(loud)


def render_default(x: Cat | Dog) -> str:
    return x.sound()


def render_keyword(x: Cat | Dog) -> str:
    return x.sound(loud=True)


def toucher(x: Cat | Dog) -> None:
    x.touch()


def make_dog() -> Cat | Dog:
    return Dog()


def render_rebinding_argument(x: Cat | Dog) -> str:
    return x.sound((x := make_dog()) is not None)


def main() -> int:
    c: Cat | Dog = Cat()
    d: Cat | Dog = Dog()
    print(render(c, False))
    print(render(d, True))
    print(render_default(c))
    print(render_keyword(d))
    print(make(0).sound())
    print(render(make(1), side()))
    print(render_rebinding_argument(Cat()))
    toucher(c)
    toucher(d)
    if isinstance(c, Cat):
        print(c.count)
    if isinstance(d, Dog):
        print(d.count)
    return 0


print(main())
