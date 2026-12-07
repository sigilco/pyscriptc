# SPDX-License-Identifier: Apache-2.0
"""`strip`/`lstrip`/`rstrip` with a chars argument strip a SET of code
points, not an affix.

The str scan decodes the edge code point and tests membership in the
chars set (itself a code-point set); the bytes scan tests byte
membership. An empty chars set strips nothing, and the chars set is
unordered. Both sides run this same program and the lane byte-compares
stdout.
"""

print(repr("xabx".strip("x")))
print(repr("xyabxy".strip("xy")))
print(repr("yxabxy".strip("xy")))
print(repr("éabé".strip("é")))
print(repr(" éabé ".strip(" é")))
print(repr("aaa".strip("a")))
print(repr("".strip("x")))
print(repr("abc".strip("")))
print(repr("abc".lstrip("ca")))
print(repr("abc".rstrip("ca")))
print(repr("abc".strip("abc")))
print(repr("πxπxπ".strip("π")))
print(repr(b"xabx".strip(b"x")))
print(repr(b"abc".lstrip(b"ca")))
print(repr(b"abc".rstrip(b"ca")))
print(repr(b"abc".strip(b"")))

print(repr("aaa".replace("a", "b", 2)))
print(repr("abc".replace("", "x", 2)))
print(repr("abc".replace("", "x", 0)))
print(repr("aaa".replace("a", "b", 0)))
print(repr("aaa".replace("a", "b", -1)))
print(repr("aaaa".replace("aa", "b", 1)))
print(repr(b"aaa".replace(b"a", b"b", 1)))
