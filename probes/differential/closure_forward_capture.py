# SPDX-License-Identifier: Apache-2.0
"""A closure captures an enclosing local bound after the nested def (#1339)."""


def forward() -> int:
    def inner() -> int:
        return x + 1

    x = 4
    return inner()


def writeback() -> int:
    def bump() -> None:
        nonlocal x

        x = x + 2

    x: int = 4
    bump()
    return x


def transitive() -> int:
    def inner() -> int:
        def deep() -> int:
            return x + 1

        return deep()

    x = 4
    return inner()


def conditional(flag: bool) -> int:
    def inner() -> int:
        return x

    if flag:
        x = 3
    else:
        x = 4
    return inner()


def loop_target() -> int:
    def inner() -> int:
        return x

    for x in [3]:  # noqa: B007 - the closure captures the loop target
        return inner()
    return 0


print(forward())
print(writeback())
print(transitive())
print(conditional(True) * 10 + conditional(False))
print(loop_target())
