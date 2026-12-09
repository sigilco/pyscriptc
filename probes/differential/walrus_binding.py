# SPDX-License-Identifier: Apache-2.0
"""The walrus binding: the value evaluates once, the name binds in the
enclosing function scope, and reads inside either branch of the test's
statement see it. Byte-identical to CPython across the shapes the subset
lowers: if-tests, while-tests, plain expression position and rebinding.
"""

data: str = "hello"
if (n := len(data)) > 3:
    print("big", n)
else:
    print("small", n)
print("after", n)

m: int = (k := len(data) + 1)
print("expr", k, m)

count: int = 0
while (count := count + 1) < 3:
    print("loop", count)
print("done", count)

n = 10
if (n := 7) > 3:
    print("rebind", n)
