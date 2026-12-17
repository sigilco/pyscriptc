"""Iteration over list[bool]: plain for and itertools.chain.

Both shapes fenced PS2002 before the gate widening; bool indexing already
lowered, so the iteration machinery is type-generic past the gate.
"""

import itertools


def count_flags() -> int:
    total = 0
    for b in [True, False, True, True, False]:
        if b:
            total += 1
    return total


print(count_flags())
for b in [True, False]:
    print(b)

out = ""
for b in itertools.chain([True, False], [True]):
    out += str(b) + " "
print(out)
