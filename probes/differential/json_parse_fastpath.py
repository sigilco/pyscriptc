# SPDX-License-Identifier: Apache-2.0
"""The json parser's string scan fast path answers the same bytes as the
grow-byte walk: plain spans, escape-bearing spans, the empty string,
unicode escapes, surrogate pairs and float literals of every length all
parse identically. Both sides run this same program and the lane
byte-compares stdout, stderr and the exit code."""

import json


def main() -> None:
    plain: object = json.loads('"abcdefghijklmnopqrstuvwxyz"')
    print(plain)
    empty: object = json.loads('""')
    if isinstance(empty, str):
        print(len(empty))
    one: object = json.loads('"x"')
    print(one)
    esc: object = json.loads('"a\\nb\\t\\"q\\"\\\\z"')
    print(esc)
    uni: object = json.loads('"caf\\u00e9\\u4e2d"')
    print(uni)
    pair: object = json.loads('"\\ud83d\\ude00"')
    print(pair)
    mixed: object = json.loads('"plain-start\\nwith-escape"')
    print(mixed)
    longstr: object = json.loads('"' + "y" * 300 + '"')
    if isinstance(longstr, str):
        print(len(longstr))

    fs: object = json.loads("[0.5, -1.25, 1e10, 1.5e-7, 123456789.123456789, 3.141592653589793]")
    print(fs)
    big: object = json.loads("1.7976931348623157e308")
    print(big)
    ints: object = json.loads("[0, -1, 9223372036854775807, -9223372036854775808]")
    print(ints)

    obj: object = json.loads('{"a": 1, "bb": "two", "ccc": [true, null], "dddd": {"e": 2.5}}')
    print(obj)
    print(json.dumps(obj, sort_keys=True))

    arr: object = json.loads('["", "a", "ab\\ncd", "\\u0041", 0.25, -3, {}, []]')
    print(arr)


main()
