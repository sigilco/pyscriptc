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
void ps_tui_enter_screen(void) {}
void ps_tui_exit_screen(void) {}
long ps_tui_width(void) { return 80; }
long ps_tui_height(void) { return 24; }
long ps_tui_read_byte(void) { return -1; }
long ps_tui_poll_byte(long ms) { (void)ms; return -2; }

#else

static struct termios ps_tui_saved;
static volatile sig_atomic_t ps_tui_have_saved = 0;
static volatile sig_atomic_t ps_tui_screen_active = 0;
static int ps_tui_wake_fds[2] = {-1, -1};
static struct sigaction ps_tui_old_winch;
static int ps_tui_have_old_winch = 0;

#define PS_TUI_FATAL_COUNT 4
static const int ps_tui_fatal_sigs[PS_TUI_FATAL_COUNT] = {SIGHUP, SIGINT, SIGQUIT, SIGTERM};
static struct sigaction ps_tui_old_fatal[PS_TUI_FATAL_COUNT];
static int ps_tui_have_old_fatal[PS_TUI_FATAL_COUNT] = {0, 0, 0, 0};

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

void ps_tui_enter_screen(void) {
    ps_tui_screen_active = 1;
}

void ps_tui_exit_screen(void) {
    ps_tui_screen_active = 0;
}

static int ps_tui_fatal_index(int sig) {
    int i;
    for (i = 0; i < PS_TUI_FATAL_COUNT; i++) {
        if (ps_tui_fatal_sigs[i] == sig) return i;
    }
    return -1;
}

/* Fatal terminal signals are process-lifecycle events, not input. Restore
   the saved mode first, then restore the prior disposition and redeliver so
   the exit status and any outer handler still mean the original signal. */
static void ps_tui_on_fatal(int sig) {
    static const char screen_tail[] = "\x1b[?25h\x1b[?1049l";
    int index;
    if (ps_tui_screen_active) {
        const char *p = screen_tail;
        size_t left = sizeof(screen_tail) - 1;
        ps_tui_screen_active = 0;
        while (left > 0) {
            long n = (long)write(1, p, left);
            if (n <= 0) break;
            p += n;
            left -= (size_t)n;
        }
    }
    if (ps_tui_have_saved) {
        (void)tcsetattr(0, TCSAFLUSH, &ps_tui_saved);
        ps_tui_have_saved = 0;
    }
    index = ps_tui_fatal_index(sig);
    if (index >= 0 && ps_tui_have_old_fatal[index]) {
        (void)sigaction(sig, &ps_tui_old_fatal[index], 0);
    }
    /* The delivering signal is blocked for the lifetime of this handler
       unless SA_NODEFER was set. Unblock it before redelivery; otherwise the
       fatal signal only becomes pending and the fallback _exit below would
       turn signal death into exit status 128+sig. */
    {
        sigset_t unblock;
        sigemptyset(&unblock);
        sigaddset(&unblock, sig);
        (void)sigprocmask(SIG_UNBLOCK, &unblock, 0);
    }
    (void)kill(getpid(), sig);
    _exit(128 + sig);
}

static void ps_tui_install_fatal(void) {
    struct sigaction sa;
    struct sigaction old;
    int i;
    if (!ps_tui_have_saved) return;
    sa.sa_handler = ps_tui_on_fatal;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;
    for (i = 0; i < PS_TUI_FATAL_COUNT; i++) {
        if (ps_tui_have_old_fatal[i]) continue;
        if (sigaction(ps_tui_fatal_sigs[i], 0, &old) != 0) continue;
        if (old.sa_handler == SIG_IGN) continue;
        if (sigaction(ps_tui_fatal_sigs[i], &sa, &ps_tui_old_fatal[i]) == 0) {
            ps_tui_have_old_fatal[i] = 1;
        }
    }
}

static void ps_tui_restore_fatal(void) {
    int i;
    for (i = 0; i < PS_TUI_FATAL_COUNT; i++) {
        if (ps_tui_have_old_fatal[i]) {
            (void)sigaction(ps_tui_fatal_sigs[i], &ps_tui_old_fatal[i], 0);
            ps_tui_have_old_fatal[i] = 0;
        }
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

    ps_tui_install_fatal();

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
    /* Resize/application wake first, then termios. Fatal hooks stay armed
       until after the mode restore so a concurrent fatal signal cannot leave
       the terminal half-restored. */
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
    ps_tui_restore_fatal();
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
