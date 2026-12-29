# SPDX-License-Identifier: Apache-2.0
"""The fixed-shape base64 codec rows (issue #2232).

The encode rows take bytes and answer bytes; the decode rows take the
compiler's buffer-shaped str-or-bytes input and answer bytes. Printing each
result byte-compares the codec output and the input-shape admission against
the pinned CPython oracle.
"""

import base64

print(base64.b64encode(b"hello"))
print(base64.standard_b64encode(b"hello"))
print(base64.urlsafe_b64encode(b"\xfb\xff"))
print(base64.b64decode(b"aGVsbG8="))
print(base64.standard_b64decode(b"aGVsbG8="))
print(base64.urlsafe_b64decode(b"-_8="))
print(base64.b64decode("aGVsbG8="))
