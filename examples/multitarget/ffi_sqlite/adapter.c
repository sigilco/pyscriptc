/* The FFI adapter unit for the system SQLite. The library is the real
   libsqlite3 (libs = ["sqlite3"]); this file is only the glue the
   manifest needs: the two ABI thunks (the signature the compiler's
   caller lowers against, marshalling the runtime's PsBuf strings into
   the library's const char *) and the error bridge (a nonzero
   sqlite rc raises the runtime's RuntimeError with sqlite's own
   message). The handle carrier follows the pyscriptc-sqlite adapter:
   a one-pointer struct, so the handle type is sized for the IR.
   A GPU adapter has exactly this shape, with the vendor's symbols in
   the manifest rows and the vendor's headers on include_dirs. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sqlite3.h>
#include "ps_rt.h"

typedef struct ffi_sqlite_db {
    sqlite3 *db; /* NULL once closed */
} ffi_sqlite_db;

/* The PsBuf payload of a str slot (ps_rt.h: byte length, data). The
   marshalling buffer is the adapter's own, never the runtime's: plain
   malloc/free pairs. Result strings cross into the program, so those
   allocate through ps_str_backing instead: the program's retain/release
   pair owns them from birth. Memory from the runtime's ps_alloc must be
   released with ps_free, never the system free — the small-object
   allocator hands out window memory the system free cannot accept. */
static char *cstr_of(const PsBuf *b) {
    char *s = (char *)malloc((size_t)b->len + 1);
    if (s == NULL) {
        abort();
    }
    memcpy(s, b->data, (size_t)b->len);
    s[b->len] = 0;
    return s;
}

__attribute__((noreturn)) static void sqlite_fail(sqlite3 *db, const char *what) {
    char msg[256];
    snprintf(msg, sizeof msg, "ffi_sqlite: %s: %s", what,
             db != NULL ? sqlite3_errmsg(db) : sqlite3_errstr(SQLITE_NOMEM));
    ps_raise_cstr(PS_RUNTIMEERROR, msg);
}

/* open(path) -> Db: SQLITE_OPEN_READWRITE|CREATE, the real sqlite3_open_v2. */
ffi_sqlite_db *ps_ffi_sqlite_open(int64_t path_len, const char *path_data) {
    PsBuf pb = { path_len, (char *)path_data };
    char *cpath = cstr_of(&pb);
    sqlite3 *db = NULL;
    int rc = sqlite3_open_v2(cpath, &db,
                             SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE, NULL);
    free(cpath);
    if (rc != SQLITE_OK) {
        sqlite_fail(db, "open");
    }
    ffi_sqlite_db *conn = (ffi_sqlite_db *)ps_alloc((int64_t)sizeof *conn);
    conn->db = db;
    return conn;
}

/* close(db): consumed by the manifest row, so the program cannot use
   the handle after the call; the [[handle]] frees is this same path. */
void ps_ffi_sqlite_close(ffi_sqlite_db *conn) {
    if (conn == NULL || conn->db == NULL) {
        ps_raise_cstr(PS_VALUEERROR, "ffi_sqlite: Cannot operate on a closed database.");
    }
    if (sqlite3_close_v2(conn->db) != SQLITE_OK) {
        sqlite_fail(conn->db, "close");
    }
    conn->db = NULL;
}

/* --- execute and query: the real sqlite3_prepare_v2/step/column_* ---- */

/* execute(db, sql) -> list[str]: prepare, run to the end, and hand back
   the first column of every row as the runtime's list of string cells.
   The library does the parsing, the stepping and the value extraction;
   the adapter only marshals the cells. */
void *ps_ffi_sqlite_execute(ffi_sqlite_db *conn, int64_t sql_len, const char *sql_data) {
    PsBuf pb = { sql_len, (char *)sql_data };
    char *csql = cstr_of(&pb);
    sqlite3_stmt *stmt = NULL;
    int rc = sqlite3_prepare_v2(conn->db, csql, -1, &stmt, NULL);
    free(csql);
    if (rc != SQLITE_OK) {
        sqlite_fail(conn->db, "prepare");
    }
    PsSeq *rows = ps_seq_new((int64_t)sizeof(PsBuf), 0);
    while ((rc = sqlite3_step(stmt)) == SQLITE_ROW) {
        const unsigned char *text = sqlite3_column_text(stmt, 0);
        int64_t len = text != NULL ? (int64_t)sqlite3_column_bytes(stmt, 0) : 0;
        char *copy = ps_str_backing(len);
        if (len > 0) {
            memcpy(copy, text, (size_t)len);
        }
        PsBuf cell = { len, copy };
        ps_seq_push(rows, &cell);
    }
    if (rc != SQLITE_DONE) {
        sqlite_fail(conn->db, "step");
    }
    sqlite3_finalize(stmt);
    return rows;
}
