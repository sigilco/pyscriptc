# SPDX-License-Identifier: Apache-2.0
"""Tuple affixes with bounds evaluate their inputs once in call order."""


def receiver() -> str:
    print("receiver")
    return "helloworld"


def byte_receiver() -> bytes:
    print("byte receiver")
    return b"helloworld"


def affix(value: str) -> str:
    print("affix", value)
    return value


def byte_affix(value: bytes) -> bytes:
    print("byte affix", value)
    return value


def bound(value: int) -> int:
    print("bound", value)
    return value


def probe_main() -> None:
    print(receiver().startswith((affix("zz"), affix("hellowo"), affix("lowo")), bound(3), bound(7)))
    print(receiver().endswith((affix("zz"), affix("rld")), bound(-3), bound(5)))
    print(receiver().startswith((), bound(1)))
    print(byte_receiver().startswith((byte_affix(b"zz"), byte_affix(b"lowo")), bound(3), bound(7)))
    print(byte_receiver().endswith((byte_affix(b"zz"), byte_affix(b"rld")), bound(-3), bound(5)))
    print(byte_receiver().endswith((), bound(1)))


probe_main()
