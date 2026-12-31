# SPDX-License-Identifier: Apache-2.0
"""str.replace accepts CPython 3.14's count= spelling."""


def count() -> int:
    print("count")
    return 1


def probe_main() -> None:
    print(repr("aa".replace("a", "b", count=0)))
    print(repr("aa".replace("a", "b", count=2)))
    print(repr("aaaa".replace("aa", "b", count=count())))
    text: str = "héllo héllo"
    print(repr(text.replace("héllo", "hi", count=1)))


probe_main()
