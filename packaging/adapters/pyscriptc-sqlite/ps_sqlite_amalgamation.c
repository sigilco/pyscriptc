// SPDX-License-Identifier: Apache-2.0
/* The adapter's translation unit for the vendored SQLite amalgamation: the
compile options the adapter owns, then the pinned source, unmodified. The
manifest lists this file as its `[[source]]`, so every build of the adapter
gets the same options.

The vendored files stay byte-identical to the pin: nothing here patches them,
and fetch_vendor.py keeps verifying every hash.

The line below names the amalgamation this unit compiles. The compiler's
object cache keys on this file's content and not on the files it includes, so
a pin bump must change this line, and tests/test_ffi_sqlite_adapter.py holds
it equal to vendor/VENDOR.toml.

pinned sqlite3.c sha256: 0c657666d819f261cc4007526ad57e1669de9949df7a8ea847aa284a2bf0ee52 */

/* FTS5 (issue #1454): `CREATE VIRTUAL TABLE ... USING fts5`, MATCH, rank,
bm25(), highlight() and snippet(). It needs libm, which every link line has. */
#define SQLITE_ENABLE_FTS5 1

#if defined(__has_include)
#if !__has_include("vendor/sqlite3.c")
#error "pyscriptc-sqlite: vendor/sqlite3.c is missing; run python -I fetch_vendor.py in the adapter directory"
#endif
#endif

#include "vendor/sqlite3.c"
