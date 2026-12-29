# SPDX-License-Identifier: Apache-2.0
"""startswith and endswith with [start [, end]] bounds.

The bounds wrap and clamp like a subscript, in code points for str and
bytes for bytes. An empty affix matches a non-empty or empty in-range
window and misses only when start lies past end.
"""

print("abcabc".startswith("bc", 1), "abcabc".startswith("bc", 1, 3))
print("abcabc".startswith("", 0, 2), "abcabc".startswith("", 4), "abcabc".startswith("", 7))
print("abcabc".endswith("bc", 1), "abcabc".endswith("bc", 1, 4), "abcabc".endswith("", 2, 2))
print("héllo".startswith("l", 2), "héllo".startswith("é", -4, -1), "héllo".endswith("lo", -2))
print("héllo".endswith("l", 0, 4), "héllo".endswith("é", 1, 2), "héllo".endswith("", 5))
print(b"abcabc".startswith(b"bc", 1), b"abcabc".startswith(b"bc", 1, 3))
print(b"abcabc".endswith(b"bc", 1), b"abcabc".endswith(b"bc", 1, 4), b"abcabc".startswith(b"", 7))
print(b"abc".startswith(b"bc", -2), b"abc".endswith(b"ab", 0, 2), b"abc".endswith(b"", 3))
