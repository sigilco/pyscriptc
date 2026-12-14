/* pty layer-1 shim: openpty spawn, drain-in-one-call reads, resize, wait, kill.
   Ports ptylib's design knowledge to the pyscriptc FFI shape. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <poll.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <pty.h>
#include "ps_rt.h"

#define MAX_PTY 32
static pid_t kids[MAX_PTY]; /* indexed by fd, fds are small ints */

/* Real spawn through openpty+fork so the master fd is explicit. */
int64_t ps_pty_spawn(int64_t cmd_len, const char *cmd_data, int64_t cols, int64_t rows) {
    char *cmd = (char *)ps_alloc(cmd_len + 1);
    memcpy(cmd, cmd_data, (size_t)cmd_len);
    cmd[cmd_len] = 0;
    int master = -1, slave = -1;
    struct winsize ws;
    ws.ws_col = (unsigned short)cols;
    ws.ws_row = (unsigned short)rows;
    ws.ws_xpixel = 0;
    ws.ws_ypixel = 0;
    if (openpty(&master, &slave, NULL, NULL, &ws) != 0) {
        ps_raise_cstr(PS_RUNTIMEERROR, "pty: openpty failed");
    }
    pid_t pid = fork();
    if (pid == 0) {
        close(master);
        setsid();
        ioctl(slave, TIOCSCTTY, 0);
        dup2(slave, 0);
        dup2(slave, 1);
        dup2(slave, 2);
        if (slave > 2) close(slave);
        execl("/bin/sh", "sh", "-c", cmd, (char *)NULL);
        _exit(127);
    }
    close(slave);
    if (master < MAX_PTY) kids[master] = pid;
    return master;
}

/* read(fd) -> bytes: drain everything the terminal has, one FFI call,
   up to 64 KB — ptylib's throughput trick. Nonblocking after the first
   byte is available; empty string means nothing pending right now. */
void ps_pty_read(int64_t fd, PsBuf *out) {
    int64_t cap = 65536;
    char *buf = (char *)ps_alloc(cap);
    int64_t total = 0;
    int flags = fcntl((int)fd, F_GETFL, 0);
    for (;;) {
        struct pollfd pfd;
        pfd.fd = (int)fd;
        pfd.events = POLLIN;
        int timeout = total == 0 ? 50 : 0; /* brief grace for first byte, then drain */
        int pr = poll(&pfd, 1, timeout);
        if (pr <= 0) break;
        ssize_t n = read((int)fd, buf + total, (size_t)(cap - total));
        if (n <= 0) break;
        total += n;
        if (total >= cap) break;
    }
    (void)flags;
    out->len = total;
    out->data = buf;
}

/* write(fd, data) -> bytes written. */
int64_t ps_pty_write(int64_t fd, int64_t data_len, const char *data) {
    ssize_t n = write((int)fd, data, (size_t)data_len);
    return (int64_t)n;
}

void ps_pty_resize(int64_t fd, int64_t cols, int64_t rows) {
    struct winsize ws;
    ws.ws_col = (unsigned short)cols;
    ws.ws_row = (unsigned short)rows;
    ws.ws_xpixel = 0;
    ws.ws_ypixel = 0;
    ioctl((int)fd, TIOCSWINSZ, &ws);
}

/* wait_exit(fd) -> exit code, blocking. -1 if unknown child. */
int64_t ps_pty_wait(int64_t fd) {
    if (fd >= MAX_PTY || kids[fd] == 0) return -1;
    int status = 0;
    waitpid(kids[fd], &status, 0);
    kids[fd] = 0;
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    return -1;
}

/* kill9(fd): process-group kill of the child, ptylib's death-cascade shape. */
void ps_pty_kill(int64_t fd) {
    if (fd < MAX_PTY && kids[fd] != 0) {
        kill(-kids[fd], 9); /* child is a session leader: negative pid hits the group */
        kids[fd] = 0;
    }
}

void ps_pty_close(int64_t fd) {
    close((int)fd);
}
