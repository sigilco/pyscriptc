# SPDX-License-Identifier: Apache-2.0
"""list.append through a subscript or call receiver.

The push mutates the same sequence object the container read produced,
so `hits[k].append(x)` grows the list the dict holds the way CPython
does. The deslop.py audit walk collects hits into per-key lists this
way; the fence used to force a temporary binding for no semantic
reason.
"""


def main() -> None:
    hits: dict[str, list[str]] = {"a": [], "b": ["x"]}
    hits["a"].append("one")
    hits["b"].append("two")
    print(hits["a"], hits["b"])
    xs: list[list[int]] = [[1], [2]]
    xs[0].append(10)
    print(xs[0], xs[1])
    grid: dict[str, dict[str, list[int]]] = {"row": {"col": []}}
    grid["row"]["col"].append(7)
    print(grid["row"]["col"])


main()
