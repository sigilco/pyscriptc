# SPDX-License-Identifier: Apache-2.0
"""CPython 3.14 json error wording and positions (issue #1620).

The decoder's syntax failures carry CPython's message vocabulary with
the line, column and absolute position counted in code points: the
trailing-comma rows recent CPython added, the escape positions, the
lenient number scan (`[01]` fails as a missing comma, not a number
error) and the NaN/Infinity acceptance. The type-mismatch rows of a
typed annotation stay the compiler's own strict-typing refusal.
"""

import json

cases: list[str] = [
    "{x}",
    "{",
    "",
    "{]",
    '{"a"}',
    '{"a":}',
    '{"a":1,}',
    "[1,]",
    "[1",
    '{"a":1',
    '{"a":1}x',
    '"abc',
    '"a\\qb"',
    "[1e]",
    "[+1]",
    "[01]",
    "tru",
    "[truex]",
    '{"a" 1}',
    "na",
    "[1 2]",
    '"\\u12"',
    "[.5]",
    "[-]",
    '{"a":1,  }',
    "{,}",
    "[,]",
    "  ",
    '{"a":1 ,}',
    "[1 ,]",
    "[1,2,]",
    '"ab\x01c"',
    "NaN",
    "Infinity",
    "-Infinity",
    "[NaN]",
    "[1e+]",
    '{"a":1,,}',
    '"é\\q"',
    "é{",
    "[é]",
    '{"é" 1}',
    " \n\n x",
    "\t{]",
    '{"a":1}é',
    '{"a":1,',
    '{"a"',
    '{"a":',
    "[1.",
    '"ab\\',
    '"a\\u12',
    '{"a":1 ',
    "[1 ",
    "-",
    '{"a',
    "[",
    "x",
    '{"a": tru}',
    "[tru]",
    "[1.5e3]",
    '{"b": [1, {"c": null}], "d": 2.5}',
    "0",
    "-12",
    "1e10",
    "0.5",
    '"\\ud800\\udc00"',
]
for text in cases:
    try:
        result: object = json.loads(text)
        print(json.dumps(result))
    except json.JSONDecodeError as e:
        print("err", e)
    except ValueError as e:
        print("value-err", e)
