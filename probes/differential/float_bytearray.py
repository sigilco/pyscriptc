# SPDX-License-Identifier: Apache-2.0
"""float(bytearray): mutable byte input is read once with byte-input ASCII
whitespace and invalid literals raise ValueError, byte-matching the oracle."""

import math

raw = bytearray(b"12.3")
print(repr(float(raw)))
raw[0] = 55
print(repr(float(raw)))
print(repr(float(bytearray(b"  -1.25e2  "))))
print(repr(float(bytearray(b"1_2.3_4"))))
print(repr(float(bytearray(b"+Infinity"))))
print(math.isnan(float(bytearray(b"nan"))))


def verdict(raw: bytearray) -> str:
    try:
        float(raw)
        return "raise-miss"
    except ValueError:
        return "raise-hit"


print(verdict(bytearray()))
print(verdict(bytearray(b"junk")))
print(verdict(bytearray(b"\x1c1\x1c")))
print(verdict(bytearray(b"\x851\x85")))
print(verdict(bytearray(b"\xa01\xa0")))
print(verdict(bytearray(b"\t1\n")))
print(verdict(bytearray(b"1__2")))
print(verdict(bytearray(b"1.2e_2")))
print(verdict(bytearray(b"0x1.2p3")))
print(verdict(bytearray(b"-0x1")))
