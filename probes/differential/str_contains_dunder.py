# SPDX-License-Identifier: Apache-2.0
"""Direct str.__contains__ calls keep method-call evaluation order."""


def receiver() -> str:
    print("receiver")
    return "abc\x00def"


def needle() -> str:
    print("needle")
    return "\x00"


def probe_main() -> None:
    print(repr("".__contains__("")))
    print(repr("abc".__contains__("\x00")))
    print(repr("\x00abc".__contains__("a")))
    print(repr("asd".__contains__("asdf")))
    print(repr(receiver().__contains__(needle())))


probe_main()
