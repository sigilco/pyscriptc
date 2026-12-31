# SPDX-License-Identifier: Apache-2.0
"""An exact None strip chars argument is the whitespace form."""


def receiver() -> str:
    print("receiver")
    return " abc "


def none_chars() -> None:
    print("none")
    return None


def probe_main() -> None:
    print(repr(receiver().strip(None)))
    print(repr(receiver().strip(none_chars())))
    print(repr(" \t\nabc \t\n".strip(None)))
    print(repr(" \t\nabc \t\n".lstrip(None)))
    print(repr(" \t\nabc \t\n".rstrip(None)))
    print(repr(b" \t\nabc \t\n".strip(None)))
    print(repr(b" \t\nabc \t\n".lstrip(None)))
    print(repr(b" \t\nabc \t\n".rstrip(None)))
    print(bytearray(b" \t\nabc \t\n").strip(None).hex())
    print(bytearray(b" \t\nabc \t\n").lstrip(None).hex())
    print(bytearray(b" \t\nabc \t\n").rstrip(None).hex())
    print(repr("xyabcxy".strip("xy")))


probe_main()
