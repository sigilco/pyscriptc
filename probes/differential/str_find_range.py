# SPDX-License-Identifier: Apache-2.0
"""The search family with both slice bounds: find, rfind, index, rindex
and count over `s[start:end]`.

The bounds wrap and clamp like a subscript, in code points for str and
bytes for bytes; the match must lie entirely inside the window. The
empty needle matches at start when start <= end, and count answers the
window length plus one. Both sides run this same program and the lane
byte-compares stdout.
"""

print("abcabc".find("bc", 0, 2), "abcabc".find("bc", 0, 3), "abcabc".find("bc", 1, 3))
print("abcabc".find("", 0, 2), "abcabc".find("", 5, 2), "abcabc".find("", 2, 2))
print("abcabc".find("c", -3, -1), "abcabc".rfind("b", 0, 4))
print("abcabc".count("bc", 0, 3), "aaa".count("aa", 0, 2), "aaa".count("", 0, 2))
print("abc".find("c", 0, 100), "abc".find("a", -100, 100))
print("héllo".find("llo", 1, 5), "héllo".count("l", 2, 4))
print("abcabc".index("c", 2, 5), "abcabc".rindex("c", 0, 4))
print("aaaa".count("aa", 1), "abcabc".rfind("bc", 1), "abcabc".index("a", 1))
print(b"abcabc".find(b"bc", 0, 2), b"abc".count(b"b", 0, 1))
print(b"abab".index(b"b", 1), b"abab".rindex(b"a", 0, 3))
print(b"abcabc".count(b"bc", 0, 3), b"aaa".count(b"", 0, 2))
try:
    "abc".index("x", 0, 2)
except ValueError as e:
    print("str:", e)
try:
    b"ab".rindex(b"x", 0, 2)
except ValueError as e:
    print("buf:", e)
