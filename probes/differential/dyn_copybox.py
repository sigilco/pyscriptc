# SPDX-License-Identifier: Apache-2.0
"""Concrete scalar containers copy-box into the dynamic sum (issue #1611):
the json writer and narrowed element access both read the copied cells."""

import json


def run() -> None:
    ys: list[int] = [1, 2]
    obj: object = ys
    print(json.dumps(obj))
    xs: list[str] = ["a", "b"]
    obj2: object = xs
    print(json.dumps(obj2))
    d: dict[str, int] = {"k": 5}
    obj3: object = d
    print(json.dumps(obj3))
    fs: list[float] = [1.5]
    obj4: object = fs
    print(json.dumps(obj4))
    if isinstance(obj, list):
        print(len(obj))
        print(obj[0])
