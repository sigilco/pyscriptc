# SPDX-License-Identifier: Apache-2.0
"""Repeated reads of a narrowed JSON string member own their backing reference.

The tagged cell owns one reference to the string backing. Every narrowed
projection is a read boundary, so two consuming `len` calls must each release
their own evaluation reference rather than the cell's reference (issue #2402).
Both sides run this same program and byte-compare stdout, stderr and exit.
"""

import json


def validate(value: object) -> int:
    if not isinstance(value, dict):
        return 0
    country = value.get("country")
    if not isinstance(country, str):
        return 0
    first = len(country)
    second = len(country)
    if first != second:
        return 0
    return 1


def main() -> None:
    print(validate(json.loads('{"country":"es"}')))


main()
