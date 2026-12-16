/* tui terminal shim: raw mode, screen size, key reads (issue #1865).
   Key reads parse escape sequences in C and return small int keycodes:
   printable ascii as itself; 1000 up, 1001 down, 1002 right, 1003 left;
   1004 enter, 1005 esc, -1 eof. The alternate screen and the line-diff
   rendering stay Python-side: they are plain stdout writes. */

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
#endif

#ifdef PS_TUI_STUB

void ps_tui_enter_raw(void) {}
void ps_tui_exit_raw(void) {}
long ps_tui_width(void) { return 80; }
long ps_tui_height(void) { return 24; }
long ps_tui_read_key(void) { return -1; }
long ps_tui_poll_key(long ms) { (void)ms; return 0; }

#else

static struct termios ps_tui_saved;
static int ps_tui_have_saved = 0;

void ps_tui_enter_raw(void) {
    struct termios raw;
    tcgetattr(0, &ps_tui_saved);
    ps_tui_have_saved = 1;
    raw = ps_tui_saved;
    raw.c_lflag &= ~(ICANON | ECHO);
    raw.c_cc[VMIN] = 1;
    raw.c_cc[VTIME] = 0;
    tcsetattr(0, TCSAFLUSH, &raw);
}

void ps_tui_exit_raw(void) {
    if (ps_tui_have_saved) tcsetattr(0, TCSAFLUSH, &ps_tui_saved);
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

static long ps_tui_key_of(unsigned char c) {
    if (c != 0x1b) {
        if (c == '\r' || c == '\n') return 1004;
        return c;
    }
    unsigned char seq[2];
    if (read(0, &seq[0], 1) != 1) return 1005;
    if (read(0, &seq[1], 1) != 1) return 1005;
    if (seq[0] == '[') {
        if (seq[1] == 'A') return 1000;
        if (seq[1] == 'B') return 1001;
        if (seq[1] == 'C') return 1002;
        if (seq[1] == 'D') return 1003;
    }
    return 1005;
}

long ps_tui_read_key(void) {
    unsigned char c;
    long n = (long)read(0, &c, 1);
    if (n <= 0) return -1;
    return ps_tui_key_of(c);
}

/* poll_key(ms): the animation-loop read — 0 on timeout, the keycode when
   input interrupts within the frame. */
long ps_tui_poll_key(long ms) {
    struct pollfd pfd;
    pfd.fd = 0;
    pfd.events = POLLIN;
    pfd.revents = 0;
    int ready = poll(&pfd, 1, (int)ms);
    if (ready <= 0) return 0;
    unsigned char c;
    long n = (long)read(0, &c, 1);
    if (n <= 0) return -1;
    return ps_tui_key_of(c);
}
#endif
