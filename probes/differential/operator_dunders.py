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


class Counter:
    def __init__(self, n: int) -> None:
        self.n = n

    def __add__(self, other: "Counter") -> "Counter":
        return Counter(self.n + other.n)

    def __iadd__(self, other: "Counter") -> "Counter":
        self.n = self.n + other.n
        return self


c1: Counter = Counter(1)
c2: Counter = Counter(2)
c1 += c2
print(c1.n)

# The in-place arm mutates the receiver, so an alias observes the change;
# the plain-operator fallback would rebind and the alias would not.
c3: Counter = Counter(10)
alias: Counter = c3
c3 += c1
print(alias.n)

# A class without __iadd__ falls back to __add__ plus rebind.
v1: Vec = Vec(1, 2)
v2: Vec = Vec(3, 4)
v1 += v2
print(v1.x, v1.y)
