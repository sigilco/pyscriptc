# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Protocol


class Base:
    def kind(self) -> str:
        return "base"

    def describe(self) -> str:
        return self.kind()


class Sub(Base):
    def __init__(self, extra: int) -> None:
        self.extra = extra

    def kind(self) -> str:
        return "sub" + str(self.extra)


class Other(Base):
    def kind(self) -> str:
        return "other"


def make(flag: bool) -> Base:
    if flag:
        return Sub(2)
    return Other()


def take(b: Base) -> str:
    return b.describe() + "/" + b.kind()


print(take(make(True)))
print(take(make(False)))
print(take(Base()))

b: Base = Sub(3)
print(b.kind())
b = Other()
print(b.kind())
b = Base()
print(b.kind())


class Shape(ABC):
    @abstractmethod
    def area(self) -> int: ...

    def label(self) -> str:
        return "area" + str(self.area())


class Square(Shape):
    def __init__(self, side: int) -> None:
        self.side = side

    def area(self) -> int:
        return self.side * self.side


class Circle(Shape):
    def area(self) -> int:
        return 3


def measure(s: Shape) -> str:
    return s.label() + ":" + str(s.area())


print(measure(Square(4)))
print(measure(Circle()))


class Greeter(Protocol):
    def greet(self, mark: str = "!") -> str: ...


class Impl(Greeter):
    def greet(self, mark: str = "!") -> str:
        return "impl" + mark


class Alt(Greeter):
    def greet(self, mark: str = "!") -> str:
        return "alt" + mark


def greet(g: Greeter) -> str:
    return g.greet() + g.greet("?")


print(greet(Impl()))
print(greet(Alt()))


class LooseGreeter:
    def greet(self, mark: str = "!") -> str:
        return "loose" + mark


print(greet(LooseGreeter()))


def greet_all(values: list[Greeter]) -> str:
    out = ""
    for value in values:
        out += value.greet() + ","
    return out


loose_values: list[Greeter] = []
loose_values.append(LooseGreeter())
print(greet_all(loose_values))
print(greet_all([Impl(), LooseGreeter()]))


class NameContract(Protocol):
    @property
    def label(self) -> str: ...


class LooseNamed:
    @property
    def label(self) -> str:
        return "loosenamed"


def label_of(value: NameContract) -> str:
    return value.label


print(label_of(LooseNamed()))


class Bridge(Protocol):
    def greet(self) -> str:
        return "bridge"


class BridgeImpl(Bridge):
    def greet(self) -> str:
        return "bridgeimpl"


def bridge(b: Bridge) -> str:
    return b.greet()


print(bridge(BridgeImpl()))


class Named:
    @property
    def name(self) -> str:
        return "named"

    def __repr__(self) -> str:
        return "Named()"


class Renamed(Named):
    @property
    def name(self) -> str:
        return "renamed"

    def __repr__(self) -> str:
        return "Renamed()"


def show(n: Named) -> str:
    return n.name + "/" + str(n) + "/" + repr(n) + "/" + f"{n}"


print(show(Renamed()))
print(show(Named()))


class Scan(Protocol):
    def scan(self) -> str: ...


class ScanImpl(Base, Scan):
    def scan(self) -> str:
        return "scanimpl"


def scan(s: Scan) -> str:
    return s.scan()


print(scan(ScanImpl()))


class AddBase:
    def __add__(self, other: AddBase) -> str:
        return "addbase"

    def __eq__(self, other: AddBase) -> bool:
        return True


class AddSub(AddBase):
    def __add__(self, other: AddBase) -> str:
        return "addsub"

    def __eq__(self, other: AddBase) -> bool:
        return False


def add(x: AddBase) -> str:
    return x + AddBase()


def eq(x: AddBase) -> bool:
    return x == AddBase()


print(add(AddSub()))
print(eq(AddSub()))


class ChainA(ABC):
    @abstractmethod
    def chain(self) -> str: ...


class ChainB(ChainA):
    pass


class ChainC(ChainB):
    def chain(self) -> str:
        return "chainc"


def use_chain(x: ChainB) -> str:
    return x.chain()


print(use_chain(ChainC()))


def eval_order() -> str:
    x: AddBase = AddSub()
    return x + ((x := AddBase(), AddBase())[1])


print(eval_order())


def eq_order() -> bool:
    x: AddBase = AddSub()
    return x == ((x := AddBase(), AddBase())[1])


print(eq_order())


def collect(items: list[Base], table: dict[str, Base]) -> str:
    out = ""
    for item in items:
        out += item.kind() + ","
    out += table["x"].kind() + "," + table["y"].kind()
    return out


typed: list[Base] = []
typed.append(Sub(5))
typed.append(Base())
table: dict[str, Base] = {"x": Sub(5), "y": Base()}
table["x"] = Sub(5)
print(collect(typed, table))
print(collect([Sub(5), Base()], {"x": Sub(5), "y": Base()}))


def optional_kind(x: Base | None) -> str:
    if x is None:
        return "none"
    return x.kind()


print(optional_kind(Sub(7)))
print(optional_kind(None))


class PairBase:
    def pair(self, other: PairBase) -> str:
        return "base/" + other.mark()

    def mark(self) -> str:
        return "base"


class PairSub(PairBase):
    def pair(self, other: PairBase) -> str:
        return "sub/" + other.mark()

    def mark(self) -> str:
        return "sub"


def method_eval_order() -> str:
    x: PairBase = PairBase()
    return x.pair((x := PairSub(), PairSub())[1])


print(method_eval_order())


class SuperBase:
    def kind(self) -> str:
        return "superbase"


class SuperSub(SuperBase):
    def kind(self) -> str:
        return "supersub+" + super().kind()


def super_kind(value: SuperBase) -> str:
    return value.kind()


print(super_kind(SuperSub()))
