# SPDX-License-Identifier: Apache-2.0
# re.compile row: the fill lane keeps positional, keyword and from-import
# spellings while the emitter constructs the same Pattern object.
import re
from re import compile as build

print(re.compile("[a-z]+").pattern)
print(re.compile("[a-z]+", 0).pattern)
print(re.compile("[a-z]+", flags=0).pattern)
print(re.compile(pattern="[a-z]+").pattern)
print(build("[0-9]+").pattern)

pat = re.compile("ab", re.IGNORECASE)
m: re.Match | None = pat.search("--AB--")
if m is not None:
    print(m.group(0), m.start(), m.end())
