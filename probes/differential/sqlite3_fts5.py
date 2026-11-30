# SPDX-License-Identifier: Apache-2.0
"""FTS5 through the sqlite3 subset (issue #1454).

The AGENTS.md differential-probe row for the adapter's FTS5 build option.
The same source runs on the pinned CPython 3.14 (where `import sqlite3` is
the stdlib module) and on the compiled binary (where `import sqlite3` is the
adapter manifest's surface), and the two byte-compare on stdout, stderr and
the exit code.

The surface under the probe is the closed CRUD/MATCH subset:

  - `CREATE VIRTUAL TABLE ... USING fts5`, with an UNINDEXED column and the
    porter tokenizer over unicode61;
  - INSERT through `execute` and `executemany`, UPDATE and DELETE, with
    `cur.rowcount` and `cur.lastrowid`;
  - MATCH with a `?` bound query: a term, a phrase, a prefix, a column
    filter, the boolean operators and NEAR, including a query with no hit;
  - ranking: `ORDER BY rank`, `bm25()` with column weights, and the
    `highlight()` and `snippet()` auxiliary functions;
  - an external-content index kept in step by triggers, the session search
    shape.

A score is printed rounded: bm25 is floating point over libm, so the last
digits are not a property of the surface under test.
"""

import sqlite3


def show(db: sqlite3.Connection, label: str, query: str) -> None:
    cur = db.execute("SELECT rowid, title FROM note WHERE note MATCH ? ORDER BY rank, rowid", [query])
    rows = cur.fetchall()
    print(label, len(rows))
    for row in rows:
        print(" ", row[0], row[1])


def scores(db: sqlite3.Connection, query: str) -> None:
    sql = "SELECT rowid, bm25(note), bm25(note, 10.0, 1.0), rank FROM note WHERE note MATCH ? ORDER BY rank, rowid"
    for row in db.execute(sql, [query]).fetchall():
        plain = row[1]
        weighted = row[2]
        ranked = row[3]
        if isinstance(plain, float):
            if isinstance(weighted, float):
                if isinstance(ranked, float):
                    print("score", row[0], round(plain, 6), round(weighted, 6), ranked == plain, plain < 0.0)


def session_search(db: sqlite3.Connection) -> None:
    db.execute("CREATE TABLE message (id INTEGER PRIMARY KEY, session TEXT, body TEXT)")
    db.execute("CREATE VIRTUAL TABLE message_fts USING fts5(body, content='message', content_rowid='id')")
    db.execute(
        "CREATE TRIGGER message_ai AFTER INSERT ON message BEGIN "
        "INSERT INTO message_fts (rowid, body) VALUES (new.id, new.body); END"
    )
    db.execute(
        "CREATE TRIGGER message_ad AFTER DELETE ON message BEGIN "
        "INSERT INTO message_fts (message_fts, rowid, body) VALUES ('delete', old.id, old.body); END"
    )
    db.executemany(
        "INSERT INTO message (session, body) VALUES (?, ?)",
        [["a", "deploy the gateway tonight"], ["a", "the gateway is healthy"], ["b", "lunch plans"]],
    )
    sql = (
        "SELECT message.session, message.body FROM message_fts "
        "JOIN message ON message.id = message_fts.rowid "
        "WHERE message_fts MATCH ? ORDER BY message_fts.rank, message.id"
    )
    for row in db.execute(sql, ["gateway"]).fetchall():
        print("session", row[0], row[1])
    cur = db.execute("DELETE FROM message WHERE id = ?", [1])
    print("trigger delete rowcount", cur.rowcount)
    for row in db.execute(sql, ["gateway"]).fetchall():
        print("after", row[0], row[1])
    db.execute("INSERT INTO message_fts (message_fts) VALUES ('rebuild')")
    print("rebuilt", len(db.execute(sql, ["gateway OR lunch"]).fetchall()))


def main() -> None:
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("CREATE VIRTUAL TABLE note USING fts5(title, body, tag UNINDEXED, tokenize = 'porter unicode61')")

    cur = db.execute(
        "INSERT INTO note (title, body, tag) VALUES (?, ?, ?)",
        ["Running notes", "the runner runs every morning along the river", "sport"],
    )
    print("insert", cur.rowcount, cur.lastrowid)
    cur = db.executemany(
        "INSERT INTO note (title, body, tag) VALUES (?, ?, ?)",
        [
            ["River report", "the river rose after the rain, the river fell by noon", "weather"],
            ["Café menu", "crème brûlée and a quiet table near the window", "food"],
            ["Compiler diary", "a native compiler compiles the program before it runs", "code"],
            ["Garden list", "seeds, soil and a new watering can", "home"],
            ["Reading log", "two chapters about maps and old roads", "books"],
            ["Train times", "the early train leaves from platform four", "travel"],
            ["Budget", "rent, power and the phone bill", "money"],
        ],
    )
    print("executemany", cur.rowcount)

    show(db, "term", "river")
    show(db, "stemmed", "run")
    show(db, "phrase", '"the river"')
    show(db, "prefix", "compil*")
    show(db, "column", "title : river")
    show(db, "and", "river AND rain")
    show(db, "or", "rain OR window")
    show(db, "not", "river NOT rain")
    show(db, "near", "NEAR(runner river, 5)")
    show(db, "diacritics", "creme brulee")
    show(db, "unindexed", "sport")
    show(db, "miss", "volcano")

    scores(db, "river")
    scores(db, "run OR river")

    sql = (
        "SELECT highlight(note, 1, '[', ']'), snippet(note, 1, '<', '>', '...', 6) "
        "FROM note WHERE note MATCH ? ORDER BY rank, rowid"
    )
    for row in db.execute(sql, ["river"]).fetchall():
        print("highlight", row[0])
        print("snippet", row[1])

    cur = db.execute("SELECT rowid, title, tag FROM note WHERE note MATCH ? LIMIT 1", ["window"])
    print("select rowcount", cur.rowcount)
    first = cur.fetchone()
    if first is not None:
        print("one", first[0], first[1], first[2])
    print("spent", cur.fetchone() is None)

    cur = db.execute("UPDATE note SET body = ? WHERE rowid = ?", ["a dry week with no rain at all", 2])
    print("update", cur.rowcount)
    show(db, "after update", "river")
    show(db, "after update rain", "rain")

    cur = db.execute("DELETE FROM note WHERE rowid = ?", [1])
    print("delete", cur.rowcount)
    show(db, "after delete", "run")
    cur = db.execute("DELETE FROM note WHERE note MATCH ?", ["rain"])
    print("delete match", cur.rowcount)
    for row in db.execute("SELECT count(*) FROM note").fetchall():
        print("left", row[0])

    session_search(db)
    db.close()


main()
