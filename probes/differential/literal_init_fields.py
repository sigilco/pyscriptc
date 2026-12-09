# SPDX-License-Identifier: Apache-2.0
"""Literal constructor assignments register fields: `self.x = 0` in a written
__init__ takes the literal's own type, the answer the constant has in every
other position. Before this slice only parameter-sourced and annotated
assignments registered, so the most common constructor spelling in real
Python fenced PS2001 at the first read.
"""


class Counter:
    def __init__(self) -> None:
        self.i = 0
        self.name = "counter"
        self.rate = 1.5
        self.on = True

    def bump(self) -> int:
        self.i = self.i + 1
        return self.i


c: Counter = Counter()
print(c.bump(), c.bump(), c.name, c.rate, c.on)


class Vec:
    def __init__(self) -> None:
        self.x = -1
        self.y = -2.5

    def flip(self) -> None:
        self.x = -self.x
        self.y = -self.y


v: Vec = Vec()
print(v.x, v.y)
v.flip()
print(v.x, v.y)


class Mixed:
    def __init__(self, seed: int) -> None:
        self.from_param = seed
        self.from_literal = 10
        self.annotated: int = 5


m: Mixed = Mixed(7)
print(m.from_param, m.from_literal, m.annotated)
