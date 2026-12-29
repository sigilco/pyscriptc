# SPDX-License-Identifier: Apache-2.0
# The urllib.parse container rows: urlencode reads dict[str, str] and
# parse_qs returns dict[str, list[str]]; both the module and from-import
# spellings keep the fixed lane's exact behavior.
import urllib.parse
from urllib.parse import parse_qs, urlencode


def run() -> int:
    print(urllib.parse.urlencode({"a": "b c", "d": "e&f"}))
    print(urlencode({"space": "a b", "plus": "a+b", "empty": ""}))
    print(urllib.parse.parse_qs("a=1&a=2&b")["a"])
    print(len(parse_qs("a=1&b=2")))
    return 0


raise SystemExit(run())
