# SPDX-License-Identifier: Apache-2.0

import sqlite3

from search import count, hits
from store import add_message, open_store, sweep


def run(now_ts: int, retention: int) -> None:
    db: sqlite3.Connection = open_store()
    add_message(db, "alpha", "backend search index", now_ts - 100)
    add_message(db, "beta", "backend retention sweep", now_ts - 200)
    add_message(db, "gamma", "backend backend backend old search", now_ts - (40 * 86400))

    print("fts-before", count(db, "backend"))
    rows: list[list[object]] = hits(db, "backend")
    for row in rows:
        print("hit", row[0], row[1])
    cutoff: int = now_ts - (retention * 86400)
    print("swept", sweep(db, cutoff))
    print("fts-after", count(db, "backend"))
    db.close()
