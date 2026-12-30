# SPDX-License-Identifier: Apache-2.0
"""int(text, 0) base inference, including its invalid-literal messages."""

cases: list[str] = [
    "0",
    "00",
    "0_0",
    "1_0",
    "0x10",
    "0X_10",
    "0o17",
    "0O10",
    "0b101",
    "0B10",
    "+0x10",
    "-0o10",
    "+0B_101",
    "-0Xf",
    " 0x10 ",
    "000",
    "00_0",
    "0_00",
    "0b_1",
    "0o_7",
    "0b1_0",
    "0o1_0",
    "010",
    "01",
    "0001",
    "0_1",
    "00_1",
    "0__0",
    "00x1",
    "0_0x1",
    "000x1",
    "0x",
    "0x_",
    "0xg",
    "0b2",
    "_10",
    "10_",
]

for text in cases:
    try:
        print(repr(text), int(text, 0))
    except ValueError as e:
        print(repr(text), "err", str(e))

print("keyword", int("0o17", base=0), int("0b11", base=0))
print("bytes", int(b"0x10", 0), int(b"0o17", base=0))
