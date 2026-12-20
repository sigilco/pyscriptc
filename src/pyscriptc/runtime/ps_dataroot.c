/* The native plane's relocation rebase for program data (issue #1635).

A program directory's non-Python files stage beside the binary under
`<binary dir>/pyscriptc-data/<program name>/` (issue #665). The island
bootstrap rebases its module origins onto that tree at run time; the
native plane freezes `Path(__file__)` at the compile-time absolute path,
so the same lookup needs the prefix swapped here: a frozen path that
starts with the compile-time program root rewrites onto the staged root
when the staged tree exists beside the running image, and stays frozen
when it does not (the unstaged lookup paths are divergence 46).

The staged root resolves once per program name from the running image
(`<exe dir>/pyscriptc-data/<prog>`), never at compile time, so a
relocated output directory keeps working. There is no rebase when the
image path cannot be read or the staged directory is absent: the frozen
text passes through unchanged, which is the pre-rebase behavior. */

#include "ps_rt.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#if defined(_WIN32)
#include <windows.h>
#else
#include <unistd.h>
#endif
#if defined(__APPLE__)
#include <mach-o/dyld.h>
#endif
#ifndef PATH_MAX
#define PATH_MAX 4096
#endif

static char ps_data_image[PATH_MAX];
static int ps_data_image_state = 0; /* 0 unknown, 1 read, -1 unreadable */

static void ps_data_image_read(void) {
    if (ps_data_image_state != 0) {
        return;
    }
    ps_data_image_state = -1;
#if defined(_WIN32)
    DWORD n = GetModuleFileNameA(NULL, ps_data_image, sizeof ps_data_image - 1);
    if (n > 0 && n < sizeof ps_data_image - 1) {
        ps_data_image[n] = '\0';
        ps_data_image_state = 1;
    }
#elif defined(__APPLE__)
    uint32_t size = sizeof ps_data_image;
    if (_NSGetExecutablePath(ps_data_image, &size) == 0) {
        ps_data_image[sizeof ps_data_image - 1] = '\0';
        ps_data_image_state = 1;
    }
#else
    ssize_t n = readlink("/proc/self/exe", ps_data_image, sizeof ps_data_image - 1);
    if (n > 0) {
        ps_data_image[n] = '\0';
        ps_data_image_state = 1;
    }
#endif
}

/* The staged root for `prog` in `out` (unterminated, length as the return),
   or -1 when there is no staged tree beside the running image. The result
   is cached per program name: one binary is one program, so the single
   slot never thrashes in practice. */
static char ps_data_staged[PATH_MAX];
static int64_t ps_data_staged_len = -1;
static char ps_data_prog[256];
static int64_t ps_data_prog_len = -1;

static int64_t ps_data_staged_root(int64_t progn, const char *prog) {
    if (ps_data_prog_len == progn && (progn == 0 || memcmp(ps_data_prog, prog, (size_t)progn) == 0)) {
        return ps_data_staged_len;
    }
    ps_data_image_read();
    ps_data_staged_len = -1;
    ps_data_prog_len = progn;
    if (progn < (int64_t)sizeof ps_data_prog) {
        memcpy(ps_data_prog, prog, (size_t)progn);
        ps_data_prog[progn] = '\0';
    }
    if (ps_data_image_state != 1) {
        return -1;
    }
    char *slash = strrchr(ps_data_image, '/');
#if defined(_WIN32)
    char *back = strrchr(ps_data_image, '\\');
    if (back != NULL && (slash == NULL || back > slash)) {
        slash = back;
    }
#endif
    if (slash == NULL) {
        return -1;
    }
    int64_t dir = (int64_t)(slash - ps_data_image);
    int64_t need = dir + 1 + 14 + 1 + progn;
    if (need >= PATH_MAX - 1) {
        return -1;
    }
    memcpy(ps_data_staged, ps_data_image, (size_t)dir);
    memcpy(ps_data_staged + dir, "/pyscriptc-data/", 16);
    memcpy(ps_data_staged + dir + 16, prog, (size_t)progn);
    ps_data_staged[need] = '\0';
    struct stat st;
    if (stat(ps_data_staged, &st) != 0 || !S_ISDIR(st.st_mode)) {
        return -1;
    }
    ps_data_staged_len = need;
    return need;
}

/* `path` with the compile-time program root `root` swapped for the staged
   root when the staged tree exists. The prefix only matches at a path
   boundary: `/tmp/prog` rebases `/tmp/prog/x` and itself, never
   `/tmp/programs/x`. Anything else passes through unchanged. */
void ps_data_rebase(int64_t pn, const char *path, int64_t rn, const char *root, int64_t progn, const char *prog,
                    PsBuf *out) {
    int64_t staged = ps_data_staged_root(progn, prog);
    int boundary = rn <= pn && (rn == pn || path[rn] == '/');
    if (staged >= 0 && boundary && (rn == 0 || memcmp(path, root, (size_t)rn) == 0)) {
        int64_t rest = pn - rn;
        char *data = ps_str_backing(staged + rest + 1);
        memcpy(data, ps_data_staged, (size_t)staged);
        memcpy(data + staged, path + rn, (size_t)rest);
        data[staged + rest] = '\0';
        out->len = staged + rest;
        out->data = data;
        return;
    }
    ps_buf_copy(out, path, pn);
}
