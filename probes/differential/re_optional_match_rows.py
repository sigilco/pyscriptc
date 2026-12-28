# SPDX-License-Identifier: Apache-2.0
# The optional-match rows: hit and miss keep the tagged Match | None shape,
# and the keyword spelling fills the same positional runtime row.
import re


def show(value: re.Match | None, missing: str) -> None:
    if value is None:
        print(missing)
    else:
        print(value.group(0))


def run() -> int:
    show(re.search("[0-9]+", "a1b22"), "search-miss")
    show(re.search("z", "abc"), "search-miss")
    show(re.match("[a-z]+", "abc"), "match-miss")
    show(re.match("[0-9]+", "abc"), "match-miss")
    show(re.fullmatch("[a-z]+", "abc"), "fullmatch-miss")
    show(re.fullmatch("[a-z]+", "abc1"), "fullmatch-miss")
    show(re.search("[0-9]+", string="a1b22", flags=0), "keyword-miss")
    show(re.match("abc", "ABC", flags=re.I), "flag-miss")
    show(re.fullmatch(pattern="[a-z]+", string="abc", flags=0), "keyword-miss")
    return 0


raise SystemExit(run())
