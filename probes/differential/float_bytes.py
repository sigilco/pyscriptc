# SPDX-License-Identifier: Apache-2.0
"""float(bytes): ASCII whitespace, signs, digit separators, exponents,
inf/nan and the invalid-literal ValueError byte-match the oracle."""

import math

print(repr(float(b"0")))
print(repr(float(b"12.3")))
print(repr(float(b"  -1.25e2  ")))
print(repr(float(b"1_2.3_4")))
print(repr(float("1_2.3_4")))
print(repr(float(b"+Infinity")))
print(math.isnan(float(b"nan")))
try:
    float(b"junk")
    print("raise-miss")
except ValueError:
    print("raise-hit")


def verdict(raw: bytes) -> str:
    try:
        float(raw)
        return "raise-miss"
    except ValueError:
        return "raise-hit"


print(verdict(b"\x1c1\x1c"))
print(verdict(b"\x851\x85"))
print(verdict(b"\xa01\xa0"))
print(verdict(b"\t1\n"))
print(verdict(b"1__2"))
print(verdict(b"1.2e_2"))
print(verdict(b"0x1.2p3"))
print(verdict(b"-0x1"))
print(verdict(b"1e9999"))
print(verdict(b"1e-9999"))
