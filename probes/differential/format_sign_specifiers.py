# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: UP032 - the dot-format spelling is one of the constructs under test
"""New-style minus sign and invalid string-specifier messages."""


def main() -> int:
    print(format(1, "-"))
    print(format(-1, "-"))
    print(format(1.5, "-"))
    print(format(-1.5, "-"))
    print(format(1, "+"))
    print(format(1.5, " "))
    print("{:-}".format(2))
    print(f"{2.5:-}")
    for value, spec in (("x", "+"), ("x", "-"), ("x", " "), ("x", ","), ("x", "_")):
        try:
            print(format(value, spec))
            print("string-miss")
        except ValueError as e:
            print(str(e))
    return 0


print(main())
