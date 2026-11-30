# SPDX-License-Identifier: Apache-2.0
"""The sibling that opens the database and writes to it.

The handle is returned to the caller and borrowed back by `make_row`, so
both directions of the module boundary run.
"""

from sqlite3 import Connection, connect


def open_store() -> Connection:
    db = connect(":memory:")
    db.execute("CREATE TABLE t (k TEXT PRIMARY KEY, v INTEGER)")
    return db


def make_row(db: Connection, k: str, v: int) -> int:
    cur = db.execute("INSERT OR REPLACE INTO t VALUES (?, ?)", [k, v])
    return cur.lastrowid
