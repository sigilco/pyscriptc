"""`scalar + obj` dispatches to the right operand's reflected dunder exactly
like CPython's second arm: statically, type-matched, after the forward arm."""


class Vec:
    def __init__(self, x: int) -> None:
        self.x = x

    def __radd__(self, other: int) -> "Vec":
        return Vec(self.x + other)

    def __rsub__(self, other: int) -> "Vec":
        return Vec(other - self.x)

    def __rmul__(self, other: int) -> "Vec":
        return Vec(self.x * other)

    def value(self) -> int:
        return self.x


class Both:
    # forward AND reflected: `a + b` where a is Both takes the forward arm
    def __init__(self, x: int) -> None:
        self.x = x

    def __add__(self, other: int) -> "Both":
        return Both(self.x + other + 100)

    def __radd__(self, other: int) -> "Both":
        return Both(self.x + other)

    def value(self) -> int:
        return self.x


v: Vec = Vec(3)
n: int = 10
print((n + v).value(), (n - v).value(), (n * v).value())
print((10 + v).value(), (2 * v).value())
b: Both = Both(5)
print((1 + b).value(), (b + 1).value())
# chained reflected: (n + v) is a Vec, so Vec + int... Vec has no __add__
# and int has no reflected - this fences. skip.
