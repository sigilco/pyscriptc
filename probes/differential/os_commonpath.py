# SPDX-License-Identifier: Apache-2.0
"""posixpath.commonpath: the longest shared leading chain of components.

The comparison is component-wise, never bytewise — `/ab` and `/a` share
only the root — and the runtime raises CPython's ValueError for an empty
sequence and for mixed absolute and relative paths. Both sides run this
same program and the lane byte-compares stdout.
"""

import os

print(os.path.commonpath(["/usr/lib", "/usr/bin"]))
print(os.path.commonpath(["/usr/lib", "/usr/lib/x"]))
print(os.path.commonpath(["a/b", "a/c"]))
print(repr(os.path.commonpath(["/"])))
print(repr(os.path.commonpath(["a", "b"])))
print(repr(os.path.commonpath(["/a/b/c", "/a/b/c"])))
print(repr(os.path.commonpath(["/ab", "/a"])))
print(repr(os.path.commonpath(["/a/", "/a/b"])))
empty: list[str] = []
try:
    os.path.commonpath(empty)
except ValueError as e:
    print("VE:", e)
try:
    os.path.commonpath(["/a", "b"])
except ValueError as e:
    print("VE2:", e)
