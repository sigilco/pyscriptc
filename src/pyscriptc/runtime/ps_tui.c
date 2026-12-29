/* tui terminal shim: raw mode, screen size and byte reads (issue #1865).
   Input decoding stays Python-side in tui.input, so terminal protocol
   policy is testable in both worlds instead of frozen into this host shim.
   The alternate screen and the line-diff rendering are plain stdout writes. */

/* termios and the TIOCGWINSZ ioctl are POSIX-only. Windows and wasm32-wasi
   compile the same units into every program, so the seam degrades to stubs
   there: raw mode is a no-op, the size answers the 80x24 default and key
   reads answer eof. The honest POSIX behavior is unchanged. */
#if defined(_WIN32) || defined(__wasi__) || defined(__EMSCRIPTEN__)
#define PS_TUI_STUB 1
#endif

#ifndef PS_TUI_STUB
#include <termios.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <poll.h>
#include <signal.h>
#include <errno.h>
#include <fcntl.h>
#endif

#ifdef PS_TUI_STUB

void ps_tui_enter_raw(void) {}
void ps_tui_exit_raw(void) {}
void ps_tui_wake(void) {}
long ps_tui_width(void) { return 80; }
long ps_tui_height(void) { return 24; }
long ps_tui_read_byte(void) { return -1; }
long ps_tui_poll_byte(long ms) { (void)ms; return -2; }

#else

static struct termios ps_tui_saved;
static int ps_tui_have_saved = 0;
static int ps_tui_wake_fds[2] = {-1, -1};
static struct sigaction ps_tui_old_winch;
static int ps_tui_have_old_winch = 0;

/* The wake pipe is the host lifecycle seam: SIGWINCH cannot be decoded from
   the input byte stream, so wake bytes surface out-of-band. Ordinary signal
   bytes mean resize (256); byte 165 is the application wake (257). Values
   0-255 remain input. One byte is consumed per readiness notification so a
   resize and an application wake cannot swallow each other. */
static void ps_tui_on_winch(int sig) {
    (void)sig;
    if (ps_tui_wake_fds[1] >= 0) {
        unsigned char b = 1;
        (void)write(ps_tui_wake_fds[1], &b, 1);
    }
}

void ps_tui_wake(void) {
    if (ps_tui_wake_fds[1] >= 0) {
        unsigned char b = 165;
        (void)write(ps_tui_wake_fds[1], &b, 1);
    }
}

void ps_tui_enter_raw(void) {
    struct termios raw;
    if (tcgetattr(0, &ps_tui_saved) == 0) {
        ps_tui_have_saved = 1;
        raw = ps_tui_saved;
        raw.c_lflag &= ~(ICANON | ECHO);
        raw.c_cc[VMIN] = 1;
        raw.c_cc[VTIME] = 0;
        tcsetattr(0, TCSAFLUSH, &raw);
    }

    if (ps_tui_wake_fds[0] < 0 && pipe(ps_tui_wake_fds) == 0) {
        int flags0 = fcntl(ps_tui_wake_fds[0], F_GETFL, 0);
        int flags1 = fcntl(ps_tui_wake_fds[1], F_GETFL, 0);
        if (flags0 >= 0) fcntl(ps_tui_wake_fds[0], F_SETFL, flags0 | O_NONBLOCK);
        if (flags1 >= 0) fcntl(ps_tui_wake_fds[1], F_SETFL, flags1 | O_NONBLOCK);
        struct sigaction sa;
        sa.sa_handler = ps_tui_on_winch;
        sigemptyset(&sa.sa_mask);
        sa.sa_flags = 0;
        if (sigaction(SIGWINCH, &sa, &ps_tui_old_winch) == 0) ps_tui_have_old_winch = 1;
    }
}

void ps_tui_exit_raw(void) {
    /* Inverse order of enter: signal hook and wake pipe first, termios last. */
    if (ps_tui_have_old_winch) {
        sigaction(SIGWINCH, &ps_tui_old_winch, 0);
        ps_tui_have_old_winch = 0;
    }
    if (ps_tui_wake_fds[0] >= 0) {
        close(ps_tui_wake_fds[0]);
        close(ps_tui_wake_fds[1]);
        ps_tui_wake_fds[0] = -1;
        ps_tui_wake_fds[1] = -1;
    }
    if (ps_tui_have_saved) {
        tcsetattr(0, TCSAFLUSH, &ps_tui_saved);
        ps_tui_have_saved = 0;
    }
}

long ps_tui_width(void) {
    struct winsize ws;
    if (ioctl(1, TIOCGWINSZ, &ws) == 0) return ws.ws_col;
    return 80;
}

long ps_tui_height(void) {
    struct winsize ws;
    if (ioctl(1, TIOCGWINSZ, &ws) == 0) return ws.ws_row;
    return 24;
}

static unsigned char ps_tui_input[1024];
static long ps_tui_input_pos = 0;
static long ps_tui_input_len = 0;

/* 0 means stdin is ready, -1 error/eof, -2 timeout, 256 a resize wake and
   257 an application wake. */
static long ps_tui_wait_input(long ms) {
    struct pollfd pfds[2];
    pfds[0].fd = 0;
    pfds[0].events = POLLIN;
    pfds[0].revents = 0;
    pfds[1].fd = ps_tui_wake_fds[0];
    pfds[1].events = POLLIN;
    pfds[1].revents = 0;
    nfds_t count = pfds[1].fd >= 0 ? 2 : 1;
    int ready = poll(pfds, count, (int)ms);
    if (ready < 0) {
        if (errno == EINTR) return ps_tui_wait_input(ms);
        return -1;
    }
    if (ready == 0) return -2;
    if (count == 2 && (pfds[1].revents & POLLIN)) {
        unsigned char b = 0;
        long n = (long)read(pfds[1].fd, &b, 1);
        if (n == 1) return b == 165 ? 257 : 256;
    }
    if (pfds[0].revents & (POLLIN | POLLHUP | POLLERR)) return 0;
    return -1;
}

long ps_tui_read_byte(void) {
    if (ps_tui_input_pos >= ps_tui_input_len) {
        long ready = ps_tui_wait_input(-1);
        if (ready == 256 || ready == 257) return ready;
        if (ready < 0) return -1;
        long n = (long)read(0, ps_tui_input, sizeof(ps_tui_input));
        if (n <= 0) return -1;
        ps_tui_input_pos = 0;
        ps_tui_input_len = n;
    }
    unsigned char c = ps_tui_input[ps_tui_input_pos];
    ps_tui_input_pos += 1;
    return (long)c;
}

/* poll_byte(ms): -2 on timeout, -1 on eof, 256 on resize, otherwise the
   byte itself. Zero is a valid input byte, so unlike the legacy key poll it
   cannot be the timeout sentinel. */
long ps_tui_poll_byte(long ms) {
    if (ps_tui_input_pos < ps_tui_input_len) return ps_tui_read_byte();
    long ready = ps_tui_wait_input(ms);
    if (ready == 256 || ready == 257) return ready;
    if (ready == -2) return -2;
    if (ready < 0) return -1;
    return ps_tui_read_byte();
}

#endif
