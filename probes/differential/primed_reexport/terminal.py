# SPDX-License-Identifier: Apache-2.0
"""The nested class carrier of the #1942 probe. See __main__.py."""


class Cursor:
    x: int

    def __init__(self, x: int) -> None:
        self.x = x


class Terminal:
    cursor: Cursor

    def __init__(self) -> None:
        self.cursor = Cursor(3)
