# SPDX-License-Identifier: Apache-2.0
"""re.finditer and Pattern.finditer materialized as the match list.

The scan shares one engine and its fuel budget the way findall does;
zero-width matches advance one position, the spans ride the same
PsMatch layout re.search fills, and group positions read back through
the Match methods. SlopMonster's deslop.py is the motivating probe
(issue #1591): its audit walk is a finditer loop over match positions.
"""

import re


def main() -> None:
    for m in re.finditer(r"\d+", "a1b22c333"):
        print(m.start(), m.end(), m.group())
    pat = re.compile(r"(\w)(\d)")
    for hit in pat.finditer("x1y22z333"):
        print(hit.group(1), hit.group(2), hit.span())
    count: int = 0
    for zero in re.finditer(r"x*", "ab"):
        count = count + 1
    print(count)
    for m in re.finditer(r"(\d+)?x", "1x x 2x"):
        print(m.group(), m.start(), m.group(1))


main()
