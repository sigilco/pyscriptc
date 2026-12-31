# SPDX-License-Identifier: Apache-2.0
"""Builtin format(value, spec) reuses the f-string scalar format surface."""


def side(value: float) -> float:
    print("side")
    return value


def main() -> int:
    x: float = 123.34
    print(format(x, "00"))
    print(format(x, "00f"))
    print(format(x, "00e"))
    print(format(x, "00g"))
    print(format(x, "00.10f"))
    print(format(-x, "00.10g"))
    print(format(123.456, ".4"))
    print(format(1234.56, ".4"))
    print(format(99.99, ".3"))
    print(format(999.99, ".4"))
    print(format(0.0000123456, ".3"))
    print(format(1.23456789, ""))
    print(format(99.99, "#.3"))
    print(format(side(2.5), "08.2f"))
    print(format(42, "05d"))
    print(format(255, "#x"))
    print(format("hi", ">6"))
    print(format(True, "d"))
    print(format(True, ""))
    print(format(b"x", ""))
    return 0


print(main())
