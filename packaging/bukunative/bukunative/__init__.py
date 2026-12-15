"""bukunative: buku's bookmark store core, compile-native in both worlds.

The db-lane receipt: buku's persistence is exactly the sqlite3 shape the
pyscriptc-sqlite adapter lowers - parameter-bound statements, typed rows,
no orm, no dynamic schema. The store core (add/query/update/delete, the
comma-delimited tag algebra) compiles unmodified and answers byte-identical
in both worlds.

buku's schema, read off buku 5.1: bookmarks(id integer primary key,
URL text unique, metadata text default '', tags text default ',',
desc text default '', flags integer default 0). Tags ride buku's own
delimiter convention: comma-wrapped, ',tag1,tag2,' - the parse/serialize
pair here matches buku's exact normalization so a compiled binary and the
real buku can share one database file.
"""

import sqlite3
from dataclasses import dataclass

SCHEMA = (
    "CREATE TABLE if not exists bookmarks ("
    "id integer primary key, "
    "URL text unique, "
    "metadata text default '', "
    "tags text default ',', "
    "`desc` text default '', "
    "flags integer default 0)"
)


@dataclass
class Bookmark:
    id: int
    url: str
    metadata: str
    tags: str
    desc: str
    flags: int


def initdb(path: str) -> sqlite3.Connection:
    """The database, schema ensured - buku's own initdb shape."""
    conn = sqlite3.connect(path)
    conn.execute(SCHEMA)
    conn.commit()
    return conn


def tags_of(text: str) -> list[str]:
    """buku's tag parse: strip the wrapping commas, split, drop empties."""
    inner = text.strip(",")
    if inner == "":
        return []
    return inner.split(",")


def tag_string(tags: list[str]) -> str:
    """buku's tag serialize: comma-wrapped, the exact stored shape.
    Accumulated rather than joined - str.join is not in the lowered
    subset, and the tags list is never long enough for it to matter."""
    if len(tags) == 0:
        return ","
    out = ""
    for tag in tags:
        out += "," + tag
    return out + ","


def add_bookmark(conn: sqlite3.Connection, url: str, title: str, tags: list[str], desc: str) -> int:
    """Insert, answering the rowid - buku's add_rec core without the
    network fetch (title-fetching is the consumer's lane, not the store's)."""
    cur = conn.execute(
        "INSERT INTO bookmarks(URL, metadata, tags, `desc`, flags) VALUES (?, ?, ?, ?, ?)",
        [url, title, tag_string(tags), desc, 0],
    )
    conn.commit()
    return cur.lastrowid


def collect_bookmarks(cur: sqlite3.Cursor) -> list[Bookmark]:
    """The fetch loop with the positional row decode inline: the sqlite
    surface answers rows as positional lists of tagged dynamic cells, and
    the dynamic value cannot cross a typed function boundary (there is no
    annotation for it), so the narrowing lives where the fetch happens.
    buku's column order is fixed by its own schema."""
    rows: list[Bookmark] = []
    while True:
        row = cur.fetchone()
        if row is None:
            break
        bid = row[0]
        url = row[1]
        metadata = row[2]
        tags = row[3]
        desc = row[4]
        flags = row[5]
        if isinstance(bid, int) and isinstance(url, str) and isinstance(metadata, str):
            if isinstance(tags, str) and isinstance(desc, str) and isinstance(flags, int):
                rows.append(Bookmark(id=bid, url=url, metadata=metadata, tags=tags, desc=desc, flags=flags))
    return rows


def all_bookmarks(conn: sqlite3.Connection) -> list[Bookmark]:
    cur = conn.execute("SELECT id, URL, metadata, tags, `desc`, flags FROM bookmarks ORDER BY id")
    return collect_bookmarks(cur)


def search_bookmarks(conn: sqlite3.Connection, query: str) -> list[Bookmark]:
    """buku's substring search over url/title/desc/tags, case-insensitive -
    the shape its deep=False keyword path composes."""
    pattern = "%" + query.lower() + "%"
    cur = conn.execute(
        "SELECT id, URL, metadata, tags, `desc`, flags FROM bookmarks "
        "WHERE lower(URL) LIKE ? OR lower(metadata) LIKE ? OR lower(`desc`) LIKE ? OR lower(tags) LIKE ? "
        "ORDER BY id",
        [pattern, pattern, pattern, pattern],
    )
    return collect_bookmarks(cur)


def delete_bookmark(conn: sqlite3.Connection, bookmark_id: int) -> bool:
    cur = conn.execute("DELETE FROM bookmarks WHERE id = ?", [bookmark_id])
    conn.commit()
    return cur.rowcount > 0


def update_tags(conn: sqlite3.Connection, bookmark_id: int, tags: list[str]) -> bool:
    cur = conn.execute("UPDATE bookmarks SET tags = ? WHERE id = ?", [tag_string(tags), bookmark_id])
    conn.commit()
    return cur.rowcount > 0


def format_bookmark(bm: Bookmark) -> str:
    """The canonical one-line rendering of a bookmark row. Lives inside
    the package because the compiled subset's cross-module dataclass field
    export does not prime off consumer modules (#1897)."""
    return str(bm.id) + " " + bm.url + " " + bm.metadata + " " + bm.tags + " " + str(len(tags_of(bm.tags)))
