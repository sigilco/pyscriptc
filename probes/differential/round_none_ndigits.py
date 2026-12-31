# SPDX-License-Identifier: Apache-2.0
"""A None ndigits argument is the omitted round form, after evaluation."""


def number() -> float:
    print("number")
    return 1.78


def none_ndigits() -> None:
    print("none")
    return None


def probe_main() -> None:
    print(repr(round(number(), none_ndigits())))
    print(repr(round(number(), ndigits=none_ndigits())))
    print(repr(round(ndigits=none_ndigits(), number=number())))
    print(repr(round(number(), ndigits=1)))
    print(repr(round(3, None)))


probe_main()
