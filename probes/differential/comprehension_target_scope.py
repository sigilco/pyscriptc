# SPDX-License-Identifier: Apache-2.0
"""Comprehension targets are scoped to the comprehension (issue #1627).

Python binds the target of a comprehension inside the comprehension, so
a sibling comprehension may reuse the name at a different type, an outer
binding of the same name survives the comprehension, and a nested
comprehension shadows the outer target. The desugar binds fresh names
and rewrites the references, so the generated loops no longer collide
with the enclosing scope.
"""


def main() -> None:
    matches: list[tuple[str, str]] = [("1", "a"), ("2", "b")]
    numbers = [int(number) for number, _ in matches]
    repeated = sorted([number for number in numbers if number > 0])
    print(repeated)
    word: str = "outer"
    letters = [ch for ch in "ab"]
    print(word, letters)
    rows = [[ch for ch in word] for word in ("xy", "z")]
    print(rows)
    shadowed = [number for number in [10] for _ in [0]]
    print(shadowed)


main()
