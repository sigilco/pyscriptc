# SPDX-License-Identifier: Apache-2.0
"""The nested class of the cross-module-field probe: a Cursor the Screen
carries. See __main__.py for the probe contract.
"""


class Cursor:
    x: int
    y: int

    def __init__(self, x: int, y: int) -> None:
        self.x = x
        self.y = y


class Screen:
    cursor: Cursor

    def __init__(self) -> None:
        self.cursor = Cursor(1, 2)
