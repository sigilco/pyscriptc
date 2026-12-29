# SPDX-License-Identifier: Apache-2.0
# The urllib.parse fill rows: the optional safe tail keeps CPython's
# caller-order keyword evaluation while the runtime call receives the full
# positional row.
import urllib.parse


def text(name: str, value: str) -> str:
    print("eval " + name)
    return value


def run() -> int:
    print(urllib.parse.quote("a b"))
    print(urllib.parse.quote("a/b"))
    print(urllib.parse.quote("a/b", safe=""))
    print(urllib.parse.quote(safe=text("quote-safe", ""), string=text("quote-string", "a/b")))
    print(urllib.parse.quote_plus("a b"))
    print(urllib.parse.quote_plus("a+b"))
    print(urllib.parse.quote_plus("a+b", safe=""))
    print(urllib.parse.quote_plus(safe=text("plus-safe", ""), string=text("plus-string", "a+b")))
    return 0


raise SystemExit(run())
