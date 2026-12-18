"""The pure-Python half of the compile-native database veneer (issue #1872).

One spelling, two worlds: under CPython `db_query` runs as ordinary Python
over the stdlib sqlite3 cursor — the row decode is real validation, not a
no-op — and the compiler recognizes the identical call and lowers it to a
per-model decode over the compile-native sqlite3 subset. The same file
behaves the same in both worlds, the package-shape rule every pyscriptc
library follows.

The contract:

- `db_query(Model, conn, sql, params)` runs the query and decodes every row
  into the dataclass shape. Columns match fields BY NAME, so a schema that
  reorders columns decodes the same; a column with no field is skipped the
  way an unknown wire key is, and a field with no column raises ValueError
  the way a missing required key does. The type validation is the
  typed-parse contract exact: bool/int exact types, float widens int,
  optional fields take NULL as None, validators weave after the decode.
- `db_query_one` is the zero-or-one spelling: no row answers None, two or
  more rows raise ValueError — the silent first-row pick is how a missing
  WHERE clause hides.
- `db_execute` is the writing spelling: the rowcount answers so the caller
  sees whether the WHERE matched, and the connection commits before the
  answer — a write that needs an explicit commit ceremony is a write that
  gets lost.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from pyscriptc._runtime_model import _hydrate_model
from pyscriptc.tacc import tacc, tset


def _row_document(columns: list[str], row: Any) -> dict[str, Any]:
    document: dict[str, Any] = {}
    for index, name in enumerate(columns):
        tset(document, name, tacc(row, index))
    return document


def db_query(model: type, conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[Any]:
    """Run the query and decode every row into the model shape."""
    cur = conn.execute(sql, params)
    columns = [entry[0] for entry in cur.description]
    rows: list[Any] = []
    for row in cur.fetchall():
        rows.append(_hydrate_model(model, _row_document(columns, row)))
    return rows


def db_query_one(model: type, conn: sqlite3.Connection, sql: str, params: tuple = ()) -> Any:
    """The zero-or-one spelling: None for no row, ValueError for two or more."""
    rows = db_query(model, conn, sql, params)
    if len(rows) > 1:
        raise ValueError(f"db_query_one: the query answers {len(rows)} rows, expected zero or one")
    if not rows:
        return None
    return rows[0]


def db_execute(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> int:
    """The writing spelling: commit, then answer the rowcount."""
    cur = conn.execute(sql, params)
    conn.commit()
    return cur.rowcount
