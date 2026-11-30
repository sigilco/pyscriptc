# SPDX-License-Identifier: Apache-2.0

import sqlite3 as sql


def hits(db: sql.Connection, query: str) -> list[list[object]]:
    cur = db.execute(
        "SELECT message.session, message.body FROM message_fts "
        "JOIN message ON message.id = message_fts.rowid "
        "WHERE message_fts MATCH ? ORDER BY bm25(message_fts), message.session",
        [query],
    )
    return cur.fetchall()


def count(db: sql.Connection, query: str) -> int:
    cur = db.execute("SELECT message_fts.body FROM message_fts WHERE message_fts MATCH ?", [query])
    return len(cur.fetchall())
