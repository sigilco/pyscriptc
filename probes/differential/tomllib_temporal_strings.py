# SPDX-License-Identifier: Apache-2.0
"""TOML date/time scalars use their CPython string shape (issue #255).

The compile-native `tomllib` representation carries date, time and
datetime scalars as `str`. The values use the same text CPython's
`str()` produces for the corresponding `datetime` objects, including
microsecond truncation, the space separator and the `+00:00` UTC
offset. Both sides run this same program and the lane byte-compares
stdout, stderr and the exit code.
"""

import tomllib


def main() -> None:
    d: dict[str, str] = tomllib.loads(
        "date = 1979-05-27\n"
        "time = 07:32:00.123456789\n"
        "zero = 07:32:00.000\n"
        "dt = 1979-05-27T07:32:00Z\n"
        "lower = 1979-05-27t07:32:00z\n"
        "offset = 1979-05-27 07:32:00+01:30\n"
    )
    print(d["date"])
    print(d["time"])
    print(d["zero"])
    print(d["dt"])
    print(d["lower"])
    print(d["offset"])


main()
