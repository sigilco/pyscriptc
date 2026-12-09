# SPDX-License-Identifier: Apache-2.0
"""Dict unpacking in displays: `{**d, "k": v}` builds a fresh dict, applying
the unpacked sources and the keyed entries left to right, later entries
overriding earlier ones exactly like CPython. The display is an expression
in any position, so the accumulation happens before the enclosing
expression evaluates.
"""

d: dict[str, int] = {"a": 1}
e: dict[str, int] = {**d, "b": 2}
print(e["a"], e["b"], len(e))
f: dict[str, int] = {**e, "a": 9}
print(f["a"], len(f))
g: dict[str, int] = {}
h: dict[str, int] = {**g, **f}
print(h["a"], h["b"], len(h))
print({**d, "x": 5}["x"])
nums: dict[int, str] = {1: "one"}
more: dict[int, str] = {**nums, 2: "two"}
print(more[1], more[2])


def takes(d: dict[str, int]) -> int:
    return d["a"] + d["b"]


print(takes({**d, "b": 10}))
