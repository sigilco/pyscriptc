# SPDX-License-Identifier: Apache-2.0
"""html.unescape: named, numeric and malformed character references (#1601)."""

import html
import sys


def run() -> int:
    print(html.unescape("&amp;"))
    print(html.unescape("&lt;tag&gt;&quot;x&quot;"))
    print(html.unescape("plain"))
    print(html.unescape("&nbsp;&copy;&frac34;&it;end"))
    print(html.unescape("&unknownref;"))
    print(html.unescape("&ampx"))
    print(html.unescape("&amp"))
    print(html.unescape("&CounterClockwiseContourIntegral;"))
    print(html.unescape("&#65;&#x42;&#X63;&#00065;"))
    print(html.unescape("&#65"))
    print(html.unescape("&#0;"))
    print(html.unescape("&#1;"))
    print(html.unescape("&#13;"))
    print(html.unescape("&#128;"))
    print(html.unescape("&#x80;"))
    print(html.unescape("&#xD800;"))
    print(html.unescape("&#x110000;"))
    print(html.unescape("&#1114111;"))
    print(html.unescape("&#xfffe;"))
    print(html.unescape("&#x1F600;"))
    print(html.unescape("&#;"))
    print(html.unescape("&#x;"))
    print(html.unescape("&;"))
    print(html.unescape("a&b"))
    print(html.unescape("&&amp;"))
    print(html.unescape("&notin;&notin"))
    print(html.unescape("&lt&lt"))
    return 0


sys.exit(run())
