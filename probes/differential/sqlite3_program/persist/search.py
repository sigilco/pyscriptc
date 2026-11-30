# SPDX-License-Identifier: Apache-2.0
"""The nested sibling that reads, under an import alias.

`Search` keeps the borrowed handle in a field, and `select` hands a
cursor back across the boundary.
"""

import sqlite3 as sql


def select(db: sql.Connection, low: int) -> sql.Cursor:
    return db.execute("SELECT k, v FROM t WHERE v >= ? ORDER BY k", [low])


class Search:
    def __init__(self, db: sql.Connection) -> None:
        self.db: sql.Connection = db

    def count(self) -> int:
        cur = self.db.execute("SELECT k FROM t")
        return len(cur.fetchall())
