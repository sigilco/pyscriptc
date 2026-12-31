# SPDX-License-Identifier: Apache-2.0
"""bytes(value) of an exact bytes value preserves identity and content."""


def same(payload: bytes) -> bool:
    return bytes(payload) is payload


def probe_main() -> None:
    payload: bytes = b"abc\x00\xff"
    copied: bytes = bytes(payload)
    print(same(payload), copied is payload, copied == payload, repr(copied))
    empty: bytes = b""
    print(bytes(empty) is empty, repr(bytes(empty)))
    left: bytes = b"abc"
    right: bytes = b"ab"
    print(bytes(left) == left, bytes(right) < bytes(left))


probe_main()
