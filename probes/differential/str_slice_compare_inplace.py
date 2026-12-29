# SPDX-License-Identifier: Apache-2.0
"""Step-1 slice equality keeps exact bounds and Unicode behavior.

The checksum exercises equality and inequality against constants and owned
strings, empty selections, clamped bounds, negative starts and mixed-width
UTF-8. A stepped compare remains on the copying path but must keep the same
answer beside the fast-path cases.
"""


def run() -> int:
    s: str = "abcdef"
    u: str = "aé😀b€𐍈c"
    needle: str = "é😀b€"
    total: int = 0

    for yes in [
        s[1:4] == "bcd",
        s[1:4] != "bce",
        s[-3:] == "def",
        s[:-4] == "ab",
        s[99:120] == "",
        s[-99:2] == "ab",
        s[3:1] == "",
        u[1:5] == needle,
        u[1:5] != "é😀b",
        u[-6:-2] == "😀b€𐍈",
        u[2:2] == "",
        (s + "gh")[5:8] == "fgh",
        s[1:4] == ("b" + "cd"),
    ]:
        if yes:
            total = total * 3 + 1
        else:
            total = total * 3 + 2

    stepped: str = s[::2]
    if stepped == "ace":
        total += 11
    if s[::2] == "ace":
        total += 13
    print(stepped, s[1:4], u[1:5], len(u))
    return total % 1000003


print(run())
