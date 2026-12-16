# SPDX-License-Identifier: Apache-2.0
"""Container-nested class fields prime cross-module too (issue #1897).

The #1926 priming walks the field rows of an installed class export, but
two gaps left the container spellings out: the walk skipped any type
whose kind was not exactly `class` (so `rows: list[Row]` never reached
Row), and `_install_return_class` dropped the module when delegating to
`_install_class_export`, so even a direct field class could not resolve
its own nested field classes. A consumer reading `cat.rows[0].name`
fenced PS2001 `Row has no fields`.

The probe mirrors the issue repro without the typed_loads surface: a
function returning a class whose only mention of the nested class is
inside a list-typed field. The compiled binary prints what CPython
prints.
"""

from lib import load_catalog

cat = load_catalog()
row = cat.rows[0]
print("catalog row:", row.name, row.url)
