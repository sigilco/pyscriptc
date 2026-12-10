# SPDX-License-Identifier: Apache-2.0
"""`dict` subscript reads compare against `None` as dynamic values.

A bare `dict` value type is unresolved at the read site. An `is None` or
`is not None` test does not prove that element type, least of all `bool`
from the surrounding branch context: every Python object can be compared
with the None singleton. The read therefore lowers as the tagged dynamic
value and the tag test decides the branch at runtime, byte-identically to
CPython for direct, reversed, and negated comparisons inside a method.
"""

import json


class Probe:
    x: object

    def __init__(self, data: dict) -> None:
        self.x = None
        if data["x"] is None:
            print("direct true")
        else:
            print("direct false")
        if None is data["x"]:
            print("reverse true")
        else:
            print("reverse false")
        if data["x"] is not None:
            print("not true")
        else:
            print("not false")


def show(text: str) -> None:
    value: object = json.loads(text)
    if isinstance(value, dict):
        Probe(value)


def main() -> None:
    print("null")
    show('{"x": null}')
    print("int")
    show('{"x": 1}')


if __name__ == "__main__":
    main()
