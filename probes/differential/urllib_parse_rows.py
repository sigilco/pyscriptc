# SPDX-License-Identifier: Apache-2.0
"""The fixed urllib.parse lowering rows (issue #2232).

The unquote rows return plain strings; the split rows return their result
records. Printing fields byte-compares the generated lowering and the legacy
wave rows it now coexists with against the pinned CPython oracle.
"""

import urllib.parse

print(urllib.parse.unquote("a%20b"))
print(urllib.parse.unquote_plus("a+b"))
print(urllib.parse.urlsplit("http://h/a?q=1").scheme)
print(urllib.parse.urlsplit("http://h/a?q=1").path)
print(urllib.parse.urlparse("https://h/p;a=1?q=2#f").params)
print(urllib.parse.quote("a b/c"))
print(urllib.parse.quote_plus("a b/c"))
