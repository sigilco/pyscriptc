# SPDX-License-Identifier: Apache-2.0
# `Path.open` is the builtin open over the path the object carries (#1863's
# census: the pathlib idiom cluster). The probe exercises the text and
# binary modes through the `with` shape, the encoding keyword, append, and
# the read-back, all byte-exact.
from pathlib import Path

data = Path("path_open_data.bin")
with data.open("wb") as f:
    f.write(b"\x00\x01\x02")
with data.open("rb") as f:
    print(list(f.read()))
text = Path("path_open_data.txt")
with text.open("w", encoding="utf-8") as f:
    f.write("héllo\n")
with text.open("r", encoding="utf-8") as f:
    print(f.readline().rstrip())
with text.open("a") as f:
    f.write("tail\n")
print(text.read_text().rstrip())
with text.open(mode="r") as f:
    print(len(f.read()))
data.unlink()
text.unlink()
