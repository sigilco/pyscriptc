# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: UP031, UP032 - the percent and dot-format spellings are constructs under test
"""New-style integer precision is invalid; percent integer precision is not."""


def main() -> int:
    print("%05.3d" % 1)
    try:
        print(format(1, ".3"))
        print("builtin-miss")
    except ValueError as e:
        print(str(e))
    try:
        print(format(1, "5.3"))
        print("builtin-miss")
    except ValueError as e:
        print(str(e))
    try:
        print(format(1, ".3d"))
        print("builtin-miss")
    except ValueError as e:
        print(str(e))
    try:
        print(format(1, ".3x"))
        print("builtin-miss")
    except ValueError as e:
        print(str(e))
    try:
        print(format(True, ".3"))
        print("builtin-miss")
    except ValueError as e:
        print(str(e))
    try:
        print("{:.3}".format(1))
        print("dot-miss")
    except ValueError as e:
        print(str(e))
    try:
        print(f"{True:.3}")
        print("fstring-miss")
    except ValueError as e:
        print(str(e))
    return 0


print(main())
