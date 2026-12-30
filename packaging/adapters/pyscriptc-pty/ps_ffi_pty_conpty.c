// SPDX-License-Identifier: Apache-2.0
/* pyscriptc-pty: Windows ConPTY backend behind the ptyio_low ABI.
 *
 * This is a native ConPTY transport, not POSIX termios emulated on
 * Windows. Spawn uses CreatePseudoConsole plus
 * PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE; resize uses ResizePseudoConsole;
 * group termination uses a Job Object. The public composer keeps the same
 * typed verbs and small integer token ABI as the POSIX backend.
 *
 * The blob contract is unchanged: cwd, argv strings, empty terminator,
 * env strings, empty terminator, all NUL-separated UTF-8. Spawn/reap
 * frames are unchanged as well. Reap carries the raw Windows exit code;
 * the composer knows it is running on Windows and does not force that
 * value through POSIX wait-status or signal semantics.
 */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "ps_rt.h"

#define MAX_ARGS 256
#define MAX_ENV 1024
#define BLOB_CAP 65536
#define MAX_SESSIONS 256
#define CMD_CAP 32760

#if defined(_WIN32)
#define PTY_EXPORT __declspec(dllexport)
#else
#define PTY_EXPORT
#endif

typedef HRESULT(WINAPI *CreatePseudoConsoleFn)(COORD size, HANDLE input, HANDLE output, DWORD flags, HPCON *out);
typedef VOID(WINAPI *ClosePseudoConsoleFn)(HPCON con);
typedef HRESULT(WINAPI *ResizePseudoConsoleFn)(HPCON con, COORD size);

typedef struct ConptySession {
    int used;
    int reported;
    DWORD pid;
    HPCON con;
    HANDLE input_write;
    HANDLE output_read;
    HANDLE process;
    HANDLE thread;
    HANDLE job;
} ConptySession;

static char *argvbuf[MAX_ARGS];
static char *envbuf[MAX_ENV];
static char blobcopy[BLOB_CAP];
static ConptySession sessions[MAX_SESSIONS];
static CreatePseudoConsoleFn create_pseudo_console_fn;
static ClosePseudoConsoleFn close_pseudo_console_fn;
static ResizePseudoConsoleFn resize_pseudo_console_fn;
static int conpty_probe_done;
static int conpty_probe_ok;

static int load_conpty(void) {
    HMODULE kernel;
    if (conpty_probe_done) return conpty_probe_ok;
    conpty_probe_done = 1;
    kernel = GetModuleHandleW(L"kernel32.dll");
    if (kernel == NULL) {
        conpty_probe_ok = 0;
        return 0;
    }
    create_pseudo_console_fn = (CreatePseudoConsoleFn)GetProcAddress(kernel, "CreatePseudoConsole");
    close_pseudo_console_fn = (ClosePseudoConsoleFn)GetProcAddress(kernel, "ClosePseudoConsole");
    resize_pseudo_console_fn = (ResizePseudoConsoleFn)GetProcAddress(kernel, "ResizePseudoConsole");
    conpty_probe_ok = create_pseudo_console_fn != NULL && close_pseudo_console_fn != NULL && resize_pseudo_console_fn != NULL;
    return conpty_probe_ok;
}

static char *error_frame(const char *msg, int64_t *out_len) {
    size_t msg_len = strlen(msg);
    char *frame = (char *)malloc(msg_len + 2);
    if (frame == NULL) {
        *out_len = 0;
        return NULL;
    }
    frame[0] = 'E';
    frame[1] = ' ';
    memcpy(frame + 2, msg, msg_len);
    *out_len = (int64_t)(msg_len + 2);
    return frame;
}

static void put_u32le(char *frame, int offset, uint32_t value) {
    frame[offset] = (char)(value & 0xffu);
    frame[offset + 1] = (char)((value >> 8) & 0xffu);
    frame[offset + 2] = (char)((value >> 16) & 0xffu);
    frame[offset + 3] = (char)((value >> 24) & 0xffu);
}

static int alloc_session(void) {
    int i;
    for (i = 0; i < MAX_SESSIONS; i++) {
        if (!sessions[i].used) {
            memset(&sessions[i], 0, sizeof(ConptySession));
            sessions[i].used = 1;
            return i + 1;
        }
    }
    return 0;
}

static ConptySession *session_for_token(int64_t token) {
    if (token <= 0 || token > MAX_SESSIONS) return NULL;
    if (!sessions[token - 1].used) return NULL;
    return &sessions[token - 1];
}

static ConptySession *session_for_pid(int64_t pid) {
    int i;
    for (i = 0; i < MAX_SESSIONS; i++) {
        if (sessions[i].used && sessions[i].pid == (DWORD)pid) return &sessions[i];
    }
    return NULL;
}

static int parse_blob(int64_t blob_len, const char *blob, char **cwd_out) {
    size_t len;
    size_t p = 0;
    int argc = 0;
    int envc = 0;
    if (blob_len <= 0 || blob_len > BLOB_CAP - 1) return -1;
    memcpy(blobcopy, blob, (size_t)blob_len);
    blobcopy[blob_len] = 0;
    len = (size_t)blob_len;

    *cwd_out = &blobcopy[p];
    while (p < len && blobcopy[p] != 0) p++;
    if (p >= len) return -1;
    p++;
    while (argc < MAX_ARGS - 1 && p < len && blobcopy[p] != 0) {
        argvbuf[argc++] = &blobcopy[p];
        while (p < len && blobcopy[p] != 0) p++;
        if (p >= len) return -1;
        p++;
    }
    if (p < len) p++;
    argvbuf[argc] = NULL;
    while (envc < MAX_ENV - 1 && p < len && blobcopy[p] != 0) {
        envbuf[envc++] = &blobcopy[p];
        while (p < len && blobcopy[p] != 0) p++;
        if (p >= len) return -1;
        p++;
    }
    envbuf[envc] = NULL;
    return argc > 0 ? 0 : -1;
}

static int append_ch(char *out, size_t cap, size_t *pos, char ch) {
    if (*pos + 1 >= cap) return -1;
    out[*pos] = ch;
    *pos += 1;
    out[*pos] = 0;
    return 0;
}

static int needs_quotes(const char *arg) {
    const char *p = arg;
    if (*p == 0) return 1;
    while (*p != 0) {
        if (*p == ' ' || *p == '\t' || *p == '"') return 1;
        p++;
    }
    return 0;
}

/* Windows command-line quoting: quote only arguments that need it, then
   double backslashes only when they precede a quote or the closing quote.
   Besides being the standard CreateProcess shape, this keeps the common
   `cmd.exe /c ...` shell invocation in the form cmd's nonstandard parser
   accepts. */
static int append_arg(char *out, size_t cap, size_t *pos, const char *arg) {
    const char *p = arg;
    int slashes = 0;
    int i;
    if (!needs_quotes(arg)) {
        while (*p != 0) {
            if (append_ch(out, cap, pos, *p) != 0) return -1;
            p++;
        }
        return 0;
    }
    if (append_ch(out, cap, pos, '"') != 0) return -1;
    while (*p != 0) {
        if (*p == '\\') {
            slashes++;
            p++;
            continue;
        }
        if (*p == '"') {
            for (i = 0; i < slashes * 2 + 1; i++) {
                if (append_ch(out, cap, pos, '\\') != 0) return -1;
            }
        } else {
            for (i = 0; i < slashes; i++) {
                if (append_ch(out, cap, pos, '\\') != 0) return -1;
            }
        }
        slashes = 0;
        if (append_ch(out, cap, pos, *p) != 0) return -1;
        p++;
    }
    for (i = 0; i < slashes * 2; i++) {
        if (append_ch(out, cap, pos, '\\') != 0) return -1;
    }
    return append_ch(out, cap, pos, '"');
}

static char *build_command_line(void) {
    static char cmd[CMD_CAP];
    size_t pos = 0;
    int i;
    cmd[0] = 0;
    for (i = 0; argvbuf[i] != NULL; i++) {
        if (i != 0 && append_ch(cmd, sizeof(cmd), &pos, ' ') != 0) return NULL;
        if (append_arg(cmd, sizeof(cmd), &pos, argvbuf[i]) != 0) return NULL;
    }
    return cmd;
}

static wchar_t *utf8_wide(const char *text) {
    int len = MultiByteToWideChar(CP_UTF8, 0, text, -1, NULL, 0);
    wchar_t *out;
    if (len <= 0) return NULL;
    out = (wchar_t *)malloc((size_t)len * sizeof(wchar_t));
    if (out == NULL) return NULL;
    if (MultiByteToWideChar(CP_UTF8, 0, text, -1, out, len) <= 0) {
        free(out);
        return NULL;
    }
    return out;
}

static wchar_t *build_environment_block(int64_t blob_len) {
    size_t cap = (size_t)blob_len + MAX_ENV + 2;
    size_t pos = 0;
    wchar_t *block = (wchar_t *)calloc(cap, sizeof(wchar_t));
    int i;
    if (block == NULL) return NULL;
    for (i = 0; envbuf[i] != NULL; i++) {
        int remaining = (int)(cap - pos - 1);
        int wrote = MultiByteToWideChar(CP_UTF8, 0, envbuf[i], -1, block + pos, remaining);
        if (wrote <= 0) {
            free(block);
            return NULL;
        }
        pos += (size_t)wrote;
    }
    if (pos + 1 >= cap) {
        free(block);
        return NULL;
    }
    block[pos] = 0;
    return block;
}

static void close_session_handles(ConptySession *session) {
    if (session->input_write != NULL) CloseHandle(session->input_write);
    if (session->output_read != NULL) CloseHandle(session->output_read);
    if (session->thread != NULL) CloseHandle(session->thread);
    if (session->process != NULL) CloseHandle(session->process);
    if (session->job != NULL) CloseHandle(session->job);
    if (session->con != NULL && load_conpty()) close_pseudo_console_fn(session->con);
    session->input_write = NULL;
    session->output_read = NULL;
    session->thread = NULL;
    session->process = NULL;
    session->job = NULL;
    session->con = NULL;
}

/* The spawn core: blob in, 'T'<u32le token><u32le pid> or 'E'<msg> out. */
static char *spawn_core(int64_t cols, int64_t rows, int64_t blob_len, const char *blob, int64_t *out_len) {
    char *cwd = NULL;
    char *cmdline;
    wchar_t *cmdline_w = NULL;
    wchar_t *cwd_w = NULL;
    wchar_t *envblock = NULL;
    HANDLE input_read = NULL;
    HANDLE input_write = NULL;
    HANDLE output_read = NULL;
    HANDLE output_write = NULL;
    HPCON con = NULL;
    COORD size;
    STARTUPINFOEXW si;
    SIZE_T attr_size = 0;
    PROCESS_INFORMATION pi;
    int token = 0;
    ConptySession *session = NULL;
    char *frame = NULL;
    HRESULT hr;
    BOOL ok;

    memset(&si, 0, sizeof(si));
    memset(&pi, 0, sizeof(pi));
    si.StartupInfo.cb = sizeof(si);
    si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    si.StartupInfo.hStdInput = INVALID_HANDLE_VALUE;
    si.StartupInfo.hStdOutput = INVALID_HANDLE_VALUE;
    si.StartupInfo.hStdError = INVALID_HANDLE_VALUE;

    if (!load_conpty()) return error_frame("CreatePseudoConsole is unavailable", out_len);
    if (parse_blob(blob_len, blob, &cwd) != 0) return error_frame("invalid spawn blob", out_len);
    cmdline = build_command_line();
    if (cmdline == NULL) return error_frame("command line too long", out_len);
    cmdline_w = utf8_wide(cmdline);
    cwd_w = utf8_wide(cwd);
    envblock = build_environment_block(blob_len);
    if (cmdline_w == NULL || cwd_w == NULL || envblock == NULL) {
        free(cmdline_w);
        free(cwd_w);
        free(envblock);
        return error_frame("invalid UTF-8 in spawn blob", out_len);
    }

    if (!CreatePipe(&input_read, &input_write, NULL, 0)) {
        free(cmdline_w);
        free(cwd_w);
        free(envblock);
        return error_frame("input pipe creation failed", out_len);
    }
    if (!CreatePipe(&output_read, &output_write, NULL, 0)) {
        CloseHandle(input_read);
        CloseHandle(input_write);
        free(cmdline_w);
        free(cwd_w);
        free(envblock);
        return error_frame("output pipe creation failed", out_len);
    }

    size.X = (SHORT)cols;
    size.Y = (SHORT)rows;
    hr = create_pseudo_console_fn(size, input_read, output_write, 0, &con);
    CloseHandle(input_read);
    CloseHandle(output_write);
    input_read = NULL;
    output_write = NULL;
    if (FAILED(hr)) {
        CloseHandle(input_write);
        CloseHandle(output_read);
        free(cmdline_w);
        free(cwd_w);
        free(envblock);
        return error_frame("CreatePseudoConsole failed", out_len);
    }

    InitializeProcThreadAttributeList(NULL, 1, 0, &attr_size);
    if (attr_size == 0) {
        close_pseudo_console_fn(con);
        CloseHandle(input_write);
        CloseHandle(output_read);
        free(cmdline_w);
        free(cwd_w);
        free(envblock);
        return error_frame("process attribute sizing failed", out_len);
    }
    si.lpAttributeList = (LPPROC_THREAD_ATTRIBUTE_LIST)malloc(attr_size);
    if (si.lpAttributeList != NULL && !InitializeProcThreadAttributeList(si.lpAttributeList, 1, 0, &attr_size)) {
        free(si.lpAttributeList);
        si.lpAttributeList = NULL;
    }
    if (si.lpAttributeList == NULL) {
        close_pseudo_console_fn(con);
        CloseHandle(input_write);
        CloseHandle(output_read);
        free(cmdline_w);
        free(cwd_w);
        free(envblock);
        return error_frame("process attribute allocation failed", out_len);
    }
    if (!UpdateProcThreadAttribute(
            si.lpAttributeList,
            0,
            PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
            con,
            sizeof(con),
            NULL,
            NULL)) {
        DeleteProcThreadAttributeList(si.lpAttributeList);
        free(si.lpAttributeList);
        close_pseudo_console_fn(con);
        CloseHandle(input_write);
        CloseHandle(output_read);
        free(cmdline_w);
        free(cwd_w);
        free(envblock);
        return error_frame("pseudoconsole attribute failed", out_len);
    }

    ok = CreateProcessW(
        NULL,
        cmdline_w,
        NULL,
        NULL,
        FALSE,
        EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT,
        envblock,
        cwd_w,
        &si.StartupInfo,
        &pi);
    DeleteProcThreadAttributeList(si.lpAttributeList);
    free(si.lpAttributeList);
    free(cmdline_w);
    free(cwd_w);
    free(envblock);
    if (!ok) {
        close_pseudo_console_fn(con);
        CloseHandle(input_write);
        CloseHandle(output_read);
        return error_frame("CreateProcess failed", out_len);
    }

    token = alloc_session();
    if (token == 0) {
        TerminateProcess(pi.hProcess, 1);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        close_pseudo_console_fn(con);
        CloseHandle(input_write);
        CloseHandle(output_read);
        return error_frame("session table full", out_len);
    }
    session = &sessions[token - 1];
    session->pid = pi.dwProcessId;
    session->con = con;
    session->input_write = input_write;
    session->output_read = output_read;
    session->process = pi.hProcess;
    session->thread = pi.hThread;
    session->job = CreateJobObjectW(NULL, NULL);
    if (session->job != NULL && !AssignProcessToJobObject(session->job, pi.hProcess)) {
        CloseHandle(session->job);
        session->job = NULL;
    }

    frame = (char *)malloc(9);
    if (frame == NULL) {
        close_session_handles(session);
        session->used = 0;
        *out_len = 0;
        return NULL;
    }
    frame[0] = 'T';
    put_u32le(frame, 1, (uint32_t)token);
    put_u32le(frame, 5, (uint32_t)pi.dwProcessId);
    *out_len = 9;
    return frame;
}

/* The reap core: 'T'<u32le pid><u32le status> or empty when none. On
   Windows the status word is the raw process exit code; there are no
   waitpid signal bits to synthesize. */
static char *reap_core(int64_t *out_len) {
    int i;
    for (i = 0; i < MAX_SESSIONS; i++) {
        ConptySession *session = &sessions[i];
        DWORD code = 0;
        char *frame;
        if (!session->used || session->reported || session->process == NULL) continue;
        if (!GetExitCodeProcess(session->process, &code)) continue;
        if (code == STILL_ACTIVE) continue;
        session->reported = 1;
        frame = (char *)malloc(9);
        if (frame == NULL) {
            *out_len = 0;
            return NULL;
        }
        frame[0] = 'T';
        put_u32le(frame, 1, session->pid);
        put_u32le(frame, 5, code);
        *out_len = 9;
        return frame;
    }
    {
        char *frame = (char *)malloc(1);
        *out_len = 0;
        return frame;
    }
}

/* The read core: PeekNamedPipe plus bounded ReadFile gives the same
   nonblocking drain shape as the POSIX backend without overlapped I/O. */
static char *read_core(int64_t token, int64_t bufsize, int64_t *out_len) {
    ConptySession *session = session_for_token(token);
    char *buf;
    size_t total = 0;
    if (bufsize < 0) bufsize = 0;
    buf = (char *)malloc((size_t)bufsize + 1);
    if (buf == NULL) {
        *out_len = 0;
        return NULL;
    }
    if (session == NULL || session->output_read == NULL) {
        *out_len = 0;
        return buf;
    }
    while (total < (size_t)bufsize) {
        DWORD available = 0;
        DWORD want;
        DWORD got = 0;
        if (!PeekNamedPipe(session->output_read, NULL, 0, NULL, &available, NULL)) break;
        if (available == 0) break;
        want = available;
        if ((size_t)want > (size_t)bufsize - total) want = (DWORD)((size_t)bufsize - total);
        if (!ReadFile(session->output_read, buf + total, want, &got, NULL)) break;
        if (got == 0) break;
        total += (size_t)got;
    }
    *out_len = (int64_t)total;
    return buf;
}

PTY_EXPORT void ps_pty_spawn(int64_t cols, int64_t rows, int64_t blob_len, const char *blob, PsBuf *out) {
    int64_t len = 0;
    char *frame = spawn_core(cols, rows, blob_len, blob, &len);
    if (frame == NULL) {
        ps_buf_copy(out, "", 0);
        return;
    }
    ps_buf_copy(out, frame, len);
    free(frame);
}

PTY_EXPORT void ps_pty_reap(PsBuf *out) {
    int64_t len = 0;
    char *frame = reap_core(&len);
    if (frame == NULL) {
        ps_buf_copy(out, "", 0);
        return;
    }
    ps_buf_copy(out, frame, len);
    free(frame);
}

PTY_EXPORT void ps_pty_read(int64_t master, int64_t bufsize, PsBuf *out) {
    int64_t len = 0;
    char *frame = read_core(master, bufsize, &len);
    if (frame == NULL) {
        ps_buf_copy(out, "", 0);
        return;
    }
    ps_buf_copy(out, frame, len);
    free(frame);
}

PTY_EXPORT int64_t ps_pty_write(int64_t master, int64_t data_len, const char *data) {
    ConptySession *session = session_for_token(master);
    DWORD wrote = 0;
    if (session == NULL || session->input_write == NULL || data_len < 0) return -1;
    if (!WriteFile(session->input_write, data, (DWORD)data_len, &wrote, NULL)) return -1;
    return (int64_t)wrote;
}

PTY_EXPORT int64_t ps_pty_resize(int64_t master, int64_t cols, int64_t rows) {
    ConptySession *session = session_for_token(master);
    COORD size;
    if (session == NULL || session->con == NULL || !load_conpty()) return -1;
    size.X = (SHORT)cols;
    size.Y = (SHORT)rows;
    if (FAILED(resize_pseudo_console_fn(session->con, size))) return -1;
    return 0;
}

PTY_EXPORT int64_t ps_pty_close(int64_t master) {
    ConptySession *session = session_for_token(master);
    if (session == NULL) return -1;
    close_session_handles(session);
    session->used = 0;
    return 0;
}

PTY_EXPORT int64_t ps_pty_kill(int64_t pid, int64_t sig) {
    ConptySession *session = session_for_pid(pid);
    HANDLE process = NULL;
    BOOL ok;
    (void)sig;
    if (session != NULL && session->process != NULL) {
        process = session->process;
    } else {
        process = OpenProcess(PROCESS_TERMINATE, FALSE, (DWORD)pid);
    }
    if (process == NULL) return -1;
    ok = TerminateProcess(process, 1);
    if (session == NULL || session->process != process) CloseHandle(process);
    return ok ? 0 : -1;
}

PTY_EXPORT int64_t ps_pty_kill_group(int64_t pid, int64_t sig) {
    ConptySession *session = session_for_pid(pid);
    (void)sig;
    if (session == NULL) return -1;
    if (session->job != NULL) return TerminateJobObject(session->job, 1) ? 0 : -1;
    if (session->process != NULL) return TerminateProcess(session->process, 1) ? 0 : -1;
    return -1;
}

/* ---- ctypes-twin entries: malloc'd frame out, explicit free ---- */

PTY_EXPORT void *ps_pty_spawn_shim(int64_t cols, int64_t rows, int64_t blob_len, const char *blob, int64_t *out_len) {
    return (void *)spawn_core(cols, rows, blob_len, blob, out_len);
}

PTY_EXPORT void *ps_pty_reap_shim(int64_t *out_len) {
    return (void *)reap_core(out_len);
}

PTY_EXPORT void *ps_pty_read_shim(int64_t master, int64_t bufsize, int64_t *out_len) {
    return (void *)read_core(master, bufsize, out_len);
}

PTY_EXPORT void ps_pty_free(void *frame) {
    free(frame);
}
