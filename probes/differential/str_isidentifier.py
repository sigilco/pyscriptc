# SPDX-License-Identifier: Apache-2.0
"""`str.isidentifier` answers from the generated XID range tables.

The first code point must be in the XID_Start-plus-underscore start set
and every later one in XID_Continue. The tables are derived mechanically
from the host CPython, so they cannot drift from the oracle. Both sides
run this same program and the lane byte-compares stdout.
"""

print("abc".isidentifier())
print("_abc".isidentifier())
print("a1_".isidentifier())
print("1a".isidentifier())
print("".isidentifier())
print("a b".isidentifier())
print("é".isidentifier())
print("éx1".isidentifier())
print("℘".isidentifier())
print("ª".isidentifier())
print("²".isidentifier())
print("a²".isidentifier())
print("_".isidentifier())
print("π3".isidentifier())
print("Ⅰ".isidentifier())
print("a‍b".isidentifier())
