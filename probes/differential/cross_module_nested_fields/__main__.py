# SPDX-License-Identifier: Apache-2.0
"""Cross-module nested instance-field reads prime the nested class (#1926).

A consumer importing `Screen` reads `screen.cursor.x` without ever naming
`Cursor`: the field rows of an installed class export now prime their
class shapes exactly the way the method signatures already did (the #415
machinery), so the entry module's read resolves the nested class. Before
the fix the read fenced with PS2001 `Cursor has no fields`; the ptylib
receipt hit this on a terminal screen's whole consumer contract.

The probe is a program directory with two modules: `lib.py` defines the
nested shape, `__main__.py` reads the nested fields. The compiled binary
prints what CPython prints.
"""

from lib import Screen

s = Screen()
print("x:", s.cursor.x, s.cursor.y)
