"""beetsnative: beets' library store core, compile-native in both worlds.

The db-lane receipt for the beets row of the outreach lanes: beets'
persistence is a fixed-schema items table plus an entity-attribute-value
flex table for plugin fields - and both halves are the exact sqlite3
shape the pyscriptc-sqlite adapter lowers. The store core (add/query/
update items, the flex-attribute algebra, album linkage) compiles
unmodified and answers byte-identical in both worlds.

The schema mirrors beets 3.x: items(id, path, title, artist, album,
album_id, length, bitrate, format, ...) as a fixed table, plus
item_attributes(entity_id, key, value) - the flex table beets uses for
plugin-contributed fields, which is how a fixed schema absorbs arbitrary
per-plugin data without migrations. That EAV shape is the genuinely new
element over the buku receipt: the join-back decode is positional like
every sqlite-lane row.
"""

import sqlite3
from dataclasses import dataclass

SCHEMA_ITEMS = (
    "CREATE TABLE if not exists items ("
    "id integer primary key, "
    "path text, "
    "title text, "
    "artist text, "
    "album text, "
    "album_id integer, "
    "length real, "
    "bitrate integer, "
    "format text)"
)

SCHEMA_FLEX = (
    "CREATE TABLE if not exists item_attributes (id integer primary key, entity_id integer, key text, value text)"
)

SCHEMA_ALBUMS = "CREATE TABLE if not exists albums (id integer primary key, album text, albumartist text, year integer)"


@dataclass
class Item:
    id: int
    path: str
    title: str
    artist: str
    album: str
    album_id: int
    length: float
    bitrate: int
    format: str


def initdb(path: str) -> sqlite3.Connection:
    """The library database, schema ensured - beets' Library shape."""
    conn = sqlite3.connect(path)
    conn.execute(SCHEMA_ITEMS)
    conn.execute(SCHEMA_FLEX)
    conn.execute(SCHEMA_ALBUMS)
    conn.commit()
    return conn


def add_album(conn: sqlite3.Connection, album: str, albumartist: str, year: int) -> int:
    cur = conn.execute(
        "INSERT INTO albums(album, albumartist, year) VALUES (?, ?, ?)",
        [album, albumartist, year],
    )
    conn.commit()
    return cur.lastrowid


def add_item(
    conn: sqlite3.Connection,
    path: str,
    title: str,
    artist: str,
    album: str,
    album_id: int,
    length: float,
    bitrate: int,
    fmt: str,
) -> int:
    """Insert one item, answering the rowid - beets' Item.store core."""
    cur = conn.execute(
        "INSERT INTO items(path, title, artist, album, album_id, length, bitrate, format)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [path, title, artist, album, album_id, length, bitrate, fmt],
    )
    conn.commit()
    return cur.lastrowid


def set_flex(conn: sqlite3.Connection, item_id: int, key: str, value: str) -> None:
    """The flex-attribute write: replace-any-existing, insert-otherwise.

    beets' flex table is key-per-(entity, key); the store shape here is
    the honest one-statement-at-a-time form the sqlite lane lowers."""
    cur = conn.execute(
        "SELECT id FROM item_attributes WHERE entity_id = ? AND key = ?",
        [item_id, key],
    )
    row = cur.fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO item_attributes(entity_id, key, value) VALUES (?, ?, ?)",
            [item_id, key, value],
        )
    else:
        rid = row[0]
        if isinstance(rid, int):
            conn.execute(
                "UPDATE item_attributes SET value = ? WHERE id = ?",
                [value, rid],
            )
    conn.commit()


def get_flex(conn: sqlite3.Connection, item_id: int, key: str) -> str:
    """The flex-attribute read, answering the empty string for a miss."""
    cur = conn.execute(
        "SELECT value FROM item_attributes WHERE entity_id = ? AND key = ?",
        [item_id, key],
    )
    row = cur.fetchone()
    if row is None:
        return ""
    value = row[0]
    if isinstance(value, str):
        return value
    return ""


def collect_items(cur: sqlite3.Cursor) -> list[Item]:
    """The fetch loop with the positional row decode inline: rows answer
    as positional lists of tagged dynamic cells, and the dynamic cannot
    cross a typed function boundary, so narrowing lives at the fetch."""
    rows: list[Item] = []
    while True:
        row = cur.fetchone()
        if row is None:
            break
        rid = row[0]
        path = row[1]
        title = row[2]
        artist = row[3]
        album = row[4]
        album_id = row[5]
        length = row[6]
        bitrate = row[7]
        fmt = row[8]
        length_f = -1.0
        if isinstance(length, float):
            length_f = length
        elif isinstance(length, int):
            length_f = float(length)
        if (
            isinstance(rid, int)
            and isinstance(path, str)
            and isinstance(title, str)
            and isinstance(artist, str)
            and isinstance(album, str)
            and isinstance(album_id, int)
            and length_f >= 0.0
            and isinstance(bitrate, int)
            and isinstance(fmt, str)
        ):
            rows.append(
                Item(
                    id=rid,
                    path=path,
                    title=title,
                    artist=artist,
                    album=album,
                    album_id=album_id,
                    length=length_f,
                    bitrate=bitrate,
                    format=fmt,
                )
            )
    return rows


def all_items(conn: sqlite3.Connection) -> list[Item]:
    cur = conn.execute(
        "SELECT id, path, title, artist, album, album_id, length, bitrate, format FROM items ORDER BY id"
    )
    return collect_items(cur)


def find_by_artist(conn: sqlite3.Connection, artist: str) -> list[Item]:
    """beets' field-query core: exact-match on one fixed field."""
    cur = conn.execute(
        "SELECT id, path, title, artist, album, album_id, length, bitrate, format"
        " FROM items WHERE artist = ? ORDER BY id",
        [artist],
    )
    return collect_items(cur)


def update_title(conn: sqlite3.Connection, item_id: int, title: str) -> None:
    conn.execute("UPDATE items SET title = ? WHERE id = ?", [title, item_id])
    conn.commit()


def format_item(item: Item) -> str:
    """The one-line render - kept in-package because cross-module field
    export does not prime the field table (issue #1897)."""
    return (
        str(item.id)
        + " | "
        + item.artist
        + " - "
        + item.title
        + " ["
        + item.album
        + "] "
        + str(int(item.length))
        + "s "
        + item.format
    )
