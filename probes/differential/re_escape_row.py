# SPDX-License-Identifier: Apache-2.0
"""The fixed re.escape lowering row (issue #2232).

Printing escape and one row from each handwritten re family byte-compares
the generated lowering and the legacy dispatch it now coexists with against
the pinned CPython oracle.
"""

import re

print(re.escape("a+b.c"))
print(len(re.findall("[0-9]+", "a1b22")))
print(re.sub("[0-9]+", "#", "a1b22"))
print(len(re.split("[,;]", "a,b;c")))
print(re.compile("[a-z]+").pattern)
m_search: re.Match | None = re.search("[0-9]+", "a1b22")
if m_search is not None:
    print(m_search.group(0))
print(re.subn("[0-9]+", "#", "a1b22"))
