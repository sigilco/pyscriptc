# SPDX-License-Identifier: Apache-2.0
# hash constructor rows: every generated constructor keeps the same streaming
# context in its zero-argument form and folds the buffer in its one-shot form.
import hashlib
from hashlib import sha256

print(hashlib.md5(b"abc").hexdigest())
print(hashlib.sha1(b"abc").hexdigest())
print(sha256(b"abc").hexdigest())
print(hashlib.sha384(b"abc").hexdigest())
print(hashlib.sha512(b"abc").hexdigest())
print(hashlib.blake2b(b"abc").hexdigest())
print(hashlib.blake2s(b"abc").hexdigest())
print(hashlib.sha3_224(b"abc").hexdigest())
print(hashlib.sha3_256(b"abc").hexdigest())
print(hashlib.sha3_384(b"abc").hexdigest())
print(hashlib.sha3_512(b"abc").hexdigest())

h = sha256()
h.update(b"ab")
print(h.hexdigest())
print(sha256(b"ab").hexdigest())
empty = hashlib.sha3_512()
print(empty.hexdigest())
print(hashlib.sha3_512(b"").hexdigest())
