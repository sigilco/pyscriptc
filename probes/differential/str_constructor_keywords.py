# SPDX-License-Identifier: Apache-2.0
"""str constructor object, encoding and errors slots decode like CPython."""


def payload() -> bytes:
    print("payload")
    return b"h\xc3\xa9llo"


def text() -> str:
    print("text")
    return "plain"


def probe_main() -> None:
    print(repr(str(object=text())))
    print(repr(str(object=payload(), encoding="utf-8")))
    print(repr(str(b"foo", errors="strict")))
    print(repr(str(object=b"foo", errors="strict")))
    print(repr(str(bytearray(b"bar"), encoding="utf-8")))
    print(repr(str(b"positional", "utf-8", "strict")))
    print(repr(str(object=b"ascii", encoding="ascii", errors="strict")))


probe_main()
