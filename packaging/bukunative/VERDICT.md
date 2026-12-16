# bukunative: the db-lane receipt verdict

> **Status: frozen few-shot example, not a maintained product.** This
> package is a learning exemplar of the db lane (fixed schema over the sqlite veneer, shared-database proof) recipe family - a
> worked example of the compile-native migration shape. It is frozen as
> of the 0.12.0 ecosystem triage and does not track upstream. Copy the
> recipe into your own project; do not depend on the package.


The outreach doc's lane-3 question for buku/beets: with the db lane landed
(pyscriptc-sqlite, #1343), does a sqlite-backed application core compile
native? **Yes - buku's bookmark store core compiles unmodified against the
stdlib-shaped sqlite3 surface and answers byte-identical in both worlds,
and the database the compiled binary writes reads back correctly through
the real sqlite3 with buku's exact schema and tag normalization - so a
compiled binary and the real buku can share one database file.**

## The receipt

The probe exercises the store's full CRUD shape: schema init, insert with
buku's comma-wrapped tag serialization, list, substring search over
url/title/desc/tags, tag update, delete - byte-identical between the
compiled static binary and the interpreted twin. Because the adapter
claims the stdlib module name `sqlite3`, the same `import sqlite3` in the
package resolves to the stdlib on CPython and to the vendored-amalgamation
adapter when compiled - zero shim code in the package itself.

## What the store core is

buku's schema, read off buku 5.1: bookmarks(id, URL unique, metadata,
tags, desc, flags). The tag algebra matches buku's exact normalization
(comma-wrapped, `,tag1,tag2,`), so interop with a real buku database is
by construction, not by promise. Out of scope per the honest split: the
network fetch side of add_rec (title scraping is the consumer's lane,
not the store's), the encryption options, and the bs4 import/export
surface (the html-parsing migration, a separate lane).

## Compile-shape findings (the sqlite lane's consumer contract)

- **Rows are positional lists of tagged dynamic cells, not dicts** -
  `row[0]` in column order, narrowed through `isinstance` before entering
  typed models. The dynamic value has no annotation spelling, so the
  decode cannot cross a typed function boundary: the fetch loop and the
  narrowing live together in the collector shape.
- **Params bind as lists, never tuples** - `[url, title, ...]`.
- **`fetchone` in a while loop is the compilable consumption shape** -
  iterating `fetchall()` fences on the Any element type.
- **`str.join` is not in the lowered subset** - accumulation loops.
- **Custom backends carry a provenance pin**: the consumer's pyproject
  declares `trusted-backends = ["db.sqlite=<sha256 of ffi.toml>"]` - the
  trust shape for backend capabilities, discovered here for the first
  consumer outside the compiler's own test suite.
- One trust-shape note: the pin is the manifest's hash, so a rebuilt or
  modified vendored amalgamation does not invalidate it - provenance
  covers the manifest, not the objects it names.

## What this unlocks

beets (the same sqlite shape plus mutagen/unidecode migrations - volume,
not fences) and ArchiveBox's archiver core (subprocess orchestration; its
django state is the split the doc already named). The db-lane blocker the
outreach doc named for three projects is closed.
