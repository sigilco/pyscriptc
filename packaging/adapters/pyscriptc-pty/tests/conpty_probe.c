// SPDX-License-Identifier: Apache-2.0
/* Real-Windows ConPTY receipt driver. The probe is deliberately a small C
   program linked directly against the backend: CI can cross-compile it on
   Linux, execute it on windows-2022, and measure spawn, pipe output, input,
   resize, reaping and close without involving the compiler under test. */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void *ps_pty_spawn_shim(int64_t, int64_t, int64_t, const char *, int64_t *);
void *ps_pty_reap_shim(int64_t *);
void *ps_pty_read_shim(int64_t, int64_t, int64_t *);
int64_t ps_pty_write(int64_t, int64_t, const char *);
int64_t ps_pty_resize(int64_t, int64_t, int64_t);
int64_t ps_pty_close(int64_t);
void ps_pty_free(void *);

static void add(char **p, const char *s) {
    size_t n = strlen(s) + 1;
    memcpy(*p, s, n);
    *p += n;
}

static uint32_t u32le(const char *frame, int offset) {
    return (uint32_t)(unsigned char)frame[offset] |
           ((uint32_t)(unsigned char)frame[offset + 1] << 8) |
           ((uint32_t)(unsigned char)frame[offset + 2] << 16) |
           ((uint32_t)(unsigned char)frame[offset + 3] << 24);
}

static size_t drain(uint32_t token, char *out, size_t cap, size_t total, const char *needle, int spins) {
    int i;
    for (i = 0; i < spins && total + 1 < cap; i++) {
        int64_t len = 0;
        void *data = ps_pty_read_shim(token, 4096, &len);
        if (data != NULL) {
            if (len > 0) {
                size_t room = cap - total - 1;
                size_t take = (size_t)len;
                if (take > room) take = room;
                memcpy(out + total, data, take);
                total += take;
                out[total] = 0;
            }
            ps_pty_free(data);
        }
        if (strstr(out, needle) != NULL) break;
        Sleep(25);
    }
    return total;
}

int main(int argc, char **argv) {
    char blob[4096];
    char envline[2048];
    char output[65536];
    char *p = blob;
    const char *child;
    const char *system_root;
    const char *path;
    int64_t blob_len;
    int64_t frame_len = 0;
    void *spawn_frame;
    uint32_t token;
    uint32_t pid;
    size_t total = 0;
    int64_t wrote;
    int64_t status = -1;
    int failed = 0;
    int i;

    if (argc != 2) {
        fprintf(stderr, "usage: conpty_probe.exe CHILD_EXE\n");
        return 2;
    }
    child = argv[1];
    system_root = getenv("SystemRoot");
    if (system_root == NULL || system_root[0] == 0) system_root = "C:\\Windows";
    path = getenv("PATH");
    if (path == NULL || path[0] == 0) path = "C:\\Windows\\System32;C:\\Windows";

    add(&p, "C:\\Windows");
    add(&p, child);
    *p++ = 0;
    snprintf(envline, sizeof(envline), "SystemRoot=%s", system_root);
    envline[sizeof(envline) - 1] = 0;
    add(&p, envline);
    snprintf(envline, sizeof(envline), "PATH=%s", path);
    envline[sizeof(envline) - 1] = 0;
    add(&p, envline);
    add(&p, "TERM=xterm");
    *p++ = 0;
    blob_len = (int64_t)(p - blob);

    output[0] = 0;
    spawn_frame = ps_pty_spawn_shim(80, 24, blob_len, blob, &frame_len);
    if (spawn_frame == NULL || frame_len < 9) {
        fprintf(stderr, "spawn produced a short frame: %lld\n", (long long)frame_len);
        return 2;
    }
    if (((char *)spawn_frame)[0] == 'E') {
        fprintf(stderr, "spawn failed: %.*s\n", (int)frame_len - 2, (char *)spawn_frame + 2);
        ps_pty_free(spawn_frame);
        return 2;
    }
    token = u32le((char *)spawn_frame, 1);
    pid = u32le((char *)spawn_frame, 5);
    ps_pty_free(spawn_frame);
    printf("spawn token=%u pid=%u\n", (unsigned)token, (unsigned)pid);

    total = drain(token, output, sizeof(output), total, "conpty-child-start", 400);
    if (strstr(output, "conpty-child-start") == NULL) {
        fprintf(stderr, "child start was not captured; output=%u bytes\n", (unsigned)total);
        failed = 1;
    }
    if (ps_pty_resize(token, 100, 30) != 0) {
        fprintf(stderr, "ResizePseudoConsole failed\n");
        failed = 1;
    }

    wrote = ps_pty_write(token, 5, "ping\r");
    if (wrote <= 0) {
        fprintf(stderr, "input write failed: %lld\n", (long long)wrote);
        failed = 1;
    }
    total = drain(token, output, sizeof(output), total, "size=", 400);
    if (strstr(output, "size=100x30") == NULL) {
        fprintf(stderr, "resized console size was not captured; output tail: %.240s\n", output + (total > 240 ? total - 240 : 0));
        failed = 1;
    }

    for (i = 0; i < 400; i++) {
        int64_t reap_len = 0;
        void *reap_frame = ps_pty_reap_shim(&reap_len);
        if (reap_frame != NULL) {
            if (reap_len >= 9 && ((char *)reap_frame)[0] == 'T') {
                status = (int64_t)u32le((char *)reap_frame, 5);
                ps_pty_free(reap_frame);
                break;
            }
            ps_pty_free(reap_frame);
        }
        Sleep(25);
    }
    printf("exit status=%lld\n", (long long)status);
    if (status != 42) failed = 1;
    if (ps_pty_close(token) != 0) failed = 1;
    if (failed) return 1;
    printf("conpty-spawn-read-write-resize-reap: PASS\n");
    return 0;
}
