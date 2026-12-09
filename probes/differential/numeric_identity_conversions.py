# SPDX-License-Identifier: Apache-2.0
"""Identity and widening numeric conversions: int() of an int or bool and
float() of a float compile to the value itself (or the one-bit widen),
byte-identical to the oracle. Before this slice the spec rows only covered
cross-type inputs, so int(x) of an int-typed variable fenced PS2003 even
though int(x) of a constant folded.
"""

x: int = 3
print(int(x))
b: bool = True
print(int(b), int(not b))
print(float(b))
f: float = 2.5
print(float(f))
n: int = -7
print(int(n), float(n))

# the cross-type rows keep their semantics exactly
print(int(3.7), int("42"), float(3), float("0.5"))
