# SPDX-License-Identifier: Apache-2.0
"""`open(errors=...)` replaces or ignores malformed bytes like CPython."""

import os

with open("open_errors_probe.txt", "wb") as raw:
    raw.write(b"a\xff\xe2\x82A\xf0\x9f\x92b\xed\xa0\x80")

with open("open_errors_probe.txt", encoding="utf-8", errors="replace") as handle:
    print(handle.read())

with open("open_errors_probe.txt", encoding="utf-8", errors="ignore") as handle:
    print(handle.read())

with open("open_errors_probe.txt", "w", encoding="ascii", errors="replace") as out:
    out.write("aéb")

with open("open_errors_probe.txt", "rb") as raw:
    print(raw.read())

with open("open_errors_probe.txt", "w", encoding="ascii", errors="ignore") as out:
    out.write("aéb")

with open("open_errors_probe.txt", "rb") as raw:
    print(raw.read())

os.remove("open_errors_probe.txt")
