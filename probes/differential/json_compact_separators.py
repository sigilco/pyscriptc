# SPDX-License-Identifier: Apache-2.0
"""`json.dumps(..., separators=(\",\", \":\"))` writes CPython's compact spelling.

The compact form drops only the separator whitespace: spaces inside string
values stay intact, sorted keys keep their order, nested containers use the
same compact spelling recursively, and dynamic values produced by
`json.loads` use it too. Both sides run this same program and the lane
byte-compares stdout.
"""

import json

data: dict[str, object] = {"b": 1, "a": [1, 2], "s": "x: y, z", "n": None}
print(json.dumps(data, separators=(",", ":")))
print(json.dumps(data, separators=(",", ":"), sort_keys=True))
print(json.dumps(data, separators=(",", ":"), sort_keys=True, indent=2))

texts: dict[str, str] = {"plain": "a b", "punctuation": "x: y, z", "quote": 'a " b'}
print(json.dumps(texts, separators=(",", ":"), sort_keys=True))

xs: list[int] = [1, 2, 3]
print(json.dumps(xs, separators=(",", ":")))

loaded = json.loads('{"outer": [{"x": true}, null], "n": 2.5}')
print(json.dumps(loaded, separators=(",", ":"), sort_keys=True))
print(json.dumps(loaded, separators=(",", ":"), sort_keys=True, indent=2))

print(json.dumps({"é": "café"}, separators=(",", ":"), ensure_ascii=False))
print(json.dumps({"é": "café"}, separators=(",", ":"), ensure_ascii=True))
