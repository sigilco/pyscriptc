# SPDX-License-Identifier: Apache-2.0
"""sqlite writes and reads through sibling modules (issue #1453).

The AGENTS.md differential-probe row. The tree runs on the pinned CPython
3.14 (where `import sqlite3` is the stdlib module) and as a `--program`
binary under the pyscriptc-sqlite manifest, and the two byte-compare on
stdout, stderr and the exit code. No sqlite statement that touches the
table runs in this module except the final read.
"""

import sqlite3

from persist.search import Search, select
from store import make_row, open_store


def main() -> None:
    db: sqlite3.Connection = open_store()
    print("rowid", make_row(db, "alpha", 1))
    print("rowid", make_row(db, "beta", 20))
    print("rowid", make_row(db, "gamma", 300))
    print("replaced", make_row(db, "alpha", 5))

    cur = select(db, 5)
    first = cur.fetchone()
    if first is not None:
        print("first", first[0], first[1])
    for row in cur.fetchall():
        print("rest", row[0], row[1])

    print("count", Search(db).count())

    total = db.execute("SELECT sum(v) FROM t").fetchone()
    if total is not None:
        print("total", total[0])
    db.close()


main()
