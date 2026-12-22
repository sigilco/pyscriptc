/* logging: the script subset of the logging module.

A Logger is `{ PsBuf name }`, mirroring the class layout the compiler
emits: the name is a PsBuf (16 bytes). getLogger records the name, and
every record call writes one line to stderr.

With no handler configured, CPython records fall through to the last-resort
stderr handler, whose format is the bare message. The default root level is
WARNING, so debug and info stay silent and warning and above print.
*/

#include "ps_rt.h"

#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    uint64_t rc;
    PsBuf name;
} PsLogger;

/* Level thresholds, mirroring the logging module's numeric order. */
enum { PS_LOG_DEBUG = 10, PS_LOG_INFO = 20, PS_LOG_WARNING = 30, PS_LOG_ERROR = 40, PS_LOG_CRITICAL = 50 };

void ps_log_new(int64_t n, const char *name, PsLogger *out) {
    out->name.len = n;
    out->name.data = ps_str_backing(n + 1);
    if (n > 0) {
        memcpy(out->name.data, name, (size_t)n);
    }
    out->name.data[n] = '\0';
}

PsLogger *ps_log_new_ptr(int64_t n, const char *name) {
    PsLogger *out = ps_alloc((int64_t)sizeof(PsLogger));
    ps_log_new(n, name, out);
    return out;
}

static void ps_log_emit(int64_t n, const char *msg) {
    ps_stderr_write(n, msg);
    ps_stderr_write(1, "\n");
}

/* basicConfig state: the first call wins, mirroring CPython's no-op once
   the root logger carries a handler. level -1 leaves the threshold, an
   empty format leaves the bare-message shape. */
static int64_t ps_log_root_level = PS_LOG_WARNING;
static char ps_log_format[1024];
static int64_t ps_log_format_len = 0;
static int ps_log_configured = 0;

void ps_log_basic_config(int64_t level, int64_t fmtn, const char *fmt) {
    if (ps_log_configured) {
        return;
    }
    ps_log_configured = 1;
    if (level >= 0) {
        ps_log_root_level = level;
    }
    if (fmtn > 0) {
        int64_t take = fmtn < 1023 ? fmtn : 1023;
        memcpy(ps_log_format, fmt, (size_t)take);
        ps_log_format[take] = '\0';
        ps_log_format_len = take;
    }
}

/* CPython's module-level convenience calls run an implicit basicConfig the
   first time one crosses: the root logger gains a handler at WARNING with
   BASIC_FORMAT, and every later record — island or native — prints through
   it. The island replicates the implicit call itself; this marks the native
   side so the two worlds stay one configuration. */
void ps_log_implicit_config(void) {
    if (ps_log_configured) {
        return;
    }
    ps_log_basic_config(PS_LOG_WARNING, 34, "%(levelname)s:%(name)s:%(message)s");
}

/* The island mirror reads what basicConfig recorded so the module-level
   calls can apply it to the embedded interpreter's root logger. */
int ps_log_config_state(int64_t *level, const char **fmt, int64_t *fmtlen) {
    if (!ps_log_configured) {
        return 0;
    }
    *level = ps_log_root_level;
    *fmt = ps_log_format_len > 0 ? ps_log_format : NULL;
    *fmtlen = ps_log_format_len;
    return 1;
}

static void ps_log_piece(int64_t n, const char *s) {
    if (n > 0) {
        ps_stderr_write(n, s);
    }
}

/* CPython's default asctime: 2026-12-14 00:31:42,123 in local time. */
static void ps_log_asctime(void) {
    struct timespec ts;
    struct tm tmv;
    char buf[32];
    clock_gettime(CLOCK_REALTIME, &ts);
    time_t sec = ts.tv_sec;
    ps_localtime_r(&sec, &tmv);
    strftime(buf, sizeof(buf), "%Y-%m-%d %H:%M:%S", &tmv);
    ps_stderr_write((int64_t)strlen(buf), buf);
    char ms[8];
    int64_t len = 0;
    ms[len++] = ',';
    int64_t msec = ts.tv_nsec / 1000000;
    ms[len++] = (char)('0' + (msec / 100) % 10);
    ms[len++] = (char)('0' + (msec / 10) % 10);
    ms[len++] = (char)('0' + msec % 10);
    ms[len] = '\0';
    ps_stderr_write(len, ms);
}

/* The record format interpolates the keys the compile-time validation
   admitted: levelname, name, message, asctime, with %% as a literal. */
static void ps_log_emit_fmt(const PsLogger *logger, int64_t level, const char *levelname, int64_t n, const char *msg) {
    (void)level;
    if (!ps_log_configured) {
        ps_log_emit(n, msg);
        return;
    }
    int64_t i = 0;
    int64_t run = 0;
    while (i < ps_log_format_len) {
        if (ps_log_format[i] == '%' && i + 1 < ps_log_format_len) {
            if (ps_log_format[i + 1] == '%') {
                ps_log_piece(i - run, ps_log_format + run);
                ps_stderr_write(1, "%");
                i += 2;
                run = i;
                continue;
            }
            if (ps_log_format[i + 1] == '(') {
                const char *close = strchr(ps_log_format + i + 2, ')');
                if (close != NULL && close + 1 < ps_log_format + ps_log_format_len && close[1] == 's') {
                    int64_t keylen = (int64_t)(close - (ps_log_format + i + 2));
                    const char *key = ps_log_format + i + 2;
                    ps_log_piece(i - run, ps_log_format + run);
                    if (keylen == 9 && memcmp(key, "levelname", 9) == 0) {
                        ps_stderr_write((int64_t)strlen(levelname), levelname);
                    } else if (keylen == 4 && memcmp(key, "name", 4) == 0) {
                        ps_log_piece(logger->name.len, logger->name.data);
                    } else if (keylen == 7 && memcmp(key, "message", 7) == 0) {
                        ps_log_piece(n, msg);
                    } else if (keylen == 7 && memcmp(key, "asctime", 7) == 0) {
                        ps_log_asctime();
                    }
                    i = (int64_t)(close - ps_log_format) + 2;
                    run = i;
                    continue;
                }
            }
        }
        i++;
    }
    ps_log_piece(ps_log_format_len - run, ps_log_format + run);
    ps_stderr_write(1, "\n");
}

static int ps_log_enabled(int64_t level) {
    /* debug(10) and info(20) stay silent at the default WARNING threshold;
       basicConfig(level=...) moves the line. */
    return level >= ps_log_root_level;
}

void ps_log_debug(const PsLogger *logger, int64_t n, const char *msg) {
    if (ps_log_enabled(PS_LOG_DEBUG)) {
        ps_log_emit_fmt(logger, PS_LOG_DEBUG, "DEBUG", n, msg);
    }
}

void ps_log_info(const PsLogger *logger, int64_t n, const char *msg) {
    if (ps_log_enabled(PS_LOG_INFO)) {
        ps_log_emit_fmt(logger, PS_LOG_INFO, "INFO", n, msg);
    }
}

void ps_log_warning(const PsLogger *logger, int64_t n, const char *msg) {
    if (ps_log_enabled(PS_LOG_WARNING)) {
        ps_log_emit_fmt(logger, PS_LOG_WARNING, "WARNING", n, msg);
    }
}

void ps_log_error(const PsLogger *logger, int64_t n, const char *msg) {
    if (ps_log_enabled(PS_LOG_ERROR)) {
        ps_log_emit_fmt(logger, PS_LOG_ERROR, "ERROR", n, msg);
    }
}

void ps_log_critical(const PsLogger *logger, int64_t n, const char *msg) {
    if (ps_log_enabled(PS_LOG_CRITICAL)) {
        ps_log_emit_fmt(logger, PS_LOG_CRITICAL, "CRITICAL", n, msg);
    }
}

void ps_log_exception(const PsLogger *logger, int64_t n, const char *msg) {
    /* Without a live traceback the record text is the message, the same
       line CPython's last-resort handler prints before the traceback. */
    if (ps_log_enabled(PS_LOG_ERROR)) {
        ps_log_emit_fmt(logger, PS_LOG_ERROR, "ERROR", n, msg);
    }
}
