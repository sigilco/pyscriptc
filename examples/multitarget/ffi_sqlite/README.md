# ffi_sqlite: the seam against the real system SQLite

The manifest links the real libsqlite3 (`libs = ["sqlite3"]`) and
binds the library's own symbols: `sqlite3_open_v2`,
`sqlite3_prepare_v2`, `sqlite3_step`, `sqlite3_column_text`,
`sqlite3_close_v2`. The adapter C is only the marshalling glue (the
runtime's `PsBuf` strings into sqlite's `const char *`, the rows back
into the runtime's list) and the error bridge (a nonzero rc raises the
runtime's RuntimeError with sqlite's own message). The SQL parsing,
the stepping and the value extraction are sqlite's.

This is the shape a CUDA or TensorRT adapter has: the vendor's
headers on the include path, the vendor's library on `libs`, typed py
signatures over the vendor's real API. Nothing here is a stand-in, so
the example cannot pass by having invented its own library.

Build and run from the repo root:

    export CPATH="/opt/homebrew/opt/sqlite/include:$CPATH"
    export LIBRARY_PATH="/opt/homebrew/opt/sqlite/lib:$LIBRARY_PATH"
    uv run pyscriptc compile examples/multitarget/ffi_sqlite/kern.py \
        --ffi examples/multitarget/ffi_sqlite/ffi.toml --emit bin --run

Expected output, byte-identical to CPython's own `sqlite3` on the same
SQL:

    hello from sqlite

The proof that the library is real is in the artifact: the compiled
binary's load commands name the system library.

    $ otool -L ffi_sqlite_demo | grep sqlite
        /usr/lib/libsqlite3.dylib (compatibility version 9.0.0, ...)

Linux: `apt install libsqlite3-dev` (Debian/Ubuntu) or
`dnf install sqlite-devel` (Fedora); the default search path then
needs no `CPATH`/`LIBRARY_PATH`.
