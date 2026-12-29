# SPDX-License-Identifier: Apache-2.0
"""Byte-exact surface of mixed scalar/object unions."""


class Base:
    def __init__(self) -> None:
        self.n = 1

    def bump(self) -> None:
        self.n += 1

    def __repr__(self) -> str:
        return "Base(" + str(self.n) + ")"


class Child(Base):
    pass


def scalar(x: int | str) -> str:
    if isinstance(x, int):
        return "int" + str(x + 1)
    return "str" + x


def mixed(x: list[int] | str) -> int:
    if isinstance(x, list):
        x.append(2)
        return len(x)
    return len(x)


def optional(x: int | str | None) -> str:
    if x is None:
        return "none"
    if isinstance(x, int):
        return "int" + str(x)
    return "str" + x


def truth_input(x: int | str | None) -> int:
    return 1 if x else 0


def show(x: bool | bytes | float | dict[str, int] | Base) -> str:
    return str(x) + "|" + repr(x) + "|" + f"{x}"


def matched(x: int | str | None) -> str:
    match x:
        case int():
            return "mi" + str(x + 1)
        case str():
            return "ms" + x.upper()
        case None:
            return "mnone"
    return "missing"


def numeric(x: bool | int | float, y: int | float) -> str:
    return ("T" if x == y else "F") + ("T" if x != y else "F")


def consume(a: int, b: int) -> int:
    return a * 10 + b


def reverse_numeric(x: int | float, y: bool | int | float) -> str:
    return ("T" if x == y else "F") + ("T" if x != y else "F")


def never_numeric(x: int | float, text: str) -> str:
    return ("T" if x == text else "F") + ("T" if x != text else "F")


def numeric_narrow(x: bool | int) -> int:
    if isinstance(x, int):
        return x + 1
    return 0


def class_overlap(x: Base | Child) -> str:
    if isinstance(x, Base):
        return "baseish"
    if isinstance(x, Child):
        return "child"
    return "never"


def scalar_overlap(x: int | Base | Child) -> str:
    if isinstance(x, Child):
        return "child"
    if isinstance(x, Base):
        return "base"
    return "int"


print(scalar(1), scalar("a"))
values: list[int | str] = [1, "a", 2]
for value in values:
    print(scalar(value))
box: list[int] | str = [1]
print(mixed(box), len(box))
print(optional(1), optional("x"), optional(None))
print(matched(1), matched("x"), matched(None))
print("truth", truth_input(0), truth_input(""), truth_input("x"), truth_input(None))
print(show(True), show(b"b"), show(1.5), show({"x": 1}), show(Base()))
print(numeric(True, 1), numeric(1, 1.0), numeric(False, 1), numeric(2.5, 2))
print(reverse_numeric(1, True), reverse_numeric(1.0, 1), reverse_numeric(2.5, 2))
box2: list[int] | str = [1]
print(consume(mixed(box2), len(box2)))
print(never_numeric(1, "1"), never_numeric(2.5, "x"))
print(numeric_narrow(True), numeric_narrow(2), class_overlap(Base()), class_overlap(Child()))
print(scalar_overlap(1), scalar_overlap(Base()), scalar_overlap(Child()))
obj: Base | str = Child()
if isinstance(obj, Child):
    obj.bump()
    print("child", obj.n)
print(bool(obj), str(obj), repr(obj))
left: Base | str = Base()
right: Base | str = left
other: Base | str = "x"
print(left == right, left != other)
