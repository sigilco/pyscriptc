# SPDX-License-Identifier: Apache-2.0
"""Annotated metadata on dataclass fields: the type system erases it exactly
like CPython, so the runtime behavior is byte-identical (epic #1659 slice 1).
The metadata's survival on the IR field entries is covered by
tests/test_annotated_metadata.py; this probe pins the behavioral parity.
"""

from dataclasses import dataclass
from typing import Annotated


@dataclass
class User:
    name: str
    age: Annotated[int, "ge=0"]
    email: Annotated[str, "nonempty"] = "unset"


u = User(name="quim", age=37, email="q@x.dev")
print("user", u.name, u.age, u.email)
print("repr", repr(u))
