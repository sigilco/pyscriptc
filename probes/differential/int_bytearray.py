# SPDX-License-Identifier: Apache-2.0
"""int(bytearray): mutable byte input is read once with byte-input ASCII
whitespace, digit separators and byte-shaped invalid-literal failures."""

raw = bytearray(b"12")
print(int(raw))
raw[0] = 55
print(int(raw))
print(int(bytearray(b"  -125  ")))
print(int(bytearray(b"1_2")))
print(int(bytearray(b"+7")))


def verdict(raw: bytearray) -> str:
    try:
        int(raw)
        return "raise-miss"
    except ValueError:
        return "raise-hit"


print(verdict(bytearray()))
print(verdict(bytearray(b"  ")))
print(verdict(bytearray(b"junk")))
print(verdict(bytearray(b"\x1c1\x1c")))
print(verdict(bytearray(b"\x851\x85")))
print(verdict(bytearray(b"\xa01\xa0")))
print(verdict(bytearray(b"\t1\n")))
print(verdict(bytearray(b"1__2")))
print(verdict(bytearray(b"_12")))
print(verdict(bytearray(b"12_")))
