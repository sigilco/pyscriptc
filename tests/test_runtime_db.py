"""The pure-Python half of the db veneer pins the row-decode contract (#1872).

These tests run under CPython against the stdlib sqlite3: the same semantics
the compiled lowering pins byte-for-byte. Name matching, typed-parse type
validation, NULL into optionals, the zero-or-one spelling, the committing
write.
"""

from __future__ import annotations

import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pytest

from pyscriptc._runtime_db import db_execute, db_query, db_query_one


@dataclass
class User:
    id: int
    name: str
    score: float | None


@pytest.fixture()
def conn() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, score REAL)")
    db.execute("INSERT INTO users (name, score) VALUES ('ada', 1.5), ('bo', NULL)")
    db.commit()
    return db


def test_query_decodes_rows_by_name(conn: sqlite3.Connection) -> None:
    rows = db_query(User, conn, "SELECT id, name, score FROM users ORDER BY id")
    assert [type(r) for r in rows] == [User, User]
    assert rows[0].name == "ada"
    assert rows[0].score == 1.5
    assert rows[1].score is None


def test_query_matches_columns_by_name_not_position(conn: sqlite3.Connection) -> None:
    """A reordered SELECT decodes the same: the name is the contract."""
    rows = db_query(User, conn, "SELECT name, score, id FROM users ORDER BY id")
    assert rows[0].id == 1
    assert rows[0].name == "ada"


def test_query_rejects_a_type_mismatch(conn: sqlite3.Connection) -> None:
    """The typed-parse contract: a TEXT column does not decode into int."""

    @dataclass
    class WrongShape:
        id: int
        name: int  # the TEXT column into an int field

    with pytest.raises(ValueError, match="expected an integer"):
        db_query(WrongShape, conn, "SELECT id, name FROM users")


def test_query_skips_columns_without_fields(conn: sqlite3.Connection) -> None:
    """Extra columns skip the way unknown wire keys do."""
    rows = db_query(User, conn, "SELECT id, name, score, 'ignored' AS extra FROM users ORDER BY id")
    assert rows[0].name == "ada"


def test_query_one_answers_none_for_no_row(conn: sqlite3.Connection) -> None:
    assert db_query_one(User, conn, "SELECT id, name, score FROM users WHERE id = 99") is None


def test_query_one_raises_for_two_rows(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="zero or one"):
        db_query_one(User, conn, "SELECT id, name, score FROM users")


def test_query_one_decodes_the_single_row(conn: sqlite3.Connection) -> None:
    row = db_query_one(User, conn, "SELECT id, name, score FROM users WHERE name = ?", ("ada",))
    assert row is not None and row.id == 1


def test_execute_commits_and_answers_rowcount(conn: sqlite3.Connection) -> None:
    changed = db_execute(conn, "UPDATE users SET score = 2.0 WHERE name = 'ada'")
    assert changed == 1
    # The commit already ran: a fresh read inside the same connection sees it,
    # and no commit ceremony stands between the write and durability.
    rows = db_query(User, conn, "SELECT id, name, score FROM users WHERE name = 'ada'")
    assert rows[0].score == 2.0


def test_execute_rowcount_zero_when_nothing_matches(conn: sqlite3.Connection) -> None:
    assert db_execute(conn, "UPDATE users SET score = 2.0 WHERE name = 'nobody'") == 0
