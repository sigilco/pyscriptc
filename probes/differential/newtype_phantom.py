# SPDX-License-Identifier: Apache-2.0
"""Byte-exact surface of zero-cost NewType phantom types."""

from __future__ import annotations

from typing import NewType

UserId = NewType("UserId", int)
AdminId = NewType("AdminId", UserId)
Tag = NewType("Tag", str)
Score = NewType("Score", float)
Flag = NewType("Flag", bool)
Blob = NewType("Blob", bytes)


def takes_int(x: int) -> int:
    return x + 1


def takes_uid(x: UserId) -> UserId:
    return x


def render(tag: Tag, uid: UserId) -> str:
    return tag + ":" + str(uid)


def run() -> int:
    uid = UserId(41)
    admin = AdminId(UserId(7))
    plain: int = takes_int(uid)
    back: UserId = takes_uid(uid)
    through_chain: UserId = takes_uid(admin)
    chain_as_int: int = takes_int(admin)
    tag = Tag("hi")
    score = Score(1.5)
    flag = Flag(True)
    blob = Blob(b"xy")
    print(plain, back, through_chain, chain_as_int, tag, score, flag, blob, uid + 1)
    print(render(Tag("id"), UserId(9)))
    xs: list[UserId] = [UserId(1), UserId(2)]
    xs.append(UserId(3))
    ys: list[int] = [0]
    ys.append(UserId(4))
    opt: UserId | None = None
    opt = UserId(5)
    total = 0
    for x in xs:
        total += x
    if opt is not None:
        total += opt
    print(total, ys)
    print(tag.upper(), len(blob), score * 2, flag)
    mix: UserId | str = UserId(3)
    if isinstance(mix, int):
        print("int-arm", mix + 1)
    mix = "hello"
    if not isinstance(mix, int):
        print("str-arm", len(mix))
    return 0


run()
