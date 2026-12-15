/* pyscriptc-pty: posix pseudo-terminals through one thin shim.
 *
 * A faithful C port of espetro/ptylib's ptyshim.zig syscall surface (MIT):
 * forkpty + execvpe for spawn, TIOCSWINSZ for resize, a nonblocking drain
 * read, waitpid(WNOHANG) for reaping, kill/killpg for termination. The
 * crossing granularity is the control-plane shape the TS sidecar proved:
 * spawn/write/read/resize/close/reap are each one small crossing, and the
 * read hot path drains everything the terminal has into one frame (up to
 * the caller's buffer), which is what keeps per-read overhead off the
 * kernel's 4KB line-discipline chunking.
 *
 * argv/env travel as one NUL-separated blob (cwd, argv strings, empty
 * terminator, env strings, empty terminator) because the compiled side
 * cannot build C arrays - the same blob contract ptyshim.zig set.
 *
 * Frames: spawn/reap answer 'T'-prefixed binary rows or 'E'-prefixed
 * errors, matching the capstone/STT lane encoding. Exit-code extraction
 * is pure bit math and lives in the composer, not the shim.
 *
 * No vendored dependencies: forkpty is libc/libutil on every posix the
 * lane targets, so the adapter is one translation unit plus -lutil.
 */

#define _GNU_SOURCE
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <pty.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <sys/ioctl.h>
#include <signal.h>
#include "ps_rt.h"

#define MAX_ARGS 256
#define MAX_ENV 1024
#define BLOB_CAP 65536

static char *argvbuf[MAX_ARGS];
static char *envbuf[MAX_ENV];
static char blobcopy[BLOB_CAP];

/* The spawn core: blob in, 'T'<u32le master><u32le pid> or 'E'<msg> out. */
static char *spawn_core(int64_t cols, int64_t rows, int64_t blob_len,
                        const char *blob, int64_t *out_len) {
    if (blob_len > BLOB_CAP - 1) {
        char *err = strdup("E blob too large");
        *out_len = 16;
        return err;
    }
    memcpy(blobcopy, blob, (size_t)blob_len);
    size_t len = (size_t)blob_len;

    int argc = 0;
    int envc = 0;
    size_t p = 0;
    /* first blob string is the child working directory, not argv */
    char *cwd = &blobcopy[p];
    while (p < len && blobcopy[p] != 0) p++;
    p++;
    while (argc < MAX_ARGS - 1 && p < len && blobcopy[p] != 0) {
        argvbuf[argc++] = &blobcopy[p];
        while (p < len && blobcopy[p] != 0) p++;
        p++;
    }
    if (p < len) p++; /* skip argv terminator */
    argvbuf[argc] = NULL;
    while (envc < MAX_ENV - 1 && p < len && blobcopy[p] != 0) {
        envbuf[envc++] = &blobcopy[p];
        while (p < len && blobcopy[p] != 0) p++;
        p++;
    }
    envbuf[envc] = NULL;

    if (argc == 0) {
        char *err = strdup("E empty argv");
        *out_len = 12;
        return err;
    }

    struct winsize ws;
    memset(&ws, 0, sizeof(ws));
    ws.ws_col = (unsigned short)cols;
    ws.ws_row = (unsigned short)rows;

    int master = -1;
    pid_t pid = forkpty(&master, NULL, NULL, &ws);
    if (pid < 0) {
        char *err = strdup("E forkpty failed");
        *out_len = 16;
        return err;
    }
    if (pid == 0) {
        chdir(cwd);
        execvpe(argvbuf[0], argvbuf, envbuf);
        _exit(127);
    }

    int flags = fcntl(master, F_GETFL, 0);
    if (flags >= 0) fcntl(master, F_SETFL, flags | O_NONBLOCK);

    /* Spawn is not done until the child's setsid lands: forkpty returns to
       the parent after fork, and a killpg fired before the child's
       setsid() answers ESRCH - a race every fast consumer hits (the
       compiled world is fast enough to hit it always). The child becomes
       its own group leader in the first microseconds after fork, so a
       bounded probe-wait here retires the race class for every caller:
       once spawn returns, kill_group is sound. ~1ms in the common case,
       bounded at 50ms when the child dies before setsid. */
    for (int i = 0; i < 500; i++) {
        if (kill(-pid, 0) == 0) break;
        usleep(100);
    }

    char *frame = (char *)malloc(9);
    frame[0] = 'T';
    frame[1] = (char)(master & 0xff);
    frame[2] = (char)((master >> 8) & 0xff);
    frame[3] = (char)((master >> 16) & 0xff);
    frame[4] = (char)((master >> 24) & 0xff);
    frame[5] = (char)(pid & 0xff);
    frame[6] = (char)((pid >> 8) & 0xff);
    frame[7] = (char)((pid >> 16) & 0xff);
    frame[8] = (char)((pid >> 24) & 0xff);
    *out_len = 9;
    return frame;
}

/* The reap core: 'T'<u32le pid><u32le status> or empty when none. */
static char *reap_core(int64_t *out_len) {
    int raw = 0;
    pid_t pid = waitpid(-1, &raw, WNOHANG);
    if (pid <= 0) {
        char *frame = (char *)malloc(1);
        *out_len = 0;
        return frame;
    }
    char *frame = (char *)malloc(9);
    frame[0] = 'T';
    frame[1] = (char)(pid & 0xff);
    frame[2] = (char)((pid >> 8) & 0xff);
    frame[3] = (char)((pid >> 16) & 0xff);
    frame[4] = (char)((pid >> 24) & 0xff);
    frame[5] = (char)(raw & 0xff);
    frame[6] = (char)((raw >> 8) & 0xff);
    frame[7] = (char)((raw >> 16) & 0xff);
    frame[8] = (char)((raw >> 24) & 0xff);
    *out_len = 9;
    return frame;
}

/* The read core: drain everything the terminal has, one crossing. */
static char *read_core(int64_t master, int64_t bufsize, int64_t *out_len) {
    char *buf = (char *)malloc((size_t)bufsize + 1);
    size_t total = 0;
    while (total < (size_t)bufsize) {
        ssize_t n = read((int)master, buf + total, (size_t)bufsize - total);
        if (n < 0) break; /* EAGAIN: nonblocking, drained for now */
        if (n == 0) break;
        total += (size_t)n;
    }
    *out_len = (int64_t)total;
    return buf;
}

/* ---- compiled-world entries: ps_abi buffer handoff ---- */

void ps_pty_spawn(int64_t cols, int64_t rows, int64_t blob_len,
                  const char *blob, PsBuf *out) {
    int64_t len = 0;
    char *frame = spawn_core(cols, rows, blob_len, blob, &len);
    ps_buf_copy(out, frame, len);
    free(frame);
}

void ps_pty_reap(PsBuf *out) {
    int64_t len = 0;
    char *frame = reap_core(&len);
    ps_buf_copy(out, frame, len);
    free(frame);
}

void ps_pty_read(int64_t master, int64_t bufsize, PsBuf *out) {
    int64_t len = 0;
    char *frame = read_core(master, bufsize, &len);
    ps_buf_copy(out, frame, len);
    free(frame);
}

int64_t ps_pty_write(int64_t master, int64_t data_len, const char *data) {
    ssize_t n = write((int)master, data, (size_t)data_len);
    if (n < 0) return -1;
    return (int64_t)n;
}

int64_t ps_pty_resize(int64_t master, int64_t cols, int64_t rows) {
    struct winsize ws;
    memset(&ws, 0, sizeof(ws));
    ws.ws_col = (unsigned short)cols;
    ws.ws_row = (unsigned short)rows;
    if (ioctl((int)master, TIOCSWINSZ, &ws) < 0) return -1;
    return 0;
}

int64_t ps_pty_close(int64_t master) {
    return (int64_t)close((int)master);
}

int64_t ps_pty_kill(int64_t pid, int64_t sig) {
    if (kill((pid_t)pid, (int)sig) < 0) return -1;
    return 0;
}

int64_t ps_pty_kill_group(int64_t pid, int64_t sig) {
    if (kill(-(pid_t)pid, (int)sig) < 0) return -1;
    return 0;
}

/* ---- ctypes-twin entries: malloc'd frame out, explicit free ---- */

void *ps_pty_spawn_shim(int64_t cols, int64_t rows, int64_t blob_len,
                        const char *blob, int64_t *out_len) {
    return (void *)spawn_core(cols, rows, blob_len, blob, out_len);
}

void *ps_pty_reap_shim(int64_t *out_len) {
    return (void *)reap_core(out_len);
}

void *ps_pty_read_shim(int64_t master, int64_t bufsize, int64_t *out_len) {
    return (void *)read_core(master, bufsize, out_len);
}

void ps_pty_free(void *frame) {
    free(frame);
}
