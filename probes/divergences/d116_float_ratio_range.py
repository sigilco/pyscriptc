# SPDX-License-Identifier: Apache-2.0
"""float.as_integer_ratio is exact inside the int64 range and raises
OverflowError outside it, where CPython's bignums always answer: 1e-10's
denominator is 2^76, beyond the int64 numerator and denominator."""


def run() -> None:
    print((0.1).as_integer_ratio())
    print((1e-10).as_integer_ratio())


run()
