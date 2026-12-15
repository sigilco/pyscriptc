# SPDX-License-Identifier: Apache-2.0
"""Parameter names colliding with LLVM block labels (#1901): `entry` is the
canonical case (pre-commit's hook vocabulary surfaced it), plus the other
control-flow label shapes the emitter generates. Values and labels share the
per-function namespace in LLVM, so the registers carry a prefix.
"""


def split_me(entry: str) -> int:
    return len(entry)


def forward(if_2: int, then: int) -> int:
    return if_2 + then


def nested(entry: str, depth: int) -> str:
    def inner(entry: str) -> str:
        return entry * depth

    return inner(entry)


def main() -> None:
    print(str(split_me("hello")))
    print(str(forward(2, 3)))
    print(nested("ab", 2))


main()
