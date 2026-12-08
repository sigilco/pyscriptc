# SPDX-License-Identifier: Apache-2.0
"""`str.rindex` and `bytes.rindex` scan from the end and raise where rfind
answers -1.

The empty needle matches at the end of the string, the str form answers
code-point indexes (the scan is over UTF-8 bytes, converted back), and the
raise carries CPython's exact message: "substring not found" for str,
"subsection not found" for bytes. Both sides run this same program and the
lane byte-compares stdout.
"""

s: str = "hello world"
print(s.rindex("o"))
print(s.rindex("l"))
print(s.rindex(""))
print(s.rindex("world"))

u: str = "héllo wörld"
print(u.rindex("ö"))
print(u.rindex("é"))
print(u.rindex(""))

b: bytes = b"ababab"
print(b.rindex(b"ab"))
print(b.rindex(b""))
print(b.rindex(b"b"))

try:
    s.rindex("xyz")
except ValueError as e:
    print("str:", e)
try:
    b.rindex(b"x")
except ValueError as e:
    print("bytes:", e)
