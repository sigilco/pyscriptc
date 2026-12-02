# SPDX-License-Identifier: Apache-2.0

from sqlite3 import Connection, connect


def open_store() -> Connection:
    db = connect("backend.db", isolation_level=None)
    db.execute("CREATE TABLE message (id INTEGER PRIMARY KEY, session TEXT, body TEXT, created_ts INTEGER)")
    db.execute("CREATE VIRTUAL TABLE message_fts USING fts5(body, content='message', content_rowid='id')")
    db.execute(
        "CREATE TRIGGER message_ai AFTER INSERT ON message BEGIN "
        "INSERT INTO message_fts(rowid, body) VALUES (new.id, new.body); END"
    )
    db.execute(
        "CREATE TRIGGER message_ad AFTER DELETE ON message BEGIN "
        "INSERT INTO message_fts(message_fts, rowid, body) VALUES ('delete', old.id, old.body); END"
    )
    return db


def add_message(db: Connection, session: str, body: str, created_ts: int) -> int:
    cur = db.execute("INSERT INTO message (session, body, created_ts) VALUES (?, ?, ?)", [session, body, created_ts])
    return cur.lastrowid


def sweep(db: Connection, cutoff: int) -> int:
    cur = db.execute("DELETE FROM message WHERE created_ts < ?", [cutoff])
    db.commit()
    return cur.rowcount
