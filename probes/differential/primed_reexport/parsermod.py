# SPDX-License-Identifier: Apache-2.0
"""The sibling module of the #1942 probe: names Terminal in a signature."""

from terminal import Terminal


class Parser:
    def __init__(self, t: Terminal) -> None:
        self.t = t
