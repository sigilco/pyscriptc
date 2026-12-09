# SPDX-License-Identifier: Apache-2.0
"""Arithmetic operator dunders on user classes: `a + b` dispatches to the
class's own `__add__` exactly like the explicit call, statically resolved.
Byte-identical to CPython for the direct-dispatch shapes; reflected
operators (`__radd__`) keep their fence for now.
"""


class Vec:
    def __init__(self, x: int, y: int) -> None:
        self.x = x
        self.y = y

    def __add__(self, other: "Vec") -> "Vec":
        return Vec(self.x + other.x, self.y + other.y)

    def __sub__(self, other: "Vec") -> "Vec":
        return Vec(self.x - other.x, self.y - other.y)

    def __mul__(self, other: "Vec") -> "Vec":
        return Vec(self.x * other.x, self.y * other.y)

    def __mod__(self, other: "Vec") -> "Vec":
        return Vec(self.x % other.x, self.y % other.y)

    def __pow__(self, other: "Vec") -> "Vec":
        return Vec(self.x**other.x, self.y**other.y)


a: Vec = Vec(4, 6)
b: Vec = Vec(2, 3)
c: Vec = a + b
print(c.x, c.y)
d: Vec = a - b
print(d.x, d.y)
e: Vec = a * b
print(e.x, e.y)
f: Vec = a % b
print(f.x, f.y)
g: Vec = a**b
print(g.x, g.y)


class Money:
    def __init__(self, cents: int) -> None:
        self.cents = cents

    def __add__(self, other: "Money") -> "Money":
        return Money(self.cents + other.cents)


def spend(a: Money, b: Money) -> Money:
    return a + b


print(spend(Money(100), Money(23)).cents)
