# SPDX-License-Identifier: Apache-2.0
# The re fill rows: optional count/maxsplit/flags tails keep CPython's
# caller-order keyword evaluation while the runtime call receives the full
# positional row.
import re


def text(name: str, value: str) -> str:
    print("eval " + name)
    return value


def number(name: str, value: int) -> int:
    print("eval " + name)
    return value


def run() -> int:
    print(re.split("a", "banana"))
    print(re.split("a", "banana", maxsplit=1))
    print(re.split(text("pattern", "a"), maxsplit=number("maxsplit", 1), string=text("string", "banana")))
    print(re.split("a", "banana", flags=re.I))
    print(re.sub("a", "x", "banana"))
    print(re.sub("a", "x", "banana", count=1))
    print(re.sub(text("sub-pattern", "a"), text("repl", "x"), count=number("count", 1), string=text("text", "banana")))
    print(re.sub("a", "x", "banana", flags=re.I))
    return 0


raise SystemExit(run())
