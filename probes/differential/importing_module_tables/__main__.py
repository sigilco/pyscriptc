# SPDX-License-Identifier: Apache-2.0
"""Closed container tables in an importing module stay module constants (#1939).

A module that imports a sibling binds its own closed dict, list and tuple
literals exactly the way the same module without the import does: the
first binding of an effect-free literal is not an entry store, so the
constant binding survives the scriptishness the merged-units pass injects
with its init calls. Before the fix the diversion scan counted the first
binding itself (only `ast.Constant` scalar initializers were exempt), the
assignment exiled into the entry, and every function read fenced PS2002
`binds inside the script body` — the vtlib parser tables hit this on the
leaf-module shape.

The probe is a program directory: `leaf.py` is the imported sibling,
`mod.py` carries the import and the tables, and the entry reads them
through function bodies. The compiled binary prints what CPython prints.
"""

from mod import digit_width, first_two, lookup

print(lookup("a"), lookup("zz"), digit_width(7), first_two())
