# SPDX-License-Identifier: Apache-2.0
"""list.reverse over object-shaped cells.

Reversing a sequence creates and destroys no references: it only swaps
the cells, so class instances and nested containers take the same lane
as the scalar element kinds.
"""


class Token:
    value: int

    def __init__(self, value: int) -> None:
        self.value = value


tokens: list[Token] = [Token(1), Token(2), Token(3)]
tokens.reverse()
print(tokens[0].value, tokens[1].value, tokens[2].value)
rows: list[list[float]] = [[1.0], [2.0], [3.0]]
rows.reverse()
print(rows[0][0], rows[1][0], rows[2][0])
empty: list[Token] = []
empty.reverse()
print(len(empty), len(tokens), len(rows))
