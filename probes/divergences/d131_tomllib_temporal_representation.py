# SPDX-License-Identifier: Apache-2.0
"""tomllib date/time scalars are str values in the compile-native representation."""

import tomllib

d: dict[str, str] = tomllib.loads("date = 1979-05-27\n")
print(d["date"] == "1979-05-27")
