# Typed database rows: the db veneer

The db veneer is the compile-native answer to the ORM-shaped half of the PyPI database ecosystem (issue [#1872](https://github.com/sigilco/pyscriptc/issues/1872)), and it follows the package shape every pyscriptc library follows: the same file runs under CPython for debugging — the row decode is real validation, not a no-op — and the compiler recognizes the identical spellings and desugars them into the vendored-sqlite composition. One contract, both worlds.

```python
import sqlite3
from dataclasses import dataclass
from pyscriptc import db_query, db_query_one, db_execute


@dataclass
class User:
    id: int
    name: str
    score: float | None


db: sqlite3.Connection = sqlite3.connect(":memory:")
db_execute(db, "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, score REAL)")
db_execute(db, "INSERT INTO users (name, score) VALUES ('ada', 1.5)")

users: list[User] = db_query(User, db, "SELECT id, name, score FROM users")
one: User | None = db_query_one(User, db, "SELECT id, name, score FROM users WHERE id = 1")
```

## The contract

- `db_query(Model, conn, sql, params=())` runs the query and decodes every row into the dataclass shape. Columns match fields **by name**, so a schema that reorders columns decodes the same; a column with no field skips the way an unknown wire key does; a field with no column raises `ValueError`. The validation is the typed-parse contract exact — bool/int exact types, float widens int, NULL decodes into an optional as None, `AfterValidator` metadata weaves after the decode.
- `db_query_one` is the zero-or-one spelling: no row answers None, two or more rows raise `ValueError`. The silent first-row pick is how a missing WHERE clause hides, so there is no first-row spelling at all.
- `db_execute` is the writing spelling: the rowcount answers so the caller sees whether the WHERE matched, and the connection commits before the answer — a write that needs an explicit commit ceremony is a write that gets lost.

## What the compile does

The compiler rewrites each spelling into a per-model helper at desugar time: the fetch loop over the byte-exact sqlite3 subset, the column-name assembly, and the typed parse per row. There is no reflection anywhere — the model is a bare class name the compiler resolves statically, the same rule `typed_loads` sets. The v1 constraints refuse honestly:

- the model is a bare class name, not a computed type token;
- the connection comes through the `import sqlite3` spelling — the byte-exact lane's canonical import — since the synthesized helper annotates it;
- the arguments are positional.

## What the veneer is not

The compile-side runtime is the vendored-sqlite adapter the `pyscriptc-sqlite` packaging already ships — the same community-maintained adapter shape as every FFI lane. There is no query builder, no session identity map, no migration machinery: the veneer is the row-decode contract SQLAlchemy's core usage actually exercises, and SQL is spelled as SQL. Postgres and mongo wire-protocol drivers are the [#1872](https://github.com/sigilco/pyscriptc/issues/1872) sequencing's later lanes, shaped on this same contract.
