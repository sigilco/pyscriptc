# beetsnative: the beets library-store verdict

The last item of the outreach doc's lane 3. The question: does beets'
library persistence compile native? **Yes - the fixed-schema items table
plus the entity-attribute-value flex table both compile unmodified
against the stdlib-shaped sqlite3 surface, byte-identical in both worlds,
and the compiled binary's database reads back in real sqlite3 with beets'
exact schema.**

## What beets' persistence actually is

Read off beets 3.x: `items` is a fixed table (~80 fields in full beets;
the receipt carries the core nine), `item_attributes` is the EAV flex
table plugin fields live in - the mechanism by which a fixed schema
absorbs arbitrary per-plugin data without migrations. `albums` is a
second fixed table items link into. No ORM machinery is load-bearing in
the store core: it is parameter-bound CRUD over a fixed schema, exactly
the sqlite-lane shape.

The genuinely new element over the buku receipt: the **EAV flex write
shape** - probe-then-insert-or-update keyed by (entity_id, key). It
compiles clean; the probe row's id narrows positionally like every
sqlite-lane row.

## The receipt

`tests/test_two_worlds.py` compiles the harness program and diffs the
compiled binary against the interpreted package over: album/item inserts,
the flex write-rotate-read algebra, exact-match artist query, title
update, and the full table render. Byte-identical. The compiled binary's
database then reads back in real sqlite3 verifying beets' exact stored
shapes - the two-worlds-shared-artifact interop the lane exists to prove
(a compiled importer and CPython beets share one library file).

## Lane recipes surfaced

- **Tuple-form `isinstance(x, (int, float))` does not lower** (PS2001) -
  the respell is sequential narrowing into a typed local, which is also
  the more explicit shape.
- The rest of the sqlite consumer contract applies unchanged: positional
  list rows, fetchone-while, list params, the trusted-backends pin, and
  format helpers in-package against the #1897 field-export wall.

## What remains for a full beets receipt

Volume and two real investigations, no new fence families: the scanner
(os.walk - check the walk lane) and mutagen-shaped tag IO. The tag layer
is the interesting one: mutagen is pure Python but deeply dynamic
(per-format dispatch tables, class registries) - the honest compile-native
answer is probably a fixed set of format parsers (FLAC/MP3 cover the
center of gravity) in the typed-transform shape, exactly the kind of work
the migration recipes now systematize.
