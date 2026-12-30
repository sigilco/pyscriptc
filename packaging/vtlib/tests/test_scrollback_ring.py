# SPDX-License-Identifier: Apache-2.0
"""Physical-row scrollback ring semantics. Run with any python."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vtlib import Parser, Terminal


def feed_rows(parser: Parser, prefix: str, count: int) -> None:
    for i in range(count):
        parser.feed(prefix + " " + str(i) + "\r\n")


def scrollback(term: Terminal) -> list[str]:
    return [term.scrollback_text(r) for r in range(term.scrollback_rows())]


def main() -> int:
    term = Terminal(12, 5, 4)
    parser = Parser(term)
    feed_rows(parser, "row", 12)
    if scrollback(term) != ["row 4", "row 5", "row 6", "row 7"]:
        print("ring rollover mismatch:", scrollback(term))
        return 1
    if term.screen_text() != "row 8\nrow 9\nrow 10\nrow 11\n":
        print("screen mismatch after rollover:", repr(term.screen_text()))
        return 1

    term.resize(12, 6)
    if scrollback(term) != ["row 4", "row 5", "row 6", "row 7"]:
        print("height resize dropped scrollback:", scrollback(term))
        return 1
    if term.screen_text() != "row 8\nrow 9\nrow 10\nrow 11\n\n":
        print("height resize screen mismatch:", repr(term.screen_text()))
        return 1

    term.resize(14, 6)
    if term.scrollback_rows() != 0:
        print("width resize kept scrollback")
        return 1

    term.reset()
    feed_rows(parser, "again", 9)
    if scrollback(term) != ["again 0", "again 1", "again 2", "again 3"]:
        print("reset/recycle mismatch:", scrollback(term))
        return 1
    print("scrollback physical-row ring: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
