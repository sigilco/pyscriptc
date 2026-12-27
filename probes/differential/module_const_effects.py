# SPDX-License-Identifier: Apache-2.0
"""Module-level constant initializers evaluate once, in source order, at
module init (issue #1655). A constant the fold declines owes its effects
at import time whether or not anything reads the name; pure literals stay
elided. Both sides run this same program and the lane byte-compares
stdout, stderr and the exit code."""

print("start")

# Non-raising arithmetic the fold declines (large exponent): the init
# emission is semantically invisible, the value reifies at the read.
big: int = 2**62
print("after big")

scale: int = 3
scaled: int = scale * 7
print("after scaled")

# A read constant carries the value the init computed.
print(scaled)

# Nested pure containers owe no init and still read correctly.
pairs: list[tuple[int, int]] = [(1, 2), (3, 4)]
print(pairs[0][0] + pairs[1][1])

# A tuple constant can be named first and then nested in another module
# constant. The element reads keep the tuple shape either way.
pair: tuple[str, str] = ("x", "label")
rows: list[tuple[str, str]] = [pair, ("y", "other")]
print(rows[0][0], rows[0][1], rows[1][0], rows[1][1])

print("end")
