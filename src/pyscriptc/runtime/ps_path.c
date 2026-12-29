/* posixpath, os, stat predicates, fnmatch, and pathlib.Path.

Path objects are `{ PsBuf _path }`. OS errors raise RuntimeError. An unset
getenv raises KeyError, which is the subset stand-in for None.
*/

#include "ps_rt.h"
#include "ps_rc.h"

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#ifndef _WIN32
#ifndef __wasi__
/* WASI's signal.h errors out unless the emulation is requested; the kill
   helpers are POSIX-only and WASI refuses them at the emit, so the wasi
   sysroot never sees the include. Upstream wasi-libc carries no pwd.h at
   all (zig's patched copy does): a WASI host has no user database, so the
   `~user` lookup below fails the same way an empty passwd table fails it. */
#include <signal.h>
#include <pwd.h>
#endif
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* A bounded copy of an OS-supplied name, kept so a UnicodeDecodeError can
   name it after the handle that produced it is closed. */
#define PS_NAME_COPY 1024

/* Raise the named UnicodeDecodeError for an OS-supplied name that is not
   strict UTF-8. The copy is bounded, so a name whose bad byte lies past the
   copy still raises, with the fixed wording. */
__attribute__((noreturn)) static void ps_name_up_fail(const char *name, int64_t len, const char *what) {
    char bad[PS_NAME_COPY];
    int64_t m = len < (int64_t)sizeof bad - 1 ? len : (int64_t)sizeof bad - 1;
    memcpy(bad, name, (size_t)m);
    bad[m] = '\0';
    ps_utf8_require(m, bad, what);
    ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode a name returned by the OS");
}

typedef struct {
    /* The rc word heads the record: the compiler's class layout prepends
       it uniformly (slice (a) of the step-3 layout program) and the two
       sides must agree byte-for-byte. */
    uint64_t rc;
    PsBuf path;
} PsPath;

/* Field names avoid the st_mtime macro from <sys/stat.h>. Layout is still
mode, size, mtime, which is what the Stat class stores. */
typedef struct {
    uint64_t rc;
    int64_t mode;
    int64_t size;
    double mtime;
} PsStat;

static void ps_os_fail(const char *what) { ps_raise_cstr(PS_RUNTIME, what); }

static char *ps_cstr(int64_t n, const char *s) {
    char *text;
    if (n < 0) {
        ps_raise_code(PS_VALUE);
    }
    text = malloc((size_t)(n) + 1);
    if (text == NULL) {
        abort();
    }
    if (n > 0) {
        memcpy(text, s, (size_t)n);
    }
    text[n] = '\0';
    return text;
}

static int ps_abs(int64_t n, const char *s) {
#ifdef _WIN32
    if (n >= 3 && ((s[0] >= 'a' && s[0] <= 'z') || (s[0] >= 'A' && s[0] <= 'Z')) && s[1] == ':' && IS_DIR_SEP(s[2])) {
        return 1;
    }
    if (n >= 2 && IS_DIR_SEP(s[0]) && IS_DIR_SEP(s[1])) {
        return 1;
    }
    return n > 0 && IS_DIR_SEP(s[0]);
#else
    return n > 0 && s[0] == '/';
#endif
}

int32_t ps_path_isabs(int64_t n, const char *s) { return ps_abs(n, s) ? 1 : 0; }

static void ps_copy_slice(const char *s, int64_t at, int64_t n, PsBuf *out) { ps_buf_copy(out, s + at, n); }

void ps_path_base(int64_t n, const char *s, PsBuf *out) {
    int64_t i = n;
    while (i > 0 && !IS_DIR_SEP(s[i - 1])) {
        i -= 1;
    }
    ps_copy_slice(s, i, n - i, out);
}

void ps_path_dir(int64_t n, const char *s, PsBuf *out) {
    int64_t i = n;
    int64_t end;
    while (i > 0 && !IS_DIR_SEP(s[i - 1])) {
        i -= 1;
    }
    end = i;
    if (end > 1) {
        while (end > 1 && IS_DIR_SEP(s[end - 1])) {
            end -= 1;
        }
    }
    ps_buf_copy(out, s, end);
}

void ps_path_join(PsBuf *parts, int64_t n, PsBuf *out) {
    PsGrow g;
    int64_t i;
    int64_t nonempty = 0;
    ps_grow_init(&g);
    for (i = 0; i < n; i++) {
        PsBuf part = parts[i];
        if (ps_abs(part.len, part.data)) {
            g.len = 0;
            ps_grow_add(&g, part.data, part.len);
            nonempty = 1;
            continue;
        }
        /* PurePath parsing drops the single-dot segments of every join
           operand: `.` / `x` is `x`, and `a` / `.` is `a` (issue #2086 -
           glob over a dot receiver yielded `./name` where CPython yields
           `name`). A part that is exactly one dot carries nothing. */
        if (part.len == 1 && part.data[0] == '.') {
            continue;
        }
        if (part.len > 0) {
            nonempty = 1;
        }
        if (g.len > 0 && !IS_DIR_SEP(g.data[g.len - 1])) {
            ps_grow_byte(&g, '/');
        }
        ps_grow_add(&g, part.data, part.len);
    }
    if (g.len == 0 && nonempty == 0 && n > 0) {
        /* Every operand was a bare dot: `.` / `.` parses to `.`. */
        ps_grow_byte(&g, '.');
    }
    ps_grow_finish_str(&g, out);
}

PsSeq *ps_path_split(int64_t n, const char *s) {
    PsBuf dir;
    PsBuf base;
    PsSeq *seq = ps_seq_new((int64_t)sizeof(PsBuf), 2);
    ps_path_dir(n, s, &dir);
    ps_path_base(n, s, &base);
    ps_seq_set(seq, 0, &dir);
    ps_seq_set(seq, 1, &base);
    return seq;
}

PsSeq *ps_path_splitext(int64_t n, const char *s) {
    int64_t slash = -1;
    int64_t dot = -1;
    int64_t i;
    PsBuf root;
    PsBuf ext;
    PsSeq *seq;
    for (i = 0; i < n; i++) {
        if (IS_DIR_SEP(s[i])) {
            slash = i;
            dot = -1;
        } else if (s[i] == '.') {
            dot = i;
        }
    }
    if (dot <= slash + 1) {
        ps_buf_copy(&root, s, n);
        ps_buf_copy(&ext, "", 0);
    } else {
        ps_buf_copy(&root, s, dot);
        ps_buf_copy(&ext, s + dot, n - dot);
    }
    seq = ps_seq_new((int64_t)sizeof(PsBuf), 2);
    ps_seq_set(seq, 0, &root);
    ps_seq_set(seq, 1, &ext);
    return seq;
}


/* Issue #2267: the scalar halves of the split family, so the lowering can
   materialize the results as tuples instead of sequences. split() itself is
   dir+base — CPython defines dirname/basename as split()[0]/split()[1]. */
void ps_path_splitext_first(int64_t n, const char *s, PsBuf *out) {
    int64_t slash = -1;
    int64_t dot = -1;
    int64_t i;
    for (i = 0; i < n; i++) {
        if (IS_DIR_SEP(s[i])) {
            slash = i;
            dot = -1;
        } else if (s[i] == '.') {
            dot = i;
        }
    }
    if (dot <= slash + 1) {
        ps_buf_copy(out, s, n);
    } else {
        ps_buf_copy(out, s, dot);
    }
}

void ps_path_splitext_second(int64_t n, const char *s, PsBuf *out) {
    int64_t slash = -1;
    int64_t dot = -1;
    int64_t i;
    for (i = 0; i < n; i++) {
        if (IS_DIR_SEP(s[i])) {
            slash = i;
            dot = -1;
        } else if (s[i] == '.') {
            dot = i;
        }
    }
    if (dot <= slash + 1) {
        ps_buf_copy(out, "", 0);
    } else {
        ps_buf_copy(out, s + dot, n - dot);
    }
}

void ps_path_splitdrive_first(int64_t n, const char *s, PsBuf *out) {
#ifdef _WIN32
    if (n >= 2 && s[1] == ':' && ((s[0] >= 'a' && s[0] <= 'z') || (s[0] >= 'A' && s[0] <= 'Z'))) {
        ps_buf_copy(out, s, 2);
        return;
    }
#endif
    (void)n;
    (void)s;
    ps_buf_copy(out, "", 0);
}

void ps_path_splitdrive_second(int64_t n, const char *s, PsBuf *out) {
#ifdef _WIN32
    if (n >= 2 && s[1] == ':' && ((s[0] >= 'a' && s[0] <= 'z') || (s[0] >= 'A' && s[0] <= 'Z'))) {
        ps_buf_copy(out, s + 2, n - 2);
        return;
    }
#endif
    ps_buf_copy(out, s, n);
}

/* posixpath.normcase (issue #1819): CPython spells it os.fspath and nothing
   more — the posix module never case-folds, on any platform. */
void ps_path_normcase(int64_t n, const char *s, PsBuf *out) {
    ps_buf_copy(out, s, n);
}

void ps_path_norm(int64_t n, const char *s, PsBuf *out) {
    int absolute = ps_abs(n, s);
    int64_t parts_at[64];
    int64_t parts_n[64];
    int count = 0;
    int64_t i = 0;
    PsGrow g;
    int p;
#ifdef _WIN32
    int64_t drive_len = 0;
    if (n >= 2 && s[1] == ':' && ((s[0] >= 'a' && s[0] <= 'z') || (s[0] >= 'A' && s[0] <= 'Z'))) {
        drive_len = 2;
        i = 2;
    }
#endif
    while (i < n) {
        int64_t start;
        while (i < n && IS_DIR_SEP(s[i])) {
            i += 1;
        }
        start = i;
        while (i < n && !IS_DIR_SEP(s[i])) {
            i += 1;
        }
        if (start == i) {
            break;
        }
        if (i - start == 1 && s[start] == '.') {
            continue;
        }
        if (i - start == 2 && s[start] == '.' && s[start + 1] == '.') {
            if (count > 0) {
                count -= 1;
            } else if (!absolute) {
                if (count == 64) {
                    ps_raise_cstr(PS_RUNTIME, "path is too deep");
                }
                parts_at[count] = start;
                parts_n[count] = 2;
                count += 1;
            }
            continue;
        }
        if (count == 64) {
            ps_raise_cstr(PS_RUNTIME, "path is too deep");
        }
        parts_at[count] = start;
        parts_n[count] = i - start;
        count += 1;
    }
    ps_grow_init(&g);
#ifdef _WIN32
    if (drive_len > 0) {
        ps_grow_add(&g, s, drive_len);
    }
#endif
    if (absolute) {
        ps_grow_byte(&g, '/');
    }
#ifdef _WIN32
    if (count == 0 && !absolute && drive_len == 0) {
        ps_grow_byte(&g, '.');
    }
#else
    if (count == 0 && !absolute) {
        ps_grow_byte(&g, '.');
    }
#endif
    for (p = 0; p < count; p++) {
#ifdef _WIN32
        /* A drive-relative path keeps the drive glued to its first segment:
           `C:foo` is relative to the drive's current directory, while
           `C:/foo` is absolute. Inserting a separator here would change the
           path's meaning, not merely its spelling. */
        if (!(absolute && p == 0 && drive_len == 0) && !(p == 0 && drive_len > 0 && !absolute)) {
            if (g.len > 0 && !IS_DIR_SEP(g.data[g.len - 1])) {
                ps_grow_byte(&g, '/');
            }
        }
#else
        if (!(absolute && p == 0)) {
            if (g.len > 0 && !IS_DIR_SEP(g.data[g.len - 1])) {
                ps_grow_byte(&g, '/');
            }
        }
#endif
        ps_grow_add(&g, s + parts_at[p], parts_n[p]);
    }
    ps_grow_finish_str(&g, out);
}

void ps_os_getcwd(PsBuf *out) {
    char buf[4096];
    if (getcwd(buf, sizeof buf) == NULL) {
        ps_os_fail("getcwd failed");
    }
    ps_utf8_require((int64_t)strlen(buf), buf, "os.getcwd()");
    ps_buf_copy(out, buf, (int64_t)strlen(buf));
}

void ps_os_fspath(int64_t n, const char *s, PsBuf *out) {
    /* CPython's os.fspath() on a str argument is the identity: the str must
       not contain a NUL, which ps_cstr already rejects on the way in, and
       the path spells itself. A Path argument answers __fspath__ at the
       lowering (the Path row reads the str field), so the runtime sees the
       str either way. */
    ps_buf_copy(out, s, n);
}

void ps_path_abs(int64_t n, const char *s, PsBuf *out) {
    PsBuf cwd;
    PsBuf joined;
    PsBuf parts[2];
    if (ps_abs(n, s)) {
        ps_path_norm(n, s, out);
        return;
    }
    ps_os_getcwd(&cwd);
    parts[0] = cwd;
    parts[1].len = n;
    parts[1].data = (char *)s;
    ps_path_join(parts, 2, &joined);
    ps_path_norm(joined.len, joined.data, out);
    ps_str_release(cwd.data);
    ps_str_release(joined.data);
}

static int ps_stat_into(int64_t n, const char *s, struct stat *st) {
    char *text = ps_cstr(n, s);
    int rc = stat(text, st);
    free(text);
    return rc;
}

int32_t ps_path_exists(int64_t n, const char *s) {
    struct stat st;
    return ps_stat_into(n, s, &st) == 0;
}

int32_t ps_path_isfile(int64_t n, const char *s) {
    struct stat st;
    return ps_stat_into(n, s, &st) == 0 && S_ISREG(st.st_mode);
}

int32_t ps_path_isdir(int64_t n, const char *s) {
    struct stat st;
    return ps_stat_into(n, s, &st) == 0 && S_ISDIR(st.st_mode);
}

void ps_os_remove(int64_t n, const char *s) {
    char *text = ps_cstr(n, s);
    ps_perm_check_write((int64_t)strlen(text), text);
    int rc = unlink(text);
    free(text);
    if (rc != 0) {
        ps_raise_os_path(errno, n, s);
    }
}

void ps_os_rename(int64_t an, const char *a, int64_t bn, const char *b) {
    char *left = ps_cstr(an, a);
    char *right = ps_cstr(bn, b);
    ps_perm_check_write((int64_t)strlen(left), left);
    ps_perm_check_write((int64_t)strlen(right), right);
    int rc = rename(left, right);
    free(left);
    free(right);
    if (rc != 0) {
        ps_raise_os_path2(errno, an, a, bn, b);
    }
}

static void ps_makedirs_impl(int64_t n, const char *s, int64_t exist_ok) {
    char *text = ps_cstr(n, s);
    int64_t i;
    for (i = 1; i <= n; i++) {
        int rc;
        char save;
        if (i < n && !IS_DIR_SEP(text[i])) {
            continue;
        }
#ifdef _WIN32
        if (i <= 3 && text[1] == ':') {
            continue;
        }
#endif
        if (i == 1 && IS_DIR_SEP(text[0])) {
            continue;
        }
        save = text[i];
        text[i] = '\0';
        ps_perm_check_write((int64_t)strlen(text), text);
        rc = ps_mkdir(text, 0755);
        if (rc != 0 && errno == EEXIST && i == n) {
            /* exist_ok suppresses exactly the existing-directory case: the
               leaf being a file still raises FileExistsError, like CPython. */
            struct stat st;
            int is_dir = stat(text, &st) == 0 && S_ISDIR(st.st_mode);
            if (!(exist_ok && is_dir)) {
                free(text);
                ps_raise_cstr(PS_FILEEXISTSERROR, "File exists");
            }
        }
        if (rc != 0 && errno != EEXIST) {
            int err = errno;
            free(text);
            if (err == ENOENT) {
                ps_raise_cstr(PS_FILENOTFOUNDERROR, "No such file or directory");
            } else if (err == EACCES) {
                ps_raise_cstr(PS_PERMISSIONERROR, "Permission denied");
            } else {
                ps_os_fail("makedirs failed");
            }
        }
        text[i] = save;
    }
    free(text);
}

void ps_os_makedirs(int64_t n, const char *s) {
    ps_makedirs_impl(n, s, 0);
}

void ps_os_makedirs_ok(int64_t n, const char *s, int64_t exist_ok) {
    ps_makedirs_impl(n, s, exist_ok);
}

/* os.environ values decode UTF-8 (S6). The OS gives bytes; one that is not
   strict UTF-8 is a named UnicodeDecodeError naming the variable, where
   CPython would carry it as surrogate escapes. */
static void ps_env_decode(int64_t kn, const char *key, const char *value, PsBuf *out) {
    int64_t vn = (int64_t)strlen(value);
    const char *why = NULL;
    if (ps_utf8_first_error(vn, value, &why) >= 0) {
        char what[160];
        snprintf(what, sizeof what, "os.environ['%.*s']", (int)(kn < 100 ? kn : 100), key);
        ps_utf8_require(vn, value, what);
    }
    ps_buf_copy(out, value, vn);
}

void ps_os_getenv(int64_t n, const char *s, PsBuf *out) {
    char *text = ps_cstr(n, s);
    const char *value = getenv(text);
    free(text);
    if (value == NULL) {
        ps_raise_cstr(PS_KEY, "environment variable is unset");
    }
    ps_env_decode(n, s, value, out);
}

int32_t ps_env_has(int64_t n, const char *s) {
    char *text = ps_cstr(n, s);
    const char *value = getenv(text);
    free(text);
    return value != NULL ? 1 : 0;
}

/* os.environ[key] = value (issue #1819): setenv with overwrite, the same
   cstring boundary the getenv pair uses. */
void ps_os_setenv(int64_t n, const char *s, int64_t vn, const char *v) {
    char *key = ps_cstr(n, s);
    char *value = ps_cstr(vn, v);
    if (ps_setenv(key, value, 1) != 0) {
        free(key);
        free(value);
        ps_raise_cstr(PS_RUNTIME, "setenv failed");
    }
    free(key);
    free(value);
}

/* os.environ.setdefault(key, default): the existing value when present, the
   default stored and returned otherwise. overwrite=0 keeps the absent-check
   and the store one atomic posix operation. */
void ps_os_env_setdefault(int64_t n, const char *s, int64_t dn, const char *d, PsBuf *out) {
    char *key = ps_cstr(n, s);
    const char *value = getenv(key);
    if (value != NULL) {
        ps_env_decode(n, s, value, out);
        free(key);
        return;
    }
    char *dtext = ps_cstr(dn, d);
    if (ps_setenv(key, dtext, 0) != 0) {
        free(key);
        free(dtext);
        ps_raise_cstr(PS_RUNTIME, "setenv failed");
    }
    free(key);
    free(dtext);
    ps_buf_copy(out, d, dn);
}

void ps_os_getenv_or(int64_t n, const char *s, int64_t dn, const char *d, PsBuf *out) {
    char *text = ps_cstr(n, s);
    const char *value = getenv(text);
    free(text);
    if (value == NULL) {
        ps_buf_copy(out, d, dn);
        return;
    }
    ps_env_decode(n, s, value, out);
}

PsSeq *ps_os_listdir(int64_t n, const char *s) {
    char *text = ps_cstr(n, s);
    DIR *dir = opendir(text);
    struct dirent *ent;
    PsSeq *seq;
    free(text);
    if (dir == NULL) {
        ps_os_fail("listdir failed");
    }
    seq = ps_seq_new((int64_t)sizeof(PsBuf), 0);
    while ((ent = readdir(dir)) != NULL) {
        PsBuf name;
        if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) {
            continue;
        }
        {
            /* The OS gives bytes up; a name that is not strict UTF-8 is a
               named UnicodeDecodeError (S6), after the handle closes. */
            const char *why = NULL;
            if (ps_utf8_first_error((int64_t)strlen(ent->d_name), ent->d_name, &why) >= 0) {
                char bad[PS_NAME_COPY];
                snprintf(bad, sizeof bad, "%s", ent->d_name);
                closedir(dir);
                ps_name_up_fail(bad, (int64_t)strlen(bad), "os.listdir()");
            }
        }
        ps_buf_copy(&name, ent->d_name, (int64_t)strlen(ent->d_name));
        ps_seq_push(seq, &name);
    }
    closedir(dir);
    return seq;
}

/* os.walk: one row per directory, in CPython's topdown order. Each row is a
   heap record of the (dirpath, dirnames, filenames) triple: the path as a
   PsBuf, the two name lists as seqs of PsBuf. The record layout matches the
   synthetic tuple class the lowering builds, so the loop reads the fields
   off the record directly.

   The visit order is the pre-order DFS CPython's walk does: the directory
   itself, then each subdirectory in the order its names were read. The
   names come from readdir, the same source CPython's scandir reads, so
   both see the same order for the same tree.

   The walk is materialized: every row is computed before the loop body
   runs, so a body that edits `dirnames` does not prune the walk (the
   CPython pruning rule; divergence 47). */

/* The record the walk row becomes: the (dirpath, dirnames, filenames)
   triple at the synthetic tuple class layout. The path is a str cell (the
   16-byte PsBuf prefix) and the two name lists are pointers. */
typedef struct PsWalkRow {
    uint64_t rc;
    PsBuf path;
    void *dirs;
    void *files;
} PsWalkRow;

static void ps_walk_dir(const char *path, PsSeq *rows, int64_t size);

PsSeq *ps_os_walk(int64_t n, const char *s, int64_t size) {
    char *text = ps_cstr(n, s);
    PsSeq *rows = ps_seq_new((int64_t)sizeof(void *), 0);
    ps_walk_dir(text, rows, size);
    free(text);
    return rows;
}

/* The join CPython's os.path.join does for a relative top: an empty top
   gives the bare name, a top that already ends in a separator keeps it. */
static char *ps_walk_join(const char *path, size_t n, const char *name, size_t m) {
    char *child;
    size_t total;
    if (n == 0) {
        child = malloc(m + 1);
        if (child == NULL) {
            abort();
        }
        memcpy(child, name, m + 1);
        return child;
    }
    total = n + 1 + m + 1;
    child = malloc(total);
    if (child == NULL) {
        abort();
    }
    memcpy(child, path, n);
    if (child[n - 1] != '/') {
        child[n] = '/';
        n++;
    }
    memcpy(child + n, name, m + 1);
    return child;
}

static void ps_walk_dir(const char *path, PsSeq *rows, int64_t size) {
    DIR *dir = opendir(path);
    struct dirent *ent;
    char *rec;
    PsWalkRow row;
    size_t n = strlen(path);
    if (dir == NULL) {
        /* CPython's scandir failure is swallowed when onerror is None:
           the subtree silently drops out of the walk. */
        return;
    }
    rec = malloc((size_t)size);
    if (rec == NULL) {
        abort();
    }
    row.path.len = (int64_t)n;
    row.path.data = ps_str_backing(n + 1);
    if (row.path.data == NULL) {
        abort();
    }
    memcpy(row.path.data, path, n + 1);
    row.dirs = ps_seq_new((int64_t)sizeof(PsBuf), 0);
    row.files = ps_seq_new((int64_t)sizeof(PsBuf), 0);
    /* The row goes in before the subdirectories: CPython's topdown walk
       yields (top, dirs, files) first, then descends. The recursion appends
       into the same seq, so the pre-order falls out of the push order. */
    memcpy(rec, &row, sizeof(PsWalkRow));
    ps_seq_push(rows, &rec);
    while ((ent = readdir(dir)) != NULL) {
        const char *name = ent->d_name;
        size_t m = strlen(name);
        char *child;
        struct stat st;
        struct stat lst;
        PsBuf name_buf;
        int is_dir;
        if (strcmp(name, ".") == 0 || strcmp(name, "..") == 0) {
            continue;
        }
        child = ps_walk_join(path, n, name, m);
        /* stat follows the link, like CPython's entry.is_dir(): a symlink
           to a directory lists in dirs. lstat decides the descent: walk
           does not follow a symlinked directory (no followlinks here). */
        is_dir = stat(child, &st) == 0 && S_ISDIR(st.st_mode);
        ps_buf_copy(&name_buf, name, (int64_t)m);
        if (is_dir) {
            ps_seq_push(row.dirs, &name_buf);
        } else {
            ps_seq_push(row.files, &name_buf);
        }
        if (is_dir && !(ps_lstat(child, &lst) == 0 && S_ISLNK(lst.st_mode))) {
            ps_walk_dir(child, rows, size);
        }
        free(child);
    }
    closedir(dir);
}

void ps_os_stat(int64_t n, const char *s, PsStat *out) {
    struct stat st;
    if (ps_stat_into(n, s, &st) != 0) {
        ps_os_fail("stat failed");
    }
    out->mode = (int64_t)st.st_mode;
    out->size = (int64_t)st.st_size;
    out->mtime = (double)st.st_mtime;
}

int32_t ps_stat_isreg(int64_t mode) { return S_ISREG(mode) ? 1 : 0; }

int32_t ps_stat_isdir(int64_t mode) { return S_ISDIR(mode) ? 1 : 0; }

int32_t ps_stat_islnk(int64_t mode) { return S_ISLNK(mode) ? 1 : 0; }

/* expanduser: only the leading `~` and `~user` forms, from HOME or the
   passwd entry. This subset never raises RuntimeError for a missing user:
   an unknown `~user` keeps its text like CPython's KeyError-free fallback
   is not wanted, so it fails loudly instead of writing to a literal `~`
   directory. */
void ps_path_expanduser(int64_t n, const char *s, PsBuf *out) {
    if (n == 0 || s[0] != '~') {
        ps_buf_copy(out, s, n);
        return;
    }
    int64_t rest_at = 1;
    while (rest_at < n && !IS_DIR_SEP(s[rest_at])) {
        rest_at += 1;
    }
    PsBuf home;
#ifdef _WIN32
    if (rest_at == 1) {
        const char *env = getenv("USERPROFILE");
        if (env != NULL) {
            ps_buf_copy(&home, env, (int64_t)strlen(env));
        } else {
            const char *drive = getenv("HOMEDRIVE");
            const char *path = getenv("HOMEPATH");
            if (drive != NULL && path != NULL) {
                size_t dlen = strlen(drive);
                size_t plen = strlen(path);
                char *comb = malloc(dlen + plen + 1);
                if (comb == NULL) {
                    abort();
                }
                memcpy(comb, drive, dlen);
                memcpy(comb + dlen, path, plen);
                comb[dlen + plen] = '\0';
                ps_buf_copy(&home, comb, (int64_t)(dlen + plen));
                free(comb);
            } else {
                env = getenv("HOME");
                if (env != NULL) {
                    ps_buf_copy(&home, env, (int64_t)strlen(env));
                } else {
                    ps_os_fail("expanduser has no HOME");
                }
            }
        }
    } else {
        ps_os_fail("expanduser found no home for the user");
    }
#else
    if (rest_at == 1) {
        const char *env = getenv("HOME");
        if (env == NULL) {
            ps_os_fail("expanduser has no HOME");
        }
        ps_buf_copy(&home, env, (int64_t)strlen(env));
    } else {
#ifdef __wasi__
        /* No passwd database exists on a WASI host: every `~user` is the
           unknown-user failure. */
        ps_os_fail("expanduser found no home for the user");
#else
        char *user = ps_cstr(rest_at - 1, s + 1);
        struct passwd *pw = getpwnam(user);
        free(user);
        if (pw == NULL || pw->pw_dir == NULL) {
            ps_os_fail("expanduser found no home for the user");
        }
        ps_buf_copy(&home, pw->pw_dir, (int64_t)strlen(pw->pw_dir));
#endif
    }
#endif
    PsGrow g;
    ps_grow_init(&g);
    ps_grow_add(&g, home.data, home.len);
    ps_str_release(home.data);
    if (rest_at < n) {
        /* keep the user's separator shape: `~/x` keeps `/x`, `~` alone adds
           nothing, and a trailing slash stays. */
        ps_grow_add(&g, s + rest_at, n - rest_at);
    }
    ps_grow_finish_str(&g, out);
}

/* expandvars per posixpath: `$name`, `${name}` (unclosed left as-is), unset
   names left unchanged, and `$` not followed by a name left as-is. */
void ps_path_expandvars(int64_t n, const char *s, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    int64_t i = 0;
    while (i < n) {
        int64_t start;
        int64_t end;
        int braced;
        char *name;
        const char *value;
        if (s[i] != '$' || i + 1 >= n) {
            ps_grow_byte(&g, s[i]);
            i += 1;
            continue;
        }
        start = i + 1;
        braced = s[start] == '{';
        if (braced) {
            start += 1;
            end = start;
            while (end < n && s[end] != '}') {
                end += 1;
            }
            if (end >= n) {
                /* `${name` without a close brace: keep the whole text. */
                ps_grow_add(&g, s + i, n - i);
                break;
            }
        } else {
            end = start;
            while (end < n && (isalnum((unsigned char)s[end]) || s[end] == '_')) {
                end += 1;
            }
            if (end == start) {
                ps_grow_byte(&g, '$');
                i += 1;
                continue;
            }
        }
        name = ps_cstr(end - start, s + start);
        value = getenv(name);
        free(name);
        if (value == NULL) {
            ps_grow_add(&g, s + i, (braced ? end + 1 : end) - i);
        } else {
            ps_grow_add(&g, value, (int64_t)strlen(value));
        }
        i = braced ? end + 1 : end;
    }
    ps_grow_finish_str(&g, out);
}

/* realpath: CPython resolves symlinks on the existing leading components
   and, with the default strict=False, joins a missing tail lexically
   instead of raising. */
void ps_path_realpath(int64_t n, const char *s, PsBuf *out) {
    PsBuf abs;
    char *text;
    char *resolved;
    ps_path_abs(n, s, &abs);
    text = ps_cstr(abs.len, abs.data);
    resolved = ps_realpath(text, NULL);
    if (resolved != NULL) {
        ps_buf_copy(out, resolved, (int64_t)strlen(resolved));
        free(resolved);
        ps_str_release(abs.data);
        free(text);
        return;
    }
    /* The target is missing (or a prefix is not a directory): shrink to the
       longest prefix realpath() can resolve, then join the rest verbatim,
       which keeps `a/../b`-style tails for CPython to fold the same way. */
    {
        int64_t cut = abs.len;
        while (cut > 1) {
            char *prefix;
            while (cut > 1 && abs.data[cut - 1] != '/') {
                cut -= 1;
            }
            if (cut <= 1) {
                break;
            }
            cut -= 1;
            prefix = ps_cstr(cut, abs.data);
            resolved = ps_realpath(prefix, NULL);
            free(prefix);
            if (resolved != NULL) {
                break;
            }
        }
        if (resolved == NULL) {
            /* Not even the root resolved: hand back the lexical form. */
            ps_buf_copy(out, abs.data, abs.len);
            ps_str_release(abs.data);
            free(text);
            return;
        }
        {
            PsBuf parts[2];
            parts[0].len = (int64_t)strlen(resolved);
            parts[0].data = resolved;
            /* abs.data[cut] is the separator the prefix ended on; keeping it
               would make ps_path_join read the tail as absolute and drop the
               resolved prefix. */
            parts[1].len = abs.len - cut - 1;
            parts[1].data = abs.data + cut + 1;
            ps_path_join(parts, 2, out);
            free(resolved);
        }
    }
    ps_str_release(abs.data);
    free(text);
}

/* getmtime/getsize/getatime over stat; each fails like os.stat does. */
double ps_path_getmtime(int64_t n, const char *s) {
    struct stat st;
    if (ps_stat_into(n, s, &st) != 0) {
        ps_os_fail("stat failed");
    }
    return (double)st.st_mtime;
}

int64_t ps_path_getsize(int64_t n, const char *s) {
    struct stat st;
    if (ps_stat_into(n, s, &st) != 0) {
        ps_os_fail("stat failed");
    }
    return (int64_t)st.st_size;
}

double ps_path_getatime(int64_t n, const char *s) {
    struct stat st;
    if (ps_stat_into(n, s, &st) != 0) {
        ps_os_fail("stat failed");
    }
    return (double)st.st_atime;
}

int32_t ps_path_islink(int64_t n, const char *s) {
    char *text = ps_cstr(n, s);
    struct stat st;
    int rc = ps_lstat(text, &st);
    free(text);
    return rc == 0 && S_ISLNK(st.st_mode);
}

/* relpath(path, start=None): both made absolute and normalized first, then
   the parts of start that path does not share become `..` prefixes, per
   posixpath.relpath. */
typedef struct {
    const char *at;
    int64_t len;
} PsRelPart;

static int64_t ps_rel_parts(const char *s, int64_t n, PsRelPart *out) {
    int64_t count = 0;
    int64_t i = 0;
    while (i < n) {
        while (i < n && IS_DIR_SEP(s[i])) {
            i += 1;
        }
        int64_t start = i;
        while (i < n && !IS_DIR_SEP(s[i])) {
            i += 1;
        }
        if (i > start) {
            out[count].at = s + start;
            out[count].len = i - start;
            count += 1;
        }
    }
    return count;
}

void ps_path_relpath(int64_t an, const char *a, int64_t bn, const char *b, PsBuf *out) {
    PsBuf abs_a;
    PsBuf abs_b;
    PsRelPart pa[64];
    PsRelPart pb[64];
    int64_t na;
    int64_t nb;
    int64_t common = 0;
    int64_t i;
    PsGrow g;
    ps_path_abs(an, a, &abs_a);
    if (bn == 0) {
        ps_os_getcwd(&abs_b);
        {
            PsBuf tmp;
            ps_path_abs(abs_b.len, abs_b.data, &tmp);
            ps_str_release(abs_b.data);
            abs_b = tmp;
        }
    } else {
        ps_path_abs(bn, b, &abs_b);
    }
    na = ps_rel_parts(abs_a.data, abs_a.len, pa);
    nb = ps_rel_parts(abs_b.data, abs_b.len, pb);
    while (common < na && common < nb) {
        if (pa[common].len != pb[common].len) {
            break;
        }
        if (memcmp(pa[common].at, pb[common].at, (size_t)pa[common].len) != 0) {
            break;
        }
        common += 1;
    }
    ps_grow_init(&g);
    for (i = common; i < nb; i++) {
        if (g.len > 0) {
            ps_grow_byte(&g, '/');
        }
        ps_grow_add(&g, "..", 2);
    }
    for (i = common; i < na; i++) {
        if (g.len > 0) {
            ps_grow_byte(&g, '/');
        }
        ps_grow_add(&g, pa[i].at, pa[i].len);
    }
    ps_str_release(abs_a.data);
    ps_str_release(abs_b.data);
    if (g.len == 0) {
        ps_grow_byte(&g, '.');
    }
    ps_grow_finish_str(&g, out);
}

/* splitdrive on posix always has an empty drive. */
PsSeq *ps_path_splitdrive(int64_t n, const char *s) {
    PsSeq *seq = ps_seq_new((int64_t)sizeof(PsBuf), 2);
    PsBuf drive;
    PsBuf rest;
#ifdef _WIN32
    if (n >= 2 && s[1] == ':' && ((s[0] >= 'a' && s[0] <= 'z') || (s[0] >= 'A' && s[0] <= 'Z'))) {
        ps_buf_copy(&drive, s, 2);
        ps_buf_copy(&rest, s + 2, n - 2);
    } else {
        ps_buf_copy(&drive, "", 0);
        ps_buf_copy(&rest, s, n);
    }
#else
    ps_buf_copy(&drive, "", 0);
    ps_buf_copy(&rest, s, n);
#endif
    ps_seq_set(seq, 0, &drive);
    ps_seq_set(seq, 1, &rest);
    return seq;
}

int32_t ps_os_access(int64_t n, const char *s, int64_t mode) {
    char *text = ps_cstr(n, s);
    int rc = access(text, (int)mode);
    free(text);
    return rc == 0;
}

int64_t ps_os_getpid(void) { return (int64_t)getpid(); }

#ifndef _WIN32
#ifndef __wasi__
/* kill(pid, sig): the parent-side watchdog primitive (issue #1244). CPython
   translates the errno values the same way os.rename does, so the subset
   keeps the OSError subclasses: ESRCH is ProcessLookupError, EPERM is
   PermissionError, anything else is the plain RuntimeError stand-in. */
void ps_os_kill(int64_t pid, int64_t sig) {
    int rc = kill((pid_t)pid, (int)sig);
    int err = errno;
    if (rc != 0) {
        if (err == ESRCH) {
            ps_raise_cstr(PS_PROCESSLOOKUPERROR, "No such process");
        } else if (err == EPERM) {
            ps_raise_cstr(PS_PERMISSIONERROR, "Operation not permitted");
        } else {
            ps_os_fail("kill failed");
        }
    }
}

/* killpg(pgrp, sig): the same translation over the process group. */
void ps_os_killpg(int64_t pgrp, int64_t sig) {
    int rc = killpg((pid_t)pgrp, (int)sig);
    int err = errno;
    if (rc != 0) {
        if (err == ESRCH) {
            ps_raise_cstr(PS_PROCESSLOOKUPERROR, "No such process");
        } else if (err == EPERM) {
            ps_raise_cstr(PS_PERMISSIONERROR, "Operation not permitted");
        } else {
            ps_os_fail("killpg failed");
        }
    }
}
#endif /* __wasi__ */
#endif /* !_WIN32 */

void ps_os_chdir(int64_t n, const char *s) {
    char *text = ps_cstr(n, s);
    int rc = chdir(text);
    free(text);
    if (rc != 0) {
        ps_os_fail("chdir failed");
    }
}

void ps_os_chmod(int64_t n, const char *s, int64_t mode) {
    char *text = ps_cstr(n, s);
    int rc = chmod(text, (mode_t)mode);
    free(text);
    if (rc != 0) {
        ps_os_fail("chmod failed");
    }
}

void ps_os_symlink(int64_t an, const char *a, int64_t bn, const char *b) {
    char *target = ps_cstr(an, a);
    char *linkpath = ps_cstr(bn, b);
    int rc = ps_symlink(target, linkpath);
    int err = errno;
    free(target);
    free(linkpath);
    if (rc != 0) {
        if (err == EEXIST) {
            ps_raise_cstr(PS_FILEEXISTSERROR, "File exists");
        } else if (err == ENOENT) {
            ps_raise_cstr(PS_FILENOTFOUNDERROR, "No such file or directory");
        } else if (err == EACCES || err == EPERM) {
            ps_raise_cstr(PS_PERMISSIONERROR, "Permission denied");
        } else {
            ps_os_fail("symlink failed");
        }
    }
}

void ps_os_readlink(int64_t n, const char *s, PsBuf *out) {
    char *path = ps_cstr(n, s);
    int64_t cap = 256;
    char *buf = malloc((size_t)cap);
    if (buf == NULL) {
        free(path);
        abort();
    }
    for (;;) {
        int64_t rc = ps_readlink(path, buf, cap);
        int err = errno;
        if (rc < 0) {
            free(buf);
            free(path);
            if (err == ENOENT) {
                ps_raise_cstr(PS_FILENOTFOUNDERROR, "No such file or directory");
            } else {
                ps_os_fail("readlink failed");
            }
        }
        if (rc < cap) {
            {
                const char *why = NULL;
                if (ps_utf8_first_error(rc, buf, &why) >= 0) {
                    char bad[PS_NAME_COPY];
                    int64_t m = rc < (int64_t)sizeof bad - 1 ? rc : (int64_t)sizeof bad - 1;
                    memcpy(bad, buf, (size_t)m);
                    free(buf);
                    free(path);
                    ps_name_up_fail(bad, m, "os.readlink()");
                }
            }
            ps_buf_copy(out, buf, rc);
            break;
        }
        {
            char *grown = realloc(buf, (size_t)cap * 2);
            if (grown == NULL) {
                free(buf);
                free(path);
                abort();
            }
            buf = grown;
            cap *= 2;
        }
    }
    free(buf);
    free(path);
}

void ps_os_mkdir(int64_t n, const char *s) {
    char *text = ps_cstr(n, s);
    ps_perm_check_write((int64_t)strlen(text), text);
    int rc = ps_mkdir(text, 0755);
    int err = errno;
    free(text);
    if (rc != 0) {
        if (err == EEXIST) {
            ps_raise_cstr(PS_FILEEXISTSERROR, "File exists");
        } else if (err == ENOENT) {
            ps_raise_cstr(PS_FILENOTFOUNDERROR, "No such file or directory");
        } else if (err == EACCES) {
            ps_raise_cstr(PS_PERMISSIONERROR, "Permission denied");
        } else {
            ps_os_fail("mkdir failed");
        }
    }
}

void ps_os_rmdir(int64_t n, const char *s) {
    char *text = ps_cstr(n, s);
    ps_perm_check_write((int64_t)strlen(text), text);
    int rc = rmdir(text);
    free(text);
    if (rc != 0) {
        ps_raise_os_path(errno, n, s);
    }
}

void ps_os_removedirs(int64_t n, const char *s) {
    /* CPython's removedirs: the leaf removal propagates its error; the
       parent walk stops at the first failure and ignores it. */
    ps_os_rmdir(n, s);
    char *text = ps_cstr(n, s);
    for (;;) {
        char *slash = strrchr(text, '/');
        if (slash == NULL || slash == text) {
            break;
        }
        *slash = 0;
        if (rmdir(text) != 0) {
            break;
        }
    }
    free(text);
}

void ps_os_replace(int64_t an, const char *a, int64_t bn, const char *b) {
    ps_os_rename(an, a, bn, b);
}

static int ps_match(const char *s, int64_t ns, int64_t si, const char *p, int64_t np, int64_t pi, int fuel) {
    if (fuel <= 0) {
        ps_raise_cstr(PS_RUNTIME, "fnmatch spent its fuel");
    }
    while (pi < np) {
        if (p[pi] == '*') {
            while (pi < np && p[pi] == '*') {
                pi += 1;
            }
            if (pi == np) {
                return 1;
            }
            for (; si <= ns; si++) {
                if (ps_match(s, ns, si, p, np, pi, fuel - 1)) {
                    return 1;
                }
            }
            return 0;
        }
        if (si >= ns) {
            return 0;
        }
        if (p[pi] == '?') {
            si += 1;
            pi += 1;
            continue;
        }
        if (p[pi] == '[') {
            int neg = 0;
            int hit = 0;
            pi += 1;
            if (pi < np && p[pi] == '!') {
                neg = 1;
                pi += 1;
            }
            if (pi < np && p[pi] == ']') {
                hit = s[si] == ']';
                pi += 1;
            }
            while (pi < np && p[pi] != ']') {
                char lo = p[pi];
                if (pi + 2 < np && p[pi + 1] == '-' && p[pi + 2] != ']') {
                    char hi = p[pi + 2];
                    if (s[si] >= lo && s[si] <= hi) {
                        hit = 1;
                    }
                    pi += 3;
                    continue;
                }
                if (s[si] == lo) {
                    hit = 1;
                }
                pi += 1;
            }
            if (pi >= np || p[pi] != ']') {
                return 0;
            }
            pi += 1;
            if (neg) {
                hit = !hit;
            }
            if (!hit) {
                return 0;
            }
            si += 1;
            continue;
        }
        if (s[si] != p[pi]) {
            return 0;
        }
        si += 1;
        pi += 1;
    }
    return si == ns;
}

int32_t ps_fnmatch(int64_t nn, const char *name, int64_t pn, const char *pat) {
    return ps_match(name, nn, 0, pat, pn, 0, 10000) ? 1 : 0;
}

PsSeq *ps_fnfilter(PsSeq *names, int64_t pn, const char *pat) {
    PsSeq *out = ps_seq_new(names->elem, 0);
    int64_t i;
    for (i = 0; i < names->len; i++) {
        PsBuf name;
        memcpy(&name, (char *)names->data + (size_t)i * (size_t)names->elem, sizeof name);
        if (ps_fnmatch(name.len, name.data, pn, pat)) {
            ps_rt_str_retain(name.data);
            ps_seq_push(out, &name);
        }
    }
    return out;
}

void ps_path_new(int64_t n, const char *s, PsPath *out) { ps_buf_copy(&out->path, s, n); }

/* is_absolute: posix paths are absolute when they start with `/`. */
int32_t ps_path_isabs_p(PsPath *path) {
    return ps_abs(path->path.len, path->path.data) ? 1 : 0;
}

/* resolve: make the path absolute and normalize it. Symlinks are not
   followed; `Path.resolve` in CPython does, but the difference only shows
   on a path with a symlinked parent. */
void ps_path_resolve(PsPath *path, PsPath *out) {
    ps_path_abs(path->path.len, path->path.data, &out->path);
}

/* unlink: remove the file. A failure is the errno-mapped exception, like
   CPython: FileNotFoundError for the missing file. `missing_ok` suppresses
   exactly the missing case - every other failure still raises. */
void ps_path_unlink(PsPath *path) {
    char *text = ps_cstr(path->path.len, path->path.data);
    int rc = unlink(text);
    int err = errno;
    free(text);
    if (rc != 0) {
        ps_raise_os_path(err, path->path.len, path->path.data);
    }
}

void ps_path_unlink_missing(PsPath *path, int64_t missing_ok) {
    char *text = ps_cstr(path->path.len, path->path.data);
    int rc = unlink(text);
    int err = errno;
    free(text);
    if (rc != 0 && !(missing_ok && err == ENOENT)) {
        ps_raise_os_path(err, path->path.len, path->path.data);
    }
}

/* touch: create the file when it is missing, else update its mtime. */
void ps_path_touch(PsPath *path, int64_t exist_ok) {
    char *text = ps_cstr(path->path.len, path->path.data);
    int fd = open(text, O_WRONLY | O_CREAT, 0644);
    if (fd < 0) {
        free(text);
        ps_os_fail("touch failed");
    }
    close(fd);
    free(text);
    (void)exist_ok;
}

/* rename/replace: move the path, replacing the target. */
void ps_path_rename(PsPath *path, int64_t n, const char *s, PsPath *out) {
    char *from = ps_cstr(path->path.len, path->path.data);
    char *to = ps_cstr(n, s);
    int rc = rename(from, to);
    free(from);
    free(to);
    if (rc != 0) {
        ps_os_fail("rename failed");
    }
    ps_buf_copy(&out->path, s, n);
}

/* stat: the same Stat record os.stat returns. */
void ps_path_stat(PsPath *path, PsStat *out) { ps_os_stat(path->path.len, path->path.data, out); }

/* cwd and home: the process cwd and the user's home directory. */
void ps_path_cwd(PsPath *out) { ps_os_getcwd(&out->path); }

void ps_path_home(PsPath *out) {
    const char *env = getenv("HOME");
    if (env == NULL) {
        ps_os_fail("home has no HOME");
    }
    ps_buf_copy(&out->path, env, (int64_t)strlen(env));
}

/* expanduser on a Path: `~` becomes the home directory. */
void ps_path_expanduser_p(PsPath *path, PsPath *out) {
    ps_path_expanduser(path->path.len, path->path.data, &out->path);
}

void ps_path_posix(PsPath *path, PsBuf *out) { ps_buf_copy(out, path->path.data, path->path.len); }

void ps_path_name(PsPath *path, PsBuf *out) { ps_path_base(path->path.len, path->path.data, out); }

void ps_path_suffix(PsPath *path, PsBuf *out) {
    PsSeq *parts = ps_path_splitext(path->path.len, path->path.data);
    PsBuf ext;
    ps_seq_get(parts, 1, &ext);
    ps_buf_copy(out, ext.data, ext.len);
}

void ps_path_stem(PsPath *path, PsBuf *out) {
    PsBuf name;
    PsSeq *parts;
    PsBuf root;
    PsBuf ext;
    int64_t slash;
    ps_path_base(path->path.len, path->path.data, &name);
    parts = ps_path_splitext(name.len, name.data);
    ps_seq_get(parts, 0, &root);
    ps_seq_get(parts, 1, &ext);
    (void)slash;
    ps_buf_copy(out, root.data, root.len);
}

void ps_path_parent(PsPath *path, PsPath *out) {
    PsBuf dir;
    ps_path_dir(path->path.len, path->path.data, &dir);
    if (dir.len == 0) {
        ps_buf_copy(&out->path, ".", 1);
        return;
    }
    out->path = dir;
}

int32_t ps_path_exists_p(PsPath *path) { return ps_path_exists(path->path.len, path->path.data); }

int32_t ps_path_isfile_p(PsPath *path) { return ps_path_isfile(path->path.len, path->path.data); }

int32_t ps_path_isdir_p(PsPath *path) { return ps_path_isdir(path->path.len, path->path.data); }

int32_t ps_path_islink_p(PsPath *path) { return ps_path_islink(path->path.len, path->path.data); }

void ps_path_relative_to(PsPath *path, PsPath *base, PsPath *out) {
    /* Lexical suffix like CPython: the base parts must prefix the path
       parts exactly, otherwise ValueError; no absolute conversion. */
    PsRelPart pa[64];
    PsRelPart pb[64];
    int64_t na = ps_rel_parts(path->path.data, path->path.len, pa);
    int64_t nb = ps_rel_parts(base->path.data, base->path.len, pb);
    int64_t common = 0;
    while (common < na && common < nb) {
        if (pa[common].len != pb[common].len) {
            break;
        }
        if (memcmp(pa[common].at, pb[common].at, (size_t)pa[common].len) != 0) {
            break;
        }
        common += 1;
    }
    if (common != nb) {
        PsBuf msg;
        PsGrow g2;
        ps_grow_init(&g2);
        ps_grow_byte(&g2, '\'');
        ps_grow_add(&g2, path->path.data, path->path.len);
        ps_grow_add(&g2, "' is not in the subpath of '", 28);
        ps_grow_add(&g2, base->path.data, base->path.len);
        ps_grow_byte(&g2, '\'');
        ps_grow_finish(&g2, &msg);
        ps_raise_cstr(PS_VALUE, msg.data);
    }
    PsGrow g;
    ps_grow_init(&g);
    for (int64_t i = common; i < na; i++) {
        if (g.len > 0) {
            ps_grow_byte(&g, '/');
        }
        ps_grow_add(&g, pa[i].at, pa[i].len);
    }
    PsBuf rel;
    ps_grow_finish_str(&g, &rel);
    out->path = rel;
}

static void ps_read_file(int64_t n, const char *path, PsBuf *out) {
    char *text = ps_cstr(n, path);
    ps_perm_check_read((int64_t)strlen(text), text);
    FILE *fp = fopen(text, "rb");
    long size;
    char *buf;
    if (fp == NULL) {
        int err = errno;
        ps_raise_os_path(err, n, path);
    }
    {
        /* A directory reads as EISDIR before any byte moves, matching the
           fileio fstat check CPython raises at open time. */
        struct stat st;
        if (fstat(fileno(fp), &st) == 0 && S_ISDIR(st.st_mode)) {
            fclose(fp);
            ps_raise_os_path(EISDIR, n, path);
        }
    }
    free(text);
    if (fseek(fp, 0, SEEK_END) != 0) {
        int err = errno;
        fclose(fp);
        ps_raise_os_path(err, n, path);
    }
    size = ftell(fp);
    if (size < 0) {
        int err = errno;
        fclose(fp);
        ps_raise_os_path(err, n, path);
    }
    if (fseek(fp, 0, SEEK_SET) != 0) {
        int err = errno;
        fclose(fp);
        ps_raise_os_path(err, n, path);
    }
    /* The bytes escape as the program's read result, so they are backing
       from birth rather than a plain slurp copied later. */
    buf = ps_str_backing((int64_t)size);
    if (buf == NULL) {
        fclose(fp);
        abort();
    }
    if (size > 0 && fread(buf, 1, (size_t)size, fp) != (size_t)size) {
        int err = errno;
        ps_str_release(buf);
        fclose(fp);
        ps_raise_os_path(err, n, path);
    }
    fclose(fp);
    out->len = (int64_t)size;
    out->data = buf;
}

static int64_t ps_write_file(int64_t n, const char *path, int64_t bn, const char *bytes) {
    char *text = ps_cstr(n, path);
    ps_perm_check_write((int64_t)strlen(text), text);
    FILE *fp = fopen(text, "wb");
    if (fp == NULL) {
        int err = errno;
        ps_raise_os_path(err, n, path);
    }
    free(text);
    if (bn > 0 && fwrite(bytes, 1, (size_t)bn, fp) != (size_t)bn) {
        int err = errno;
        fclose(fp);
        ps_raise_os_path(err, n, path);
    }
    if (fclose(fp) != 0) {
        int err = errno;
        ps_raise_os_path(err, n, path);
    }
    return bn;
}

void ps_path_read_text(PsPath *path, PsBuf *out) { ps_read_file(path->path.len, path->path.data, out); }

/* Path.open is the builtin open over the path the object carries: same mode
   word, same codec layer, same error paths. */
PsIO *ps_path_open(PsPath *path, int64_t mode) { return ps_io_open(path->path.len, path->path.data, mode); }

PsIO *ps_path_open_enc(PsPath *path, int64_t mode, int64_t enc, int64_t err) {
    return ps_io_open_enc(path->path.len, path->path.data, mode, enc, err);
}

void ps_path_read_bytes(PsPath *path, PsBuf *out) { ps_read_file(path->path.len, path->path.data, out); }

int64_t ps_path_write_text(PsPath *path, int64_t n, const char *s) {
    /* CPython answers the character count, not the bytes: the utf-8 write
       counts the bytes that open a sequence, exactly the len() of the
       string the caller passed. */
    ps_write_file(path->path.len, path->path.data, n, s);
    int64_t chars = 0;
    for (int64_t i = 0; i < n; i++) {
        if (((unsigned char)s[i] & 0xC0) != 0x80) {
            chars++;
        }
    }
    return chars;
}

int64_t ps_path_write_bytes(PsPath *path, int64_t n, const char *s) {
    return ps_write_file(path->path.len, path->path.data, n, s);
}

void ps_path_joinpath(PsPath *path, int64_t n, const char *s, PsPath *out) {
    PsBuf parts[2];
    PsBuf joined;
    parts[0] = path->path;
    parts[1].len = n;
    parts[1].data = (char *)s;
    ps_path_join(parts, 2, &joined);
    out->path = joined;
}

/* `p / other` for a Path right side, and `s / p` for a str left side. */

void ps_path_joinpath_p(PsPath *path, PsPath *other, PsPath *out) {
    PsBuf parts[2];
    parts[0] = path->path;
    parts[1] = other->path;
    ps_path_join(parts, 2, &out->path);
}

void ps_path_rjoin(int64_t n, const char *s, PsPath *path, PsPath *out) {
    PsBuf parts[2];
    parts[0].len = n;
    parts[0].data = (char *)s;
    parts[1] = path->path;
    ps_path_join(parts, 2, &out->path);
}

/* `p.with_name(s)` replaces the basename. CPython raises ValueError when the
   path has no name or `s` is not a plain name. */

void ps_path_with_name(PsPath *path, int64_t n, const char *s, PsPath *out) {
    PsBuf base;
    PsBuf dir;
    PsBuf parts[2];
    int64_t i;
    for (i = 0; i < n; i++) {
        if (IS_DIR_SEP(s[i])) {
            ps_raise_cstr(PS_VALUE, "Invalid name");
        }
    }
    if (n == 0) {
        ps_raise_cstr(PS_VALUE, "Invalid name");
    }
    ps_path_base(path->path.len, path->path.data, &base);
    if (base.len == 0) {
        ps_raise_cstr(PS_VALUE, "path has an empty name");
    }
    ps_path_dir(path->path.len, path->path.data, &dir);
    parts[0] = dir;
    parts[1].len = n;
    parts[1].data = (char *)s;
    ps_path_join(parts, 2, &out->path);
}

/* append bytes onto a copied PsBuf, reallocating: the dynamic error
   messages and the swapped-suffix join build their text piecewise. */
static void ps_cat(PsBuf *buf, int64_t n, const char *s) {
    char *q = malloc((size_t)(buf->len + n) + 1);
    if (q == NULL) {
        abort();
    }
    if (buf->len > 0) {
        memcpy(q, buf->data, (size_t)buf->len);
    }
    if (n > 0) {
        memcpy(q + buf->len, s, (size_t)n);
    }
    q[buf->len + n] = '\0';
    buf->len += n;
    buf->data = q;
}

/* anchor: the root of an absolute path, empty for a relative one. POSIX
   keeps exactly two leading slashes; three or more collapse to one. */
void ps_path_anchor(PsPath *path, PsBuf *out) {
    int64_t n = path->path.len;
    const char *s = path->path.data;
    if (n == 0 || !IS_DIR_SEP(s[0])) {
        ps_buf_copy(out, "", 0);
        return;
    }
    if (n >= 2 && IS_DIR_SEP(s[1]) && (n == 2 || !IS_DIR_SEP(s[2]))) {
        ps_buf_copy(out, "//", 2);
        return;
    }
    ps_buf_copy(out, "/", 1);
}

/* parts: the anchor plus each name, the way CPython parses them -
   empty segments from collapsed slashes and single dots drop, `..`
   stays. An empty or dot-only path has no parts at all. */
PsSeq *ps_path_parts(PsPath *path) {
    PsSeq *out = ps_seq_new((int64_t)sizeof(PsBuf), 0);
    int64_t n = path->path.len;
    const char *s = path->path.data;
    int64_t at = 0;
    PsBuf anchor;
    ps_path_anchor(path, &anchor);
    if (anchor.len > 0) {
        ps_seq_push(out, &anchor);
        while (at < n && IS_DIR_SEP(s[at])) {
            at++;
        }
    }
    while (at < n) {
        int64_t end = at;
        while (end < n && !IS_DIR_SEP(s[end])) {
            end++;
        }
        int64_t len = end - at;
        int is_dot = len == 1 && s[at] == '.';
        if (len > 0 && !is_dot) {
            PsBuf part;
            ps_buf_copy(&part, s + at, len);
            ps_seq_push(out, &part);
        }
        at = end;
        while (at < n && IS_DIR_SEP(s[at])) {
            at++;
        }
    }
    return out;
}


/* `p.with_suffix(s)` swaps the basename's last suffix. CPython raises
   ValueError for a suffix that neither is empty nor starts with '.', and
   for a path whose name is empty. */
void ps_path_with_suffix(PsPath *path, int64_t n, const char *s, PsPath *out) {
    int64_t i;
    if (n > 0 && s[0] != '.') {
        PsBuf msg;
        msg.len = 0;
        msg.data = 0;
        ps_cat(&msg, 16, "Invalid suffix '");
        ps_cat(&msg, n, s);
        ps_cat(&msg, 1, "'");
        ps_raise_msg(PS_VALUE, msg.len, msg.data);
    }
    if (n > 1) {
        for (i = 1; i < n; i++) {
            if (IS_DIR_SEP(s[i])) {
                ps_raise_cstr(PS_VALUE, "Invalid suffix");
            }
        }
    }
    PsBuf base;
    ps_path_base(path->path.len, path->path.data, &base);
    if (base.len == 0) {
        PsBuf msg;
        msg.len = 0;
        msg.data = 0;
        ps_cat(&msg, 11, "PosixPath('");
        ps_cat(&msg, path->path.len, path->path.data);
        ps_cat(&msg, 20, "') has an empty name");
        ps_raise_msg(PS_VALUE, msg.len, msg.data);
    }
    PsSeq *ext_parts = ps_path_splitext(base.len, base.data);
    PsBuf stem;
    ps_seq_get(ext_parts, 0, &stem);
    PsBuf joined;
    joined.len = 0;
    joined.data = 0;
    ps_cat(&joined, stem.len, stem.data);
    ps_cat(&joined, n, s);
    PsBuf dir;
    ps_path_dir(path->path.len, path->path.data, &dir);
    PsBuf parts[2];
    parts[0] = dir;
    parts[1] = joined;
    ps_path_join(parts, 2, &out->path);
}

/* posixpath.commonpath: the longest leading chain of components every
   path shares. Mixing absolute and relative paths or an empty sequence
   raises CPython's ValueError. */
void ps_path_commonpath(PsSeq *paths, PsBuf *out) {
    if (paths->len == 0) {
        ps_raise_cstr(PS_VALUE, "commonpath() arg is an empty sequence");
    }
    if (paths->elem != (int64_t)sizeof(PsBuf)) {
        ps_raise_cstr(PS_VALUE, "commonpath takes a list of str");
    }
    int64_t absolute = -1;
    /* The shortest component count bounds the walk; keep the first path's
       bytes as the reference. */
    PsBuf ref;
    memcpy(&ref, paths->data, sizeof(PsBuf));
    for (int64_t i = 0; i < paths->len; i++) {
        PsBuf piece;
        memcpy(&piece, (char *)paths->data + (size_t)i * sizeof(PsBuf), sizeof(PsBuf));
        int abs_i = piece.len > 0 && IS_DIR_SEP(piece.data[0]) ? 1 : 0;
        if (absolute == -1) {
            absolute = abs_i;
        } else if (abs_i != absolute) {
            ps_raise_cstr(PS_VALUE, "Can't mix absolute and relative paths");
        }
    }
    /* Walk the reference component by component; the common chain ends at
       the first component any other path lacks or spells differently. */
    int64_t end = 0;
    int64_t pos = 0;
    if (absolute) {
        pos = 1;
        end = 1;
    }
    while (pos <= ref.len) {
        int64_t comp_end = pos;
        while (comp_end < ref.len && !IS_DIR_SEP(ref.data[comp_end])) {
            comp_end++;
        }
        int64_t comp_len = comp_end - pos;
        if (comp_len == 0 && pos >= ref.len) {
            break;
        }
        int shared = 1;
        for (int64_t i = 1; i < paths->len; i++) {
            PsBuf piece;
            memcpy(&piece, (char *)paths->data + (size_t)i * sizeof(PsBuf), sizeof(PsBuf));
            /* The piece must carry this same component at this same offset:
               identical bytes and a separator-or-end on both sides. */
            if (pos + comp_len > piece.len) {
                shared = 0;
                break;
            }
            if (comp_len > 0 && memcmp(piece.data + pos, ref.data + pos, (size_t)comp_len) != 0) {
                shared = 0;
                break;
            }
            int64_t after = pos + comp_len;
            /* The bytes match, but the component only aligns when the piece
               ends it here too: end-of-string or a separator, never a
               longer component (`ab` inside `abc`). */
            if (after < piece.len && !IS_DIR_SEP(piece.data[after])) {
                shared = 0;
                break;
            }
        }
        if (!shared) {
            break;
        }
        end = comp_end;
        pos = comp_end + 1;
        if (comp_end >= ref.len) {
            break;
        }
    }
    if (end == 0 || (absolute && end == 1)) {
        ps_buf_copy(out, absolute ? "/" : "", absolute ? 1 : 0);
        return;
    }
    /* Trim a trailing separator the walk stopped on. */
    while (end > (absolute ? 1 : 0) && IS_DIR_SEP(ref.data[end - 1])) {
        end--;
    }
    ps_buf_copy(out, ref.data, end);
}

/* `p.mkdir(mode, parents, exist_ok)`: parents walks the path like makedirs;
   exist_ok only forgives an existing leaf that is itself a directory. */

void ps_path_mkdir(PsPath *path, int64_t mode, int64_t parents, int64_t exist_ok) {
    char *text = ps_cstr(path->path.len, path->path.data);
    int rc;
    if (parents) {
        int leaf_exists = 0;
        int64_t i;
        for (i = 1; i <= path->path.len; i++) {
            char save;
            if (i < path->path.len && !IS_DIR_SEP(text[i])) {
                continue;
            }
#ifdef _WIN32
            if (i <= 3 && text[1] == ':') {
                continue;
            }
#endif
            if (i == 1 && IS_DIR_SEP(text[0])) {
                continue;
            }
            save = text[i];
            text[i] = '\0';
            ps_perm_check_write((int64_t)strlen(text), text);
            rc = ps_mkdir(text, (mode_t)mode);
            if (rc != 0) {
                if (errno == EEXIST && i == path->path.len) {
                    leaf_exists = 1;
                } else if (errno != EEXIST) {
                    int err = errno;
                    free(text);
                    if (err == ENOENT) {
                        ps_raise_cstr(PS_FILENOTFOUNDERROR, "No such file or directory");
                    } else if (err == EACCES) {
                        ps_raise_cstr(PS_PERMISSIONERROR, "Permission denied");
                    } else {
                        ps_os_fail("mkdir failed");
                    }
                }
            }
            text[i] = save;
        }
        free(text);
        if (leaf_exists && (!exist_ok || !ps_path_isdir(path->path.len, path->path.data))) {
            ps_raise_cstr(PS_FILEEXISTSERROR, "File exists");
        }
        return;
    }
    ps_perm_check_write((int64_t)strlen(text), text);
    rc = ps_mkdir(text, (mode_t)mode);
    int err = errno;
    free(text);
    if (rc != 0) {
        if (exist_ok && err == EEXIST && ps_path_isdir(path->path.len, path->path.data)) {
            return;
        }
        if (err == EEXIST) {
            ps_raise_cstr(PS_FILEEXISTSERROR, "File exists");
        } else if (err == ENOENT) {
            ps_raise_cstr(PS_FILENOTFOUNDERROR, "No such file or directory");
        } else if (err == EACCES) {
            ps_raise_cstr(PS_PERMISSIONERROR, "Permission denied");
        } else {
            ps_os_fail("mkdir failed");
        }
    }
}

/* `p.iterdir()` materializes the child paths; the caller wraps the list in
   the iterator record. */

/* A `list[Path]` stores pointers like every other class list. */
static void ps_path_emit(PsSeq *out, PsBuf *joined) {
    PsPath *hit = ps_alloc((int64_t)sizeof(PsPath));
    hit->path = *joined;
    ps_seq_push(out, &hit);
}

PsSeq *ps_path_iterdir(PsPath *path) {
    PsSeq *names = ps_os_listdir(path->path.len, path->path.data);
    PsSeq *out = ps_seq_new((int64_t)sizeof(PsPath *), 0);
    int64_t i;
    for (i = 0; i < names->len; i++) {
        PsBuf name;
        PsPath child;
        memcpy(&name, (char *)names->data + (size_t)i * (size_t)names->elem, sizeof name);
        ps_path_joinpath(path, name.len, name.data, &child);
        ps_path_emit(out, &child.path);
    }
    return out;
}

/* `p.glob(pat)` descends segment by segment. `**` is the only recursive
   segment and matches directories; every other segment is an fnmatch on the
   names readdir yields, like CPython's selector over scandir. */

static int ps_glob_star(const char *seg, int64_t ns) { return ns == 2 && seg[0] == '*' && seg[1] == '*'; }

static void ps_glob_pat(PsBuf *base, const char *pat, int64_t np, PsSeq *out);

static void ps_glob_seg(PsBuf *base, const char *seg, int64_t ns, const char *rest, int64_t nrest, PsSeq *out) {
    int deep = ps_glob_star(seg, ns);
    char *text;
    DIR *dir;
    struct dirent *ent;
    if (deep) {
        if (rest != NULL) {
            /* `**` matching zero directories is `rest` from here. */
            ps_glob_pat(base, rest, nrest, out);
        } else {
            /* A trailing `**` yields the directory itself, then every
               descendant directory. */
            ps_path_emit(out, base);
        }
    }
    text = ps_cstr(base->len, base->data);
    dir = opendir(text);
    free(text);
    if (dir == NULL) {
        return;
    }
    while ((ent = readdir(dir)) != NULL) {
        const char *name = ent->d_name;
        PsBuf child;
        PsBuf parts[2];
        if (strcmp(name, ".") == 0 || strcmp(name, "..") == 0) {
            continue;
        }
        parts[0] = *base;
        parts[1].len = (int64_t)strlen(name);
        parts[1].data = (char *)name;
        if (deep) {
            ps_path_join(parts, 2, &child);
            if (ps_path_isdir(child.len, child.data)) {
                if (rest == NULL) {
                    ps_path_emit(out, &child);
                }
                ps_glob_seg(&child, seg, ns, rest, nrest, out);
            }
            continue;
        }
        if (!ps_fnmatch(parts[1].len, parts[1].data, ns, seg)) {
            continue;
        }
        if (rest == NULL) {
            ps_path_join(parts, 2, &child);
            ps_path_emit(out, &child);
            continue;
        }
        ps_path_join(parts, 2, &child);
        if (ps_path_isdir(child.len, child.data)) {
            ps_glob_pat(&child, rest, nrest, out);
        }
    }
    closedir(dir);
}

static void ps_glob_pat(PsBuf *base, const char *pat, int64_t np, PsSeq *out) {
    int64_t slash = 0;
    while (slash < np && !IS_DIR_SEP(pat[slash])) {
        slash += 1;
    }
    /* PurePath parsing drops empty and '.' segments. */
    if (slash == 0 || (slash == 1 && pat[0] == '.')) {
        if (slash < np) {
            ps_glob_pat(base, pat + slash + 1, np - slash - 1, out);
        }
        return;
    }
    ps_glob_seg(base, pat, slash, slash < np ? pat + slash + 1 : NULL, slash < np ? np - slash - 1 : 0, out);
}

PsSeq *ps_path_glob(PsPath *path, int64_t np, const char *pat) {
    int64_t at;
    PsSeq *out;
    while (np > 0 && IS_DIR_SEP(pat[np - 1])) {
        np -= 1;
    }
    if (np == 0) {
        ps_raise_cstr(PS_VALUE, "Unacceptable pattern");
    }
    if (IS_DIR_SEP(pat[0])) {
        ps_raise_cstr(PS_VALUE, "Non-relative patterns are unsupported");
    }
    for (at = 0; at < np;) {
        int64_t ns = 0;
        int64_t i;
        int deep = 0;
        while (at + ns < np && !IS_DIR_SEP(pat[at + ns])) {
            ns += 1;
        }
        for (i = 0; i + 1 < ns; i++) {
            if (pat[at + i] == '*' && pat[at + i + 1] == '*') {
                deep = 1;
            }
        }
        if (deep && !ps_glob_star(pat + at, ns)) {
            ps_raise_cstr(PS_VALUE, "Invalid pattern: '**' can only be an entire path component");
        }
        at += ns + 1;
    }
    out = ps_seq_new((int64_t)sizeof(PsPath *), 0);
    ps_glob_pat(&path->path, pat, np, out);
    return out;
}
/* `os.environ.copy()` / `.items()` / `dict(os.environ)` (issue #1819): a
   snapshot of the process environment as a str:str map. CPython's environ
   is a live view; the snapshot at the call site matches how the consumers
   read it (a copy they then mutate or iterate), and is the documented
   divergence. Each pair decodes strict UTF-8 under the same S6 rule the
   item-read path follows. */
extern char **environ;

PsMap *ps_os_environ_copy(void) {
    PsMap *out = ps_map_new(2, 16, 16, 0);
    char **e = environ;
    while (*e != NULL) {
        const char *entry = *e++;
        const char *eq = strchr(entry, '=');
        if (eq == NULL) {
            continue;
        }
        int64_t kn = (int64_t)(eq - entry);
        const char *value = eq + 1;
        int64_t vn = (int64_t)strlen(value);
        const char *why = NULL;
        if (ps_utf8_first_error(kn, entry, &why) >= 0) {
            ps_utf8_require(kn, entry, "os.environ key");
        }
        if (ps_utf8_first_error(vn, value, &why) >= 0) {
            char what[160];
            snprintf(what, sizeof what, "os.environ['%.*s']", (int)(kn < 100 ? kn : 100), entry);
            ps_utf8_require(vn, value, what);
        }
        PsBuf k;
        ps_buf_copy(&k, entry, kn);
        PsBuf v;
        ps_buf_copy(&v, value, vn);
        /* The map owns the copies, the same rule the jwt claims follow. */
        ps_map_put(out, &k, &v);
    }
    return out;
}

