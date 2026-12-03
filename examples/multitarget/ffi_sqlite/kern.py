"""The typed core calling the real system SQLite through --ffi.

The library is the actual libsqlite3 the linker links (`libs =
["sqlite3"]`); nothing here is a stand-in. The manifest binds the
library's own symbols, so the SQL is parsed, stepped and extracted by
sqlite itself. The same manifest shape is what a CUDA or TensorRT
adapter uses: the vendor's headers on the include path, the vendor's
library on libs, typed py signatures over the vendor's real API.

Build and run from the repo root (libsqlite3 must be findable; on
macOS with Homebrew, CPATH and LIBRARY_PATH below):

  export CPATH="/opt/homebrew/opt/sqlite/include:$CPATH"
  export LIBRARY_PATH="/opt/homebrew/opt/sqlite/lib:$LIBRARY_PATH"
  uv run pyscriptc compile examples/multitarget/ffi_sqlite/kern.py \
      --ffi examples/multitarget/ffi_sqlite/ffi.toml --emit bin --run

Expected output (the same text CPython's own sqlite3 module prints for
the same SQL):

  hello from sqlite
"""

import ffi_sqlite


def main() -> None:
    db: ffi_sqlite.Db = ffi_sqlite.open("/tmp/ffi_sqlite_demo.db")
    rows: list[str] = ffi_sqlite.execute(db, "SELECT 'hello from sqlite'")
    for r in rows:
        print(r)
    ffi_sqlite.close(db)


if __name__ == "__main__":
    main()
