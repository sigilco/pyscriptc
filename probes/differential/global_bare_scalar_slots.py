"""Bare scalar module assigns under a `global` declaration are mutable slots.

`ratio = 1.5` without an annotation takes the same module slot the
annotated spelling does when a function declares the name `global`: the
constant type pins the slot, mutations through the declaration are visible
to every reader, and all five scalar types compose in one module.
"""

ratio = 1.5
flag = False
data = b"ab"
count = 0
name = "x"


def mutate() -> None:
    global ratio, flag, data, count, name
    ratio = ratio + 1.5
    flag = not flag
    data = data + b"c"
    count = count + 1
    name = name + "y"


mutate()
print(ratio, flag, data, count, name)
