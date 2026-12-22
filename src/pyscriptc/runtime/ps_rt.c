/* Small runtime linked beside emitted LLVM.

Lists and dicts are pointers, so assignment shares the buffer the way Python
does. A try runs its body as a callback: setjmp stays in ps_try_call, whose
frame is still live if the body raises. Arithmetic overflow stays an LLVM trap.
*/

#include "ps_rt.h"
#include <unistd.h>
#include "ps_rc.h"
#include "ps_case.c"

#include <float.h>
#include <limits.h>
#include <math.h>
#include <pthread.h>
#include <errno.h>
#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct PsJmp {
    ps_sigjmp_buf buf;
    struct PsJmp *prev;
} PsJmp;

static _Thread_local PsJmp *ps_top;
static _Thread_local PsExc *ps_current;
/* The empty backing is an immortal heap object like the compile-time
   constants: the rc word leads, the NUL byte answers at data - 8 + 8. */
char ps_empty_backing[16] = {'\xff', '\xff', '\xff', '\xff', 1, 0, 0, 0x80, 0};

/* Free list for the jump slots. A `try` runs once per loop iteration in hot
code (a generator's `for` body is a try), so the slot allocation must not be
a malloc/free pair per iteration: the free list reuses the last slot in
amortized constant time. Slots are thread-local and never freed back to the
heap, so a deep nesting peak sets the high-water mark. */
static _Thread_local PsJmp *ps_jmp_free;

/* Parent chain for the builtin codes (E2 M2): a parent always has a smaller
code than its children, so the walk towards zero ends at the root. User
codes (>= PS_USER_BASE) register their parent and name at module init
through ps_exc_register. */
static const int32_t ps_exc_parent[PS_USER_BASE] = {
    0,                       /* unused index 0: the root's parent */
    0,                       /* BaseException: the root */
    PS_BASEEXCEPTION,        /* BaseExceptionGroup */
    PS_BASEEXCEPTIONGROUP,   /* ExceptionGroup */
    PS_BASEEXCEPTION,        /* GeneratorExit */
    PS_BASEEXCEPTION,        /* KeyboardInterrupt */
    PS_BASEEXCEPTION,        /* SystemExit */
    PS_BASEEXCEPTION,        /* Exception */
    PS_EXCEPTION,            /* ArithmeticError */
    PS_ARITHMETICERROR,      /* FloatingPointError */
    PS_ARITHMETICERROR,      /* OverflowError */
    PS_ARITHMETICERROR,      /* ZeroDivisionError */
    PS_EXCEPTION,            /* AssertionError */
    PS_EXCEPTION,            /* AttributeError */
    PS_EXCEPTION,            /* BufferError */
    PS_EXCEPTION,            /* EOFError */
    PS_EXCEPTION,            /* ImportError */
    PS_IMPORTERROR,          /* ModuleNotFoundError */
    PS_EXCEPTION,            /* LookupError */
    PS_LOOKUPERROR,          /* IndexError */
    PS_LOOKUPERROR,          /* KeyError */
    PS_EXCEPTION,            /* MemoryError */
    PS_EXCEPTION,            /* NameError */
    PS_NAMEERROR,            /* UnboundLocalError */
    PS_EXCEPTION,            /* OSError */
    PS_OSERROR,              /* BlockingIOError */
    PS_OSERROR,              /* ChildProcessError */
    PS_OSERROR,              /* ConnectionError */
    PS_CONNECTIONERROR,      /* BrokenPipeError */
    PS_CONNECTIONERROR,      /* ConnectionAbortedError */
    PS_CONNECTIONERROR,      /* ConnectionRefusedError */
    PS_CONNECTIONERROR,      /* ConnectionResetError */
    PS_OSERROR,              /* FileExistsError */
    PS_OSERROR,              /* FileNotFoundError */
    PS_OSERROR,              /* InterruptedError */
    PS_OSERROR,              /* IsADirectoryError */
    PS_OSERROR,              /* NotADirectoryError */
    PS_OSERROR,              /* PermissionError */
    PS_OSERROR,              /* ProcessLookupError */
    PS_OSERROR,              /* TimeoutError */
    PS_EXCEPTION,            /* ReferenceError */
    PS_EXCEPTION,            /* RuntimeError */
    PS_RUNTIMEERROR,         /* NotImplementedError */
    PS_RUNTIMEERROR,         /* RecursionError */
    PS_EXCEPTION,            /* StopAsyncIteration */
    PS_EXCEPTION,            /* StopIteration */
    PS_EXCEPTION,            /* SyntaxError */
    PS_SYNTAXERROR,          /* IndentationError */
    PS_INDENTATIONERROR,     /* TabError */
    PS_EXCEPTION,            /* SystemError */
    PS_EXCEPTION,            /* TypeError */
    PS_EXCEPTION,            /* ValueError */
    PS_VALUEERROR,           /* UnicodeError */
    PS_UNICODEERROR,         /* UnicodeDecodeError */
    PS_UNICODEERROR,         /* UnicodeEncodeError */
    PS_UNICODEERROR,         /* UnicodeTranslateError */
    PS_EXCEPTION,            /* Warning */
    PS_WARNING,              /* BytesWarning */
    PS_WARNING,              /* DeprecationWarning */
    PS_WARNING,              /* EncodingWarning */
    PS_WARNING,              /* FutureWarning */
    PS_WARNING,              /* ImportWarning */
    PS_WARNING,              /* PendingDeprecationWarning */
    PS_WARNING,              /* ResourceWarning */
    PS_WARNING,              /* RuntimeWarning */
    PS_WARNING,              /* SyntaxWarning */
    PS_WARNING,              /* UnicodeWarning */
    PS_WARNING,              /* UserWarning */
};

/* Class names for the builtin codes, indexed by code. Index 0 is unused. */
static const char *const ps_exc_names[PS_USER_BASE] = {
    NULL,
    "BaseException",
    "BaseExceptionGroup",
    "ExceptionGroup",
    "GeneratorExit",
    "KeyboardInterrupt",
    "SystemExit",
    "Exception",
    "ArithmeticError",
    "FloatingPointError",
    "OverflowError",
    "ZeroDivisionError",
    "AssertionError",
    "AttributeError",
    "BufferError",
    "EOFError",
    "ImportError",
    "ModuleNotFoundError",
    "LookupError",
    "IndexError",
    "KeyError",
    "MemoryError",
    "NameError",
    "UnboundLocalError",
    "OSError",
    "BlockingIOError",
    "ChildProcessError",
    "ConnectionError",
    "BrokenPipeError",
    "ConnectionAbortedError",
    "ConnectionRefusedError",
    "ConnectionResetError",
    "FileExistsError",
    "FileNotFoundError",
    "InterruptedError",
    "IsADirectoryError",
    "NotADirectoryError",
    "PermissionError",
    "ProcessLookupError",
    "TimeoutError",
    "ReferenceError",
    "RuntimeError",
    "NotImplementedError",
    "RecursionError",
    "StopAsyncIteration",
    "StopIteration",
    "SyntaxError",
    "IndentationError",
    "TabError",
    "SystemError",
    "TypeError",
    "ValueError",
    "UnicodeError",
    "UnicodeDecodeError",
    "UnicodeEncodeError",
    "UnicodeTranslateError",
    "Warning",
    "BytesWarning",
    "DeprecationWarning",
    "EncodingWarning",
    "FutureWarning",
    "ImportWarning",
    "PendingDeprecationWarning",
    "ResourceWarning",
    "RuntimeWarning",
    "SyntaxWarning",
    "UnicodeWarning",
    "UserWarning",
};

/* User exception classes register here: the parent code and the class name.
The registry is a fixed table so the emitted module init can fill it without
allocating, and a program never registers more classes than this holds. */
#define PS_USER_EXC_MAX 1024
typedef struct PsUserExc {
    int32_t code;
    int32_t parent;
    const char *name;
    int32_t payload_size;
} PsUserExc;
static PsUserExc ps_user_exc[PS_USER_EXC_MAX];
static int32_t ps_user_exc_n;

_Static_assert(PS_RESERVED_BASE > PS_USER_BASE, "reserved codes sit above user codes");
_Static_assert(PS_TIMEOUT >= PS_GENERATOR_EXIT && PS_TIMEOUT < 0x7FFFFFFF, "reserved codes fit i32");
_Static_assert(PS_QUEUE_FULL == PS_RESERVED_BASE + 5 && PS_QUEUE_FULL < 0x7FFFFFFF, "queue codes follow the coroutine codes");

_Static_assert(sizeof(PsBuf) == 16, "PsBuf must match %ps.str");

/* The class name for a code: the builtin table, then the user registry. */
static const char *ps_exc_name(int code) {
    if (code > 0 && code < PS_USER_BASE) {
        const char *name = ps_exc_names[code];
        if (name != NULL) {
            return name;
        }
    }
    switch (code) {
    case PS_GENERATOR_EXIT:
        return "GeneratorExit";
    case PS_STOP_ASYNC:
        return "StopAsyncIteration";
    case PS_CANCELLED:
        return "CancelledError";
    case PS_TIMEOUT:
        return "TimeoutError";
    case PS_QUEUE_EMPTY:
        return "Empty";
    case PS_QUEUE_FULL:
        return "Full";
    default:
        break;
    }
    if (code >= PS_USER_BASE) {
        int32_t index = code - PS_USER_BASE;
        if (index < ps_user_exc_n && ps_user_exc[index].name != NULL) {
            return ps_user_exc[index].name;
        }
    }
    return "RuntimeError";
}

static PsExc *ps_exc_new(int32_t code) {
    PsExc *e = calloc(1, sizeof(PsExc));
    if (e == NULL) {
        abort();
    }
    e->code = code;
    e->name.data = (char *)ps_exc_name(code);
    e->name.len = (int64_t)strlen(e->name.data);
    e->message.data = calloc(256, 1);
    if (e->message.data == NULL) {
        abort();
    }
    if (code >= PS_USER_BASE) {
        int32_t index = code - PS_USER_BASE;
        if (index < ps_user_exc_n && ps_user_exc[index].payload_size > 0) {
            e->payload = calloc(1, (size_t)ps_user_exc[index].payload_size);
            if (e->payload == NULL) {
                abort();
            }
        }
    }
    return e;
}

/* CPython prints a str message as its repr: quoted, with the escapes.
   The escape engine is ps_repr_str (ps_unicode.c), so the exception
   message, the tuple display and repr() agree byte for byte. */
void ps_report_quoted(PsGrow *g, const PsBuf *msg) {
    PsBuf quoted;
    ps_repr_str(msg->len, msg->data, &quoted);
    ps_grow_add(g, quoted.data, quoted.len);
    ps_str_release(quoted.data);
}

/* The message a KeyError shows: CPython prints its argument as a repr. */
static PsBuf ps_exc_quoted(const PsBuf *msg) {
    PsGrow g;
    PsBuf out;
    ps_grow_init(&g);
    ps_report_quoted(&g, msg);
    ps_grow_finish_str(&g, &out);
    return out;
}

/* The `repr` of a str value: quoted, with the escapes. The tuple display
   calls this for its str fields (CPython's `tuple.__str__` is its repr). */
void ps_repr_quoted(int64_t n, const char *p, PsBuf *out) {
    PsGrow g;
    PsBuf msg;
    msg.len = n;
    msg.data = (char *)p;
    ps_grow_init(&g);
    ps_report_quoted(&g, &msg);
    ps_grow_finish_str(&g, out);
}

static void ps_report_one(PsExc *e) {
    if (e == NULL) {
        fprintf(stderr, "RuntimeError\n");
        return;
    }
    if (e->message.len > 0) {
        if (ps_exc_isa(e->code, PS_KEY) && (e->flags & PS_EXC_FLAG_PREQUOTED) == 0) {
            /* CPython prints a KeyError message as its repr: quoted. */
            PsBuf quoted = ps_exc_quoted(&e->message);
            fprintf(stderr, "%s: %s\n", ps_exc_name(e->code), quoted.data);
            ps_str_release(quoted.data);
        } else {
            fprintf(stderr, "%s: %s\n", ps_exc_name(e->code), e->message.data);
        }
    } else {
        fprintf(stderr, "%s\n", ps_exc_name(e->code));
    }
}

/* Print the current exception the way the last-resort handler does. The
   prefix is an optional line printed first (the thread excepthook shape).
   The caller decides what happens next: the main path exits, a thread
   keeps the process running. */
void ps_report_current(const char *prefix) {
    PsExc *e = ps_current;
    if (prefix != NULL && prefix[0] != '\0') {
        fprintf(stderr, "%s\n", prefix);
    }
    if (e != NULL && e->cause != NULL) {
        ps_report_one(e->cause);
        fprintf(stderr, "The above exception was the direct cause of the following exception.\n");
    }
    ps_report_one(e);
}

/* The last-resort handler's SystemExit rule (#603), the way CPython's
   PyErr_PrintEx splits it: an int value is the process status, a str value is
   written to stderr and the process exits 1, and no value exits 0. No class
   name and no traceback text are printed. A SystemExit subclass follows the
   same rule: the parent chain decides, not the code. */
__attribute__((noinline, noreturn)) static void ps_exit_system_exit(void) {
    PsExc *e = ps_current;
    if (e != NULL && (e->flags & PS_EXC_FLAG_EXIT_STATUS) != 0) {
        ps_thread_join_nondaemon();
        exit((int)e->exit_status);
    }
    if (e != NULL && (e->flags & PS_EXC_FLAG_EXIT_MSG) != 0) {
        if (e->message.len > 0) {
            fwrite(e->message.data, 1, (size_t)e->message.len, stderr);
        }
        /* The newline is written whether or not the value ends in one. */
        fputc('\n', stderr);
        ps_thread_join_nondaemon();
        exit(1);
    }
    ps_thread_join_nondaemon();
    exit(0);
}

/* Deliver ps_current: unwind to the innermost handler, or report and exit. */
__attribute__((noinline, noreturn)) static void ps_deliver(void) {
    if (ps_top == NULL) {
        if (ps_current != NULL && ps_exc_isa(ps_current->code, PS_SYSTEMEXIT)) {
            ps_exit_system_exit();
        }
        ps_report_current(NULL);
        ps_thread_join_nondaemon();
        exit(1);
    }
    ps_siglongjmp(ps_top->buf, PS_RAISED);
}

PsExc *ps_exc_current(void) {
    return ps_current;
}

/* Restore the thread's "currently handled" exception.
   A generator frame keeps one exception of its own: a suspension inside an
   `except` body saves `ps_current` into the frame, and the resume puts it
   back, so a bare `raise` after the resume re-raises the exception the
   handler caught and not whatever the thread handled in between. */
void ps_exc_restore(PsExc *e) {
    ps_current = e;
}

PsExc *ps_exc_make(int32_t code, int64_t n, const char *data) {
    if (code == 0) {
        code = PS_RUNTIME;
    }
    if (n < 0) {
        n = 0;
    }
    size_t take = (size_t)n;
    if (take > 255) {
        take = 255;
    }
    PsExc *e = ps_exc_new(code);
    if (take > 0 && data != NULL) {
        memcpy(e->message.data, data, take);
    }
    e->message.data[take] = '\0';
    e->message.len = (int64_t)take;
    /* `raise SystemExit("bye") from cause` takes this path (a raise-from builds
       a record instead of calling ps_raise_msg): a value was given, so the
       uncaught handler prints it and exits 1. A bare `raise SystemExit from
       cause` passes NULL and still exits 0. */
    if (data != NULL && ps_exc_isa(e->code, PS_SYSTEMEXIT)) {
        e->flags |= PS_EXC_FLAG_EXIT_MSG;
    }
    return e;
}

void ps_exc_set_cause(PsExc *e, PsExc *cause) {
    if (e != NULL) {
        e->cause = cause;
    }
}

/* ExceptionGroup: the payload is a copy of the sub-exception list, so a
   later mutation of the constructor's list argument cannot reach into the
   record (CPython stores a tuple). The copy is a flat array of PsExc* with
   the count in the first slot. */
PsExc *ps_exc_make_group(int32_t code, int64_t mn, const char *mdata, PsSeq *excs) {
    int64_t n = excs != NULL ? excs->len : 0;
    if (n == 0) {
        /* CPython validates at construction: an empty group is a ValueError
           before the record exists. */
        {
            const char *msg = "second argument (exceptions) must be a non-empty sequence";
            ps_raise_msg(PS_VALUE, (int64_t)strlen(msg), msg);
        }
    }
    PsExc *e = ps_exc_make(code, mn, mdata);
    int64_t *slots = malloc((size_t)(n + 1) * sizeof(int64_t));
    if (slots == NULL) {
        abort();
    }
    slots[0] = n;
    for (int64_t i = 0; i < n; i++) {
        void *cell = NULL;
        ps_seq_get(excs, i, &cell);
        slots[i + 1] = (int64_t)cell;
    }
    e->payload = slots;
    return e;
}

/* except* splitting (PEP 654): the matched part of an exception under a
   type filter, with the unmatched remainder written back. A group recurses
   item by item and both sides rebuild as filtered copies of the original
   group records, so the nesting shape is preserved on both sides; the copy
   keeps the original message but its class is recomputed from the contents,
   exactly the way CPython rederives ExceptionGroup vs BaseExceptionGroup
   (a copy holding only Exception-derived items is an ExceptionGroup).
   A non-group input matches whole or not at all; the matched bare exception
   is wrapped in a fresh one-item group with an empty message, the shape
   CPython binds under except*. */
static int32_t ps_exc_star_group_code(PsExc **items, int64_t n) {
    int32_t base = 0;
    for (int64_t i = 0; i < n; i++) {
        if (!ps_exc_isa(items[i]->code, PS_EXCEPTION)) {
            base = 1;
        }
    }
    return base != 0 ? PS_BASEEXCEPTIONGROUP : PS_EXCEPTIONGROUP;
}

static PsExc *ps_exc_group_copy(PsExc *orig, PsExc **items, int64_t n) {
    int32_t code = ps_exc_star_group_code(items, n);
    PsExc *copy = ps_exc_make(code, orig->message.len, orig->message.data);
    int64_t *slots = malloc((size_t)(n + 1) * sizeof(int64_t));
    if (slots == NULL) {
        abort();
    }
    slots[0] = n;
    for (int64_t i = 0; i < n; i++) {
        slots[i + 1] = (int64_t)items[i];
    }
    copy->payload = slots;
    return copy;
}

static int ps_exc_star_match_any(int32_t code, const int32_t *codes, int64_t ncodes) {
    for (int64_t i = 0; i < ncodes; i++) {
        if (ps_exc_isa(code, codes[i])) {
            return 1;
        }
    }
    return 0;
}

static PsExc *ps_exc_star_split_rec(PsExc *e, const int32_t *codes, int64_t ncodes, PsExc **remainder) {
    if (!ps_exc_isa(e->code, PS_BASEEXCEPTIONGROUP)) {
        if (ps_exc_star_match_any(e->code, codes, ncodes)) {
            *remainder = NULL;
            return e;
        }
        *remainder = e;
        return NULL;
    }
    int64_t *slots = (int64_t *)e->payload;
    int64_t n = slots != NULL ? slots[0] : 0;
    PsExc **mitems = malloc((size_t)(n > 0 ? n : 1) * sizeof(PsExc *));
    PsExc **ritems = malloc((size_t)(n > 0 ? n : 1) * sizeof(PsExc *));
    if (mitems == NULL || ritems == NULL) {
        abort();
    }
    int64_t nm = 0;
    int64_t nr = 0;
    for (int64_t i = 0; i < n; i++) {
        PsExc *child_rem = NULL;
        PsExc *child_match = ps_exc_star_split_rec((PsExc *)slots[i + 1], codes, ncodes, &child_rem);
        if (child_match != NULL) {
            mitems[nm++] = child_match;
        }
        if (child_rem != NULL) {
            ritems[nr++] = child_rem;
        }
    }
    PsExc *matched = NULL;
    if (nm > 0) {
        matched = ps_exc_group_copy(e, mitems, nm);
    }
    *remainder = NULL;
    if (nr > 0) {
        *remainder = ps_exc_group_copy(e, ritems, nr);
    }
    free(mitems);
    free(ritems);
    return matched;
}

void ps_exc_star_split(PsExc *e, const int32_t *codes, int64_t ncodes, PsExc **matched, PsExc **remainder) {
    *matched = NULL;
    *remainder = NULL;
    if (e == NULL) {
        return;
    }
    PsExc *rem = NULL;
    PsExc *m = ps_exc_star_split_rec(e, codes, ncodes, &rem);
    if (m != NULL && !ps_exc_isa(m->code, PS_BASEEXCEPTIONGROUP)) {
        /* A bare exception matched whole: the binding wraps it in a fresh
           one-item group with an empty message, its class recomputed the
           same way a split copy is. */
        PsExc *wrap_items[1] = {m};
        int32_t wcode = ps_exc_star_group_code(wrap_items, 1);
        PsExc *wrap = ps_exc_make(wcode, 0, NULL);
        int64_t *slots = malloc(2 * sizeof(int64_t));
        if (slots == NULL) {
            abort();
        }
        slots[0] = 1;
        slots[1] = (int64_t)m;
        wrap->payload = slots;
        m = wrap;
    }
    *matched = m;
    *remainder = rem;
}

/* `.exceptions` on a group reads the copied payload back as a fresh list
   of the same records: mutation of the list cannot reach the record, but
   the items themselves are the identical objects CPython's tuple holds.
   A non-group receiver raises AttributeError the way CPython does. */
PsSeq *ps_exc_group_items(PsExc *e) {
    if (e == NULL || e->payload == NULL || !ps_exc_isa(e->code, PS_BASEEXCEPTIONGROUP)) {
        /* CPython spells the receiver's class: "'ValueError' object has no
           attribute 'exceptions'". */
        const char *ename = e != NULL ? e->name.data : "Exception";
        char msg[128];
        int len = snprintf(msg, sizeof(msg), "'%s' object has no attribute 'exceptions'", ename);
        ps_raise_msg(PS_ATTRIBUTEERROR, (int64_t)len, msg);
    }
    int64_t *slots = (int64_t *)e->payload;
    int64_t n = slots[0];
    PsSeq *s = ps_seq_new((int64_t)sizeof(void *), n);
    for (int64_t i = 0; i < n; i++) {
        ((void **)s->data)[i] = (void *)slots[i + 1];
    }
    return s;
}

void ps_exc_set_payload(PsExc *e, void *payload) {
    if (e != NULL) {
        e->payload = payload;
    }
}

void *ps_exc_payload(PsExc *e) {
    return e != NULL ? e->payload : NULL;
}

__attribute__((noinline, noreturn)) void ps_raise_exc(PsExc *e) {
    if (e == NULL) {
        e = ps_exc_new(PS_RUNTIME);
    }
    ps_current = e;
    ps_deliver();
}

void ps_exc_str(PsExc *e, PsBuf *out) {
    if (e == NULL) {
        out->len = 0;
        out->data = &ps_empty_byte;
        return;
    }
    /* CPython's KeyError shows its argument as a repr: str(KeyError('k'))
       is "'k'", while str(ValueError('k')) is "k". A message that already
       holds the repr (a missing dict key) is left alone. */
    if (ps_exc_isa(e->code, PS_KEY) && e->message.len > 0 && (e->flags & PS_EXC_FLAG_PREQUOTED) == 0) {
        PsBuf quoted = ps_exc_quoted(&e->message);
        *out = quoted;
        return;
    }
    if (ps_exc_isa(e->code, PS_BASEEXCEPTIONGROUP) && e->payload != NULL) {
        /* str(eg) is "msg (N sub-exceptions)": the count of the payload,
           singular for exactly one. */
        int64_t *slots = (int64_t *)e->payload;
        int64_t n = slots[0];
        char num[24];
        snprintf(num, sizeof(num), "%lld", (long long)n);
        size_t need = (size_t)e->message.len + strlen(num) + 32;
        char *buf = ps_str_backing((int64_t)need);
        if (buf == NULL) {
            abort();
        }
        int len = snprintf(buf, need, "%s (%lld sub-exception%s)",
                           e->message.data, (long long)n, n == 1 ? "" : "s");
        out->data = buf;
        out->len = (int64_t)len;
        return;
    }
    /* The message lives in the exception object's plain economy, so the
       answer copies through backing: the program counts what it holds. */
    ps_buf_copy(out, e->message.data, e->message.len);
}

void ps_exc_class(PsExc *e, PsBuf *out) {
    if (e == NULL) {
        out->len = 0;
        out->data = &ps_empty_byte;
        return;
    }
    ps_buf_copy(out, e->name.data, e->name.len);
}

/* CPython repr: Name('message') or Name() when raised without one. */
void ps_exc_repr(PsExc *e, PsBuf *out) {
    if (e == NULL) {
        out->len = 0;
        out->data = &ps_empty_byte;
        return;
    }
    int64_t quoted = e->message.len > 0 ? e->message.len + 2 : 0;
    int64_t n = e->name.len + 2 + quoted;
    char *q = ps_str_backing((int64_t)(n));
    if (q == NULL) {
        abort();
    }
    int64_t at = 0;
    memcpy(q + at, e->name.data, (size_t)e->name.len);
    at += e->name.len;
    memcpy(q + at, "(", 1);
    at += 1;
    if (quoted > 0) {
        memcpy(q + at, "'", 1);
        at += 1;
        memcpy(q + at, e->message.data, (size_t)e->message.len);
        at += e->message.len;
        memcpy(q + at, "'", 1);
        at += 1;
    }
    memcpy(q + at, ")", 1);
    at += 1;
    q[at] = '\0';
    out->len = at;
    out->data = q;
}

/* isinstance(e, Exc) on a caught value: the parent chain decides. */
int32_t ps_exc_isa_value(PsExc *e, int32_t wanted) {
    return e != NULL ? ps_exc_isa(e->code, wanted) : 0;
}

PsSeq *ps_exc_args(PsExc *e) {
    int64_t has = e != NULL && e->message.len > 0 ? 1 : 0;
    PsSeq *s = ps_seq_new((int64_t)sizeof(PsBuf), has);
    if (s == NULL) {
        abort();
    }
    if (has) {
        /* The exception object keeps its message in the plain internal
           economy; the args sequence is a program boundary and owns a
           backing copy. */
        PsBuf arg;
        ps_buf_copy(&arg, e->message.data, e->message.len);
        ps_seq_set(s, 0, &arg);
    }
    return s;
}

__attribute__((noinline, noreturn)) void ps_raise(int32_t code) {
    if (code == 0) {
        code = PS_RUNTIME;
    }
    /* A fresh record every time: reusing the pending one would carry the
       previous message into an exception raised without one. */
    ps_current = ps_exc_new(code);
    ps_deliver();
}

__attribute__((noinline, noreturn)) void ps_raise_code(int32_t code) {
    if (code == 0) {
        code = PS_RUNTIME;
    }
    ps_current = ps_exc_new(code);
    ps_deliver();
}

__attribute__((noinline, noreturn)) void ps_reraise(void) {
    if (ps_current == NULL) {
        ps_current = ps_exc_new(PS_RUNTIME);
    }
    ps_deliver();
}

int32_t ps_exc_code(void) {
    return ps_current != NULL ? ps_current->code : 0;
}

int32_t ps_exc_isa(int32_t raised, int32_t wanted) {
    int32_t code = raised;
    /* The chain is short (a builtin class is at most five deep), but a
       malformed table must not spin: the walk is bounded by the code space. */
    int32_t guard = PS_USER_BASE + PS_USER_EXC_MAX + 1;
    while (code > 0 && guard-- > 0) {
        if (code == wanted) {
            return 1;
        }
        /* The reserved range sits above PS_USER_BASE, so this walk checks
           it first: a reserved code would otherwise fall into the user
           branch and read a registry index it never registered. */
        if (code >= PS_RESERVED_BASE) {
            /* A reserved code walks its CPython parent: the reserved
               GeneratorExit (the close protocol raises it into the frame)
               rides the builtin GeneratorExit, so `except GeneratorExit`
               and `except BaseException` both match it; the queue
               exceptions stay plain Exceptions. */
            if (code == PS_GENERATOR_EXIT) {
                code = PS_GENERATOREXIT;
            } else if (code == PS_CANCELLED) {
                /* CPython derives asyncio.CancelledError from BaseException
                   since 3.8, not Exception: `except Exception` must not
                   swallow a cancellation. */
                code = PS_BASEEXCEPTION;
            } else {
                code = PS_EXCEPTION;
            }
            continue;
        }
        if (code >= PS_USER_BASE) {
            /* A user class: its parent is in the registry. */
            int32_t index = code - PS_USER_BASE;
            if (index >= ps_user_exc_n) {
                return 0;
            }
            code = ps_user_exc[index].parent;
            continue;
        }
        if (code == PS_BASEEXCEPTIONGROUP && raised == PS_EXCEPTIONGROUP) {
            /* ExceptionGroup is the one diamond in the builtin hierarchy:
               CPython bases it on (BaseExceptionGroup, Exception), so its
               MRO runs ExceptionGroup, BaseExceptionGroup, Exception,
               BaseException. The single-parent table cannot spell the dag,
               so the walk takes the MRO turn here: a pure BaseExceptionGroup
               stays outside Exception, matching CPython. */
            code = PS_EXCEPTION;
            continue;
        }
        code = ps_exc_parent[code];
    }
    return 0;
}

/* The synthetic exception layouts of stdmore.py's CLASS_FIELDS: the
   compiler emits the instance record as a plain struct of the fields in
   declaration order - an int field is one i64, a str or bytes field one
   %ps.buf of 16 bytes - so a runtime raise can build the record the field
   reads dereference (#1896). The sizes carry slack over the exact layout;
   the record is zeroed, so a field the raise site does not fill reads as
   the empty value. HTTPError is { i64 status, ps.buf headers, ps.buf body }:
   status at offset 0, exactly 40 bytes. */
static int32_t ps_exc_synthetic_payload_size(const char *name) {
    if (strcmp(name, "HTTPError") == 0) {
        return 64;
    }
    return 0;
}

/* Register a user exception class: its code, its parent code and its name.
   The emitted module init calls this once per user class, so a user class
   matches `except Exception` and `except <its builtin base>` by walking the
   same parent chain the builtins use. */
void ps_exc_register(int32_t code, int32_t parent, const char *name) {
    if (code < PS_USER_BASE || name == NULL) {
        return;
    }
    int32_t index = code - PS_USER_BASE;
    if (index >= PS_USER_EXC_MAX) {
        return;
    }
    if (index >= ps_user_exc_n) {
        ps_user_exc_n = index + 1;
    }
    ps_user_exc[index].code = code;
    ps_user_exc[index].parent = parent;
    ps_user_exc[index].name = name;
    ps_user_exc[index].payload_size = ps_exc_synthetic_payload_size(name);
}

int32_t ps_exc_code_by_name(const char *name) {
    for (int32_t i = 0; i < ps_user_exc_n; i++) {
        if (ps_user_exc[i].name != NULL && strcmp(ps_user_exc[i].name, name) == 0) {
            return ps_user_exc[i].code;
        }
    }
    return 0;
}

/* errno names the OSError subclass CPython raises for it, exactly as the
   exception hierarchy table does: the file errors, the permission pair,
   the connection family and the timeout all map off the errno value, and
   everything else is the plain OSError. */
static int32_t ps_os_error_code(int err) {
    switch (err) {
        case ENOENT:
            return PS_FILENOTFOUNDERROR;
        case EEXIST:
            return PS_FILEEXISTSERROR;
        case EISDIR:
            return PS_ISADIRECTORYERROR;
        case ENOTDIR:
            return PS_NOTADIRECTORYERROR;
        case EACCES:
        case EPERM:
            return PS_PERMISSIONERROR;
        case EINTR:
            return PS_INTERRUPTEDERROR;
        case EPIPE:
            return PS_BROKENPIPEERROR;
        case ECONNREFUSED:
            return PS_CONNECTIONREFUSEDERROR;
        case ECONNRESET:
            return PS_CONNECTIONRESETERROR;
        case ECONNABORTED:
            return PS_CONNECTIONABORTEDERROR;
        case ETIMEDOUT:
            return PS_TIMEOUTERROR;
        case ESRCH:
            return PS_PROCESSLOOKUPERROR;
        case ECHILD:
            return PS_CHILDPROCESSERROR;
        default:
            return PS_OSERROR;
    }
}

/* The OSError raise of a failed syscall: CPython's str is
   `[Errno N] strerror` plus `: 'path'` when the operation named a file.
   The path rides in its repr spelling; a path with a quote in it is the
   rare divergence the ledger holds. */
__attribute__((noreturn)) void ps_raise_os_path(int err, int64_t n, const char *path) {
    char msg[240];
    if (path != NULL) {
        snprintf(msg, sizeof msg, "[Errno %d] %s: '%.*s'", err, strerror(err), (int)n, path);
    } else {
        snprintf(msg, sizeof msg, "[Errno %d] %s", err, strerror(err));
    }
    ps_raise_cstr(ps_os_error_code(err), msg);
}

/* The asyncio connect failure: CPython's stream layer straps the peer
   pair after "Connect call failed", dropping the strerror text the file
   errors carry. */
__attribute__((noreturn)) void ps_raise_os_connect(int err, int64_t n, const char *host, int64_t port) {
    char msg[240];
    snprintf(msg, sizeof msg, "[Errno %d] Connect call failed ('%.*s', %d)", err, (int)n, host, (int)port);
    ps_raise_cstr(ps_os_error_code(err), msg);
}

/* The two-filename spelling (`os.rename` and friends): CPython straps the
   destination after an arrow. */
__attribute__((noreturn)) void ps_raise_os_path2(int err, int64_t an, const char *a, int64_t bn, const char *b) {
    char msg[240];
    snprintf(msg, sizeof msg, "[Errno %d] %s: '%.*s' -> '%.*s'", err, strerror(err), (int)an, a, (int)bn, b);
    ps_raise_cstr(ps_os_error_code(err), msg);
}

/* The construction half of ps_raise_cstr, exposed so a raise site that
   knows exception fields can fill the payload before delivering (#1896):
   ps_raise_cstr is noreturn, so nothing after it can run. */
PsExc *ps_exc_make_cstr(int32_t code, const char *msg) {
    PsExc *e = ps_exc_new(code == 0 ? PS_RUNTIME : code);
    snprintf(e->message.data, 256, "%s", msg);
    e->message.len = (int64_t)strlen(e->message.data);
    return e;
}

__attribute__((noreturn)) void ps_raise_cstr(int32_t code, const char *msg) {
    ps_current = ps_exc_make_cstr(code, msg);
    ps_deliver();
}

typedef int32_t (*ps_try_fn)(void *);

/* `fn` runs the try body. 0 means the body fell through; 1 means it returned.
The longjmp target is this frame, so `fn` must be called before we return.

The jump buffer is installed with `sigsetjmp(buf, 0)`, not with `setjmp`.
POSIX `setjmp` saves the signal mask on every call, which costs about half a
microsecond; `sigsetjmp` with a savemask of 0 saves no mask and costs a few
nanoseconds. The runtime never blocks or unblocks signals around an unwind, so
the mask save buys nothing and dominated the cost of every `try` body: a
generator loop over ten million items spent five seconds in the mask save
alone. */
__attribute__((noinline)) int32_t ps_try_call(ps_try_fn fn, void *env, int32_t *flow) {
    PsJmp *slot = ps_jmp_free;
    if (slot != NULL) {
        ps_jmp_free = slot->prev;
    } else {
        slot = malloc(sizeof(PsJmp));
        if (slot == NULL) {
            abort();
        }
    }
    slot->prev = ps_top;
    ps_top = slot;
    int code = ps_sigsetjmp(slot->buf, 0);
    if (code != 0) {
        PsJmp *cur = ps_top;
        ps_top = cur->prev;
        cur->prev = ps_jmp_free;
        ps_jmp_free = cur;
        return (int32_t)code;
    }
    int32_t status = fn(env);
    PsJmp *cur = ps_top;
    ps_top = cur->prev;
    cur->prev = ps_jmp_free;
    ps_jmp_free = cur;
    *flow = status;
    return 0;
}

/* Run `fn(env)` and catch the Python-level exception it raises. 0 when the
call returned (its status lands in `*status`), 1 when it raised (`*out` then
holds the record, still the thread's current exception). The event loop uses
this to drive a child coroutine that runs on its own: an exception the child
raises must travel to the awaiting parent, not unwind through the loop's C
frame, where no handler lives and the process would report and exit. The
slot joins the same free list ps_try_call uses, so the cost per poll is the
sigsetjmp alone. */
__attribute__((noinline)) int32_t ps_exc_catch(ps_try_fn fn, void *env, int32_t *status, PsExc **out) {
    PsJmp *slot = ps_jmp_free;
    if (slot != NULL) {
        ps_jmp_free = slot->prev;
    } else {
        slot = malloc(sizeof(PsJmp));
        if (slot == NULL) {
            abort();
        }
    }
    slot->prev = ps_top;
    ps_top = slot;
    int code = ps_sigsetjmp(slot->buf, 0);
    if (code != 0) {
        PsJmp *cur = ps_top;
        ps_top = cur->prev;
        cur->prev = ps_jmp_free;
        ps_jmp_free = cur;
        *out = ps_exc_current();
        return 1;
    }
    *status = fn(env);
    PsJmp *cur = ps_top;
    ps_top = cur->prev;
    cur->prev = ps_jmp_free;
    ps_jmp_free = cur;
    return 0;
}

/* --emit binding: the record a raise left at the C ABI edge, waiting for the
   host to translate it. Per thread, like ps_current and the jump stack. */
static _Thread_local PsExc *ps_bind_parked;

/* Drop the parked record. Nothing else in the runtime points at it: the
   guard clears ps_current when it parks, so the record has exactly one
   owner. cause and args are left alone, like every other allocation the
   runtime never frees. */
static void ps_bind_drop(void) {
    PsExc *e = ps_bind_parked;
    if (e == NULL) {
        return;
    }
    ps_bind_parked = NULL;
    free(e->message.data);
    free(e);
}

int32_t ps_bind_guard(ps_try_fn fn, void *env) {
    int32_t status = 0;
    PsExc *e = NULL;
    /* A record the host never picked up belongs to a call that ran outside
       the generated wrapper; it must not fail this one. */
    ps_bind_drop();
    if (ps_exc_catch(fn, env, &status, &e) != 0) {
        ps_bind_parked = e;
        /* The frame that handled the raise is gone with the call, so the
           thread is not inside an exception any more. A later bare `raise`
           must not reuse the record the host is about to translate. */
        ps_current = NULL;
        return 1;
    }
    return 0;
}

int32_t ps_bind_pending(void) {
    return ps_bind_parked != NULL;
}

const char *ps_bind_name(void) {
    return ps_bind_parked != NULL ? ps_bind_parked->name.data : NULL;
}

const char *ps_bind_message(void) {
    return ps_bind_parked != NULL ? ps_bind_parked->message.data : NULL;
}

void ps_bind_clear(void) {
    ps_bind_drop();
}

void ps_raise_msg(int32_t code, int64_t n, const char *data) {
    if (n < 0) {
        n = 0;
    }
    size_t take = (size_t)n;
    if (take > 255) {
        take = 255;
    }
    PsExc *e = ps_exc_new(code == 0 ? PS_RUNTIME : code);
    memcpy(e->message.data, data, take);
    e->message.data[take] = '\0';
    e->message.len = (int64_t)take;
    if (ps_exc_isa(e->code, PS_SYSTEMEXIT)) {
        e->flags |= PS_EXC_FLAG_EXIT_MSG;
    }
    ps_current = e;
    ps_deliver();
}

/* `raise SystemExit(<int>)` (#603). The record keeps the value as its message,
   so str(e) and a caught `e.args` read the digits CPython reads, and as the
   status the uncaught handler exits with. */
__attribute__((noinline, noreturn)) void ps_raise_system_exit(int32_t code, int64_t status) {
    PsExc *e = ps_exc_new(code == 0 ? PS_SYSTEMEXIT : code);
    snprintf(e->message.data, 256, "%lld", (long long)status);
    e->message.len = (int64_t)strlen(e->message.data);
    e->flags |= PS_EXC_FLAG_EXIT_STATUS;
    e->exit_status = status;
    ps_current = e;
    ps_deliver();
}

/* ps_alloc and ps_free are the size-class windowed allocator in
   ps_alloc.c (stage 1 of #2337). Memory from ps_alloc is freed with
   ps_free, never the system free; the reverse never either. */

/* The bump arena for objects that live until the process dies: the dynval
   cell and the map header. Neither is ever freed, so suballocating them out
   of zeroed chunks turns the per-object calloc and registry anchor into a
   pointer bump. Sequence headers left the arena when stage 2 gained the
   proven-nonescaping teardown: a list shell must be ps_free-able. The chunk
   chain is anchored start to start through the global head, so every chunk
   stays reachable at the exit fence by construction and the per-object
   ps_own entry is not owed. Large requests pass through to calloc. */
#define PS_ARENA_CHUNK (1 << 16)
static void *ps_arena_head = NULL;
static pthread_mutex_t ps_arena_lock = PTHREAD_MUTEX_INITIALIZER;
/* Threads share the memory but never the bump state: each thread bumps its
   own cursor, so the per-object allocation stays a plain pointer bump with
   no atomics. The chunk chain links under the lock; a chunk is rare (one
   per 64KiB per thread) and objects inside chunks move freely between
   threads afterwards since nothing is ever freed. */
static _Thread_local char *ps_arena_cur = NULL;
static _Thread_local int64_t ps_arena_left = 0;

void *ps_arena(int64_t n) {
    if (n < 1) {
        n = 1;
    }
    n = (n + 15) & ~(int64_t)15;
    if (n > PS_ARENA_CHUNK / 4) {
        return ps_alloc(n);
    }
    if (n > ps_arena_left) {
        char *chunk = ps_alloc(PS_ARENA_CHUNK);
        pthread_mutex_lock(&ps_arena_lock);
        *(void **)chunk = ps_arena_head;
        ps_arena_head = chunk;
        pthread_mutex_unlock(&ps_arena_lock);
        ps_arena_cur = chunk + 16;
        ps_arena_left = PS_ARENA_CHUNK - 16;
    }
    void *p = ps_arena_cur;
    ps_arena_cur += n;
    ps_arena_left -= n;
    return p;
}

/* The exit registry. The runtime has no refcounts and no GC and the emitted
   IR has no free op, so every sequence and map a program builds lives until
   the process dies. LeakSanitizer flags what is unreachable at exit, and
   whether the last pointer to one of these objects still sits in a register
   or a dead frame's stack slot at the exit fence is timing noise: the same
   binary flapped between a clean run and a ps_seq_new report (11/20 and
   20/20 failure rates in the probe on the dict and nested programs). This
   registry anchors every sequence and map in a global array, so each one is
   reachable at exit by construction and LSan stays silent, without changing
   what a program can observe. Nothing is freed here on purpose: a free would
   orphan the heap cells a sequence's slots point at (the argv string cells
   leaked deterministically the moment the argv list was freed) and could
   race a detached thread still reading the object. */

/* CPython's ZeroDivisionError message names the operation up to 3.13; 3.14
unified them all into "division by zero". The emitted division helpers pass
the variant, and the compiler picks the variant set that matches the running
interpreter (the one the oracle uses). */
__attribute__((noreturn)) void ps_raise_zdi(int32_t variant) {
    const char *msg = NULL;
    switch (variant) {
        case 1:
            msg = "integer division or modulo by zero";
            break;
        case 2:
            msg = "integer modulo by zero";
            break;
        case 3:
            msg = "float division by zero";
            break;
        case 4:
            msg = "float floor division by zero";
            break;
        case 5:
            msg = "float modulo";
            break;
        case 6:
            msg = "0.0 cannot be raised to a negative power";
            break;
        case 7:
            msg = "division by zero";
            break;
        case 8:
            msg = "zero to a negative power";
            break;
        default:
            break;
    }
    if (msg != NULL) {
        ps_raise_cstr(PS_ZERO_DIV, msg);
    }
    ps_raise_code(PS_ZERO_DIV);
}

/* CPython's IndexError message names the container kind. */
static void ps_index_error(const char *what) {
    char msg[64];
    snprintf(msg, sizeof msg, "%s index out of range", what);
    ps_raise_cstr(PS_INDEX, msg);
}

static int64_t ps_index(int64_t len, int64_t i, const char *what) {
    if (i < 0) {
        i += len;
    }
    if (i < 0 || i >= len) {
        ps_index_error(what);
    }
    return i;
}

/* The LSan root set of intentionally live heap objects. Stage 2 still
   leaks escaping objects by design; the root set is how that design stays
   distinguishable from an accidental leak under the sanitizer. Unlike the
   first arena-only registry this set also supports removal: a counted
   object that dies leaves the root set before its memory returns to the
   allocator, so the root cannot go stale or grow with churn. */
#define PS_OWNED_TOMBSTONE ((void *)(uintptr_t)1)

static void **ps_owned_slots;
static size_t ps_owned_cap;
static size_t ps_owned_len;
static size_t ps_owned_tombs;
static pthread_mutex_t ps_owned_lock = PTHREAD_MUTEX_INITIALIZER;

static inline size_t ps_owned_hash(void *obj) {
    uintptr_t x = (uintptr_t)obj;
    x ^= x >> 33;
    x *= (uintptr_t)0xff51afd7ed558ccdull;
    x ^= x >> 33;
    return (size_t)x;
}

static size_t ps_owned_probe(void *obj, int for_insert) {
    size_t at = ps_owned_hash(obj) & (ps_owned_cap - 1);
    size_t first_tomb = SIZE_MAX;
    while (1) {
        void *cur = ps_owned_slots[at];
        if (cur == NULL) {
            return for_insert && first_tomb != SIZE_MAX ? first_tomb : at;
        }
        if (cur == obj) {
            return at;
        }
        if (cur == PS_OWNED_TOMBSTONE && first_tomb == SIZE_MAX) {
            first_tomb = at;
        }
        at = (at + 1) & (ps_owned_cap - 1);
    }
}

static void ps_owned_grow(void) {
    size_t old_cap = ps_owned_cap;
    void **old = ps_owned_slots;
    size_t cap = old_cap == 0 ? 128 : old_cap * 2;
    void **slots = calloc(cap, sizeof(void *));
    if (slots == NULL) {
        abort();
    }
    ps_owned_slots = slots;
    ps_owned_cap = cap;
    ps_owned_len = 0;
    ps_owned_tombs = 0;
    for (size_t i = 0; i < old_cap; i++) {
        void *obj = old[i];
        if (obj != NULL && obj != PS_OWNED_TOMBSTONE) {
            size_t at = ps_owned_probe(obj, 1);
            ps_owned_slots[at] = obj;
            ps_owned_len += 1;
        }
    }
    free(old);
}

/* The anchoring entry the runtime modules that allocate their own heap
   objects call (ps_dyn.c: the dynamic value's cell). Same rule as the
   registry comment above: nothing is freed, the anchor keeps LSan silent. */
void ps_own(void *obj) {
    if (obj == NULL) {
        return;
    }
    pthread_mutex_lock(&ps_owned_lock);
    if (ps_owned_cap == 0 || (ps_owned_len + ps_owned_tombs + 1) * 4 >= ps_owned_cap * 3) {
        ps_owned_grow();
    }
    size_t at = ps_owned_probe(obj, 1);
    if (ps_owned_slots[at] != obj) {
        if (ps_owned_slots[at] == PS_OWNED_TOMBSTONE) {
            ps_owned_tombs -= 1;
        }
        ps_owned_slots[at] = obj;
        ps_owned_len += 1;
    }
    pthread_mutex_unlock(&ps_owned_lock);
}

void ps_disown(void *obj) {
    if (obj == NULL) {
        return;
    }
    pthread_mutex_lock(&ps_owned_lock);
    if (ps_owned_cap != 0) {
        size_t at = ps_owned_probe(obj, 0);
        if (ps_owned_slots[at] == obj) {
            ps_owned_slots[at] = PS_OWNED_TOMBSTONE;
            ps_owned_len -= 1;
            ps_owned_tombs += 1;
        }
    }
    pthread_mutex_unlock(&ps_owned_lock);
}

PsSeq *ps_seq_new_k(int64_t elem, int64_t n, int32_t cell_kind) {
    if (elem <= 0 || n < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    if (n > 0 && (uint64_t)n > UINT64_MAX / (uint64_t)elem) {
        ps_raise_code(PS_OVERFLOW);
    }
    PsSeq *s = ps_alloc((int64_t)sizeof(PsSeq));
    ps_own(s);
    s->rc = ps_rc_new(PS_LAYOUT_LIST);
    s->len = n;
    s->elem = elem;
    s->cap = n;
    s->idx_slots = NULL;
    s->idx_mask = 0;
    s->idx_count = 0;
    s->idx_hashes = NULL;
    s->idx_kind = 0;
    s->cell_kind = cell_kind;
    if (n == 0) {
        s->data = NULL;
        return s;
    }
    s->data = calloc((size_t)n, (size_t)elem);
    if (s->data == NULL) {
        abort();
    }
    return s;
}

PsSeq *ps_seq_new(int64_t elem, int64_t n) {
    /* The untagged legacy entry: scalar cells are the safe default, since
       a missing tag leaks members rather than releasing memory it
       misreads. Emitted code calls ps_seq_new_k with the static element
       kind; runtime-internal creators tag through it as they convert. */
    return ps_seq_new_k(elem, n, 0);
}

int64_t ps_seq_len(PsSeq *s) { return s->len; }

/* Retain the backing of one str/bytes cell copied into a second owning
   container. Scalar cells carry no object reference, so the size test is
   the whole type test the runtime layout has. */
void ps_seq_cell_retain(PsSeq *s, void *cell) {
    if (s->elem == (int64_t)sizeof(PsBuf)) {
        ps_rt_str_retain((char *)((PsBuf *)cell)->data);
    } else if (s->cell_kind == 2 && s->elem == (int64_t)sizeof(void *)) {
        void *shell = *(void **)cell;
        if (shell != NULL) {
            ps_obj_retain(shell);
        }
    }
}

/* The generic object retain: half of the container-store rule for object
   members (arc-port-design.md section 5) - a container increfs what it
   stores. Unlike the release the increment needs no layout dispatch:
   every heap object's rc word is the first member, so the bump is the
   same shape for all of them. */
void ps_obj_retain(void *obj) {
    if (obj == NULL) {
        return;
    }
    uint64_t *word = (uint64_t *)obj;
    if (ps_rc_is_immortal(*word)) {
        return;
    }
    if (ps_rc_threaded()) {
        (void)__atomic_add_fetch(word, 1, __ATOMIC_SEQ_CST);
        return;
    }
    *word += 1;
}

/* The identity-guarded retain for the rebind store: re-storing the same
   object into the slot it already occupies is a semantic no-op - the slot
   owns exactly that reference already, so neither the retain nor the
   release may fire. The release half of the pair guards internally (the
   rebind variants); this helper gives the retain half the same guard, so
   a loop re-executing the same store op on an unchanged object stays
   balanced instead of leaking one reference per iteration. The object is
   a shell whose rc word leads the record, family-agnostic here exactly
   like ps_seq_retain on the shared-layout shells. */
void ps_shell_retain_if_neq(void *old, void *value) {
    if (old != value) {
        ps_obj_retain(value);
    }
}

void ps_seq_retain(PsSeq *s) {
    if (s == NULL || ps_rc_is_immortal(s->rc)) {
        return;
    }
    if (ps_rc_threaded()) {
        (void)__atomic_add_fetch(&s->rc, 1, __ATOMIC_SEQ_CST);
        return;
    }
    s->rc += 1;
}

/* Stage 2's proven-nonescaping list[str] teardown: release one counted
   shell reference. At zero, release the container-owned reference of every
   str/bytes cell, then free the shell and its arrays. The compiler-owned
   iteration alias is counted too: rebinding the source list inside a for
   loop must leave the loop's original sequence alive. */
void ps_seq_release_strs(PsSeq *s) {
    if (s == NULL) {
        return;
    }
    if (ps_rc_is_immortal(s->rc)) {
        return;
    }
    if (ps_rc_threaded()) {
        uint64_t next = __atomic_sub_fetch(&s->rc, 1, __ATOMIC_SEQ_CST);
        if (ps_rc_count(next) != 0) {
            return;
        }
    } else {
        uint32_t count = ps_rc_count(s->rc);
        if (count > 1) {
            s->rc -= 1;
            return;
        }
        if (count == 0) {
            (void)write(2, "release of dead sequence\n", 25);
            abort();
        }
    }
    if (s->elem == (int64_t)sizeof(PsBuf)) {
        char *base = (char *)s->data;
        if (base != NULL) {
            for (int64_t i = 0; i < s->len; i++) {
                PsBuf *cell = (PsBuf *)(base + i * s->elem);
                char *data = (char *)cell->data;
                cell->data = NULL;
                ps_rt_str_release(data);
            }
        }
    }
    free(s->idx_slots);
    free(s->idx_hashes);
    free(s->data);
    ps_disown(s);
    ps_free(s);
}

/* The rebind form: a self-assignment keeps the same container alive, so the
   teardown is a no-op when the old and new sequence pointers agree. */
void ps_seq_release_strs_rebind(PsSeq *s, PsSeq *next) {
    if (s != next) {
        ps_seq_release_strs(s);
    }
}

/* Stage 3's scalar-element variant: the members are inline ints, floats or
   bools, so there is no member walk - the counting discipline is identical
   and the teardown frees the shell and its arrays directly. The compiler
   picks the entry point from the sequence's static element type; mixing
   them up is exactly the unshaped-memory class the layout canary exists to
   catch. */
void ps_seq_release_scalars(PsSeq *s) {
    if (s == NULL) {
        return;
    }
    if (ps_rc_is_immortal(s->rc)) {
        return;
    }
    if (ps_rc_threaded()) {
        uint64_t next = __atomic_sub_fetch(&s->rc, 1, __ATOMIC_SEQ_CST);
        if (ps_rc_count(next) != 0) {
            return;
        }
    } else {
        uint32_t count = ps_rc_count(s->rc);
        if (count > 1) {
            s->rc -= 1;
            return;
        }
        if (count == 0) {
            (void)write(2, "release of dead sequence\n", 25);
            abort();
        }
    }
    free(s->idx_slots);
    free(s->idx_hashes);
    free(s->data);
    ps_disown(s);
    ps_free(s);
}

void ps_seq_release_scalars_rebind(PsSeq *s, PsSeq *next) {
    if (s != next) {
        ps_seq_release_scalars(s);
    }
}

/* Stage 3's generalized teardown: one counted shell reference ends; at
   zero the member walk is driven by the cell_kind tag - scalar cells
   inline, buf cells release their backing, object cells release the
   object recursively through ps_obj_release. */
void ps_seq_release_objects(PsSeq *s) {
    if (s == NULL) {
        return;
    }
    if (ps_rc_is_immortal(s->rc)) {
        return;
    }
    if (ps_rc_threaded()) {
        uint64_t next = __atomic_sub_fetch(&s->rc, 1, __ATOMIC_SEQ_CST);
        if (ps_rc_count(next) != 0) {
            return;
        }
    } else {
        uint32_t count = ps_rc_count(s->rc);
        if (count > 1) {
            s->rc -= 1;
            return;
        }
        if (count == 0) {
            (void)write(2, "release of dead sequence\n", 25);
            abort();
        }
    }
    char *base = (char *)s->data;
    if (base != NULL) {
        if (s->cell_kind == 1 && s->elem == (int64_t)sizeof(PsBuf)) {
            for (int64_t i = 0; i < s->len; i++) {
                PsBuf *cell = (PsBuf *)(base + i * s->elem);
                char *data = (char *)cell->data;
                cell->data = NULL;
                ps_rt_str_release(data);
            }
        } else if (s->cell_kind == 2 && s->elem == (int64_t)sizeof(void *)) {
            for (int64_t i = 0; i < s->len; i++) {
                void *member = ((void **)base)[i];
                ((void **)base)[i] = NULL;
                ps_obj_release(member);
            }
        }
    }
    free(s->idx_slots);
    free(s->idx_hashes);
    free(s->data);
    ps_disown(s);
    ps_free(s);
}

void ps_seq_release_objects_rebind(PsSeq *s, PsSeq *next) {
    if (s != next) {
        ps_seq_release_objects(s);
    }
}

/* The generic object release: dispatch on the rc word's layout id. Every
   refcounted object carries its type identity there (arc-port-design.md
   section 1), which is what makes container-member recursion possible
   without the container knowing the member's static type. Layouts without
   a teardown row yet leak rather than misrelease - the safe direction
   until their increment lands. */
/* The layout descriptor table (step 2 of the layout-descriptor spike):
   one entry per layout id, either a custom walker for the variable-length
   families (seq and map cell arrays are not a fixed field layout) or a
   field descriptor the universal record walker interprets. The table is
   the single dispatch point ps_obj_release consults, so a family joins
   the teardown discipline by registration alone - compiler-emitted user
   class descriptors plug into the same row shape. */
typedef struct {
    uint16_t offset;
    uint8_t kind; /* 0 scalar, 1 str backing, 2 object pointer, 3 borrowed */
    uint8_t pad;
} PsFieldDesc;

typedef struct {
    uint8_t field_count;
    const PsFieldDesc *fields;
} PsLayoutDesc;

typedef void (*PsWalker)(void *);

typedef struct {
    PsWalker custom;
    const PsLayoutDesc *desc;
} PsLayoutEntry;

static const PsFieldDesc ps_iter_fields[] = {
    { (uint16_t)offsetof(PsIter, seq), 2, 0 },
    { (uint16_t)offsetof(PsIter, idx), 0, 0 },
};
static const PsLayoutDesc ps_iter_desc = { 2, ps_iter_fields };

#define PS_LAYOUT_TABLE_SIZE 64
static PsLayoutEntry ps_layouts[PS_LAYOUT_TABLE_SIZE] = {
    [PS_LAYOUT_LIST] = { (PsWalker)ps_seq_release_objects, NULL },
    [PS_LAYOUT_DICT] = { (PsWalker)ps_map_release_objects, NULL },
    [PS_LAYOUT_ITER] = { NULL, &ps_iter_desc },
};

/* The countdown prologue every shell release shares: decrement the count,
   answer whether the object dies on this release. Immortals never count
   down; a zero count is a double-release and trips the dead write. */
static int ps_rc_countdown(uint64_t *word) {
    uint64_t rc = *word;
    if (ps_rc_is_immortal(rc)) {
        return 0;
    }
    if (ps_rc_threaded()) {
        uint64_t next = __atomic_sub_fetch(word, 1, __ATOMIC_SEQ_CST);
        return ps_rc_count(next) == 0;
    }
    uint32_t count = ps_rc_count(rc);
    if (count > 1) {
        *word = rc - 1;
        return 0;
    }
    if (count == 0) {
        (void)write(2, "release of dead object\n", 23);
        abort();
    }
    return 1;
}

static void ps_walk_record(void *obj, const PsLayoutDesc *desc) {
    for (int i = 0; i < desc->field_count; i++) {
        const PsFieldDesc *f = &desc->fields[i];
        char *slot = (char *)obj + f->offset;
        if (f->kind == 1) {
            /* A str/bytes backing field: the slot is the field base - the
               inline buf whose data word is the second member, eight bytes
               in. */
            char **word = (char **)(slot + 8);
            char *data = *word;
            *word = NULL;
            ps_rt_str_release(data);
        } else if (f->kind == 2) {
            void *member = *(void **)slot;
            *(void **)slot = NULL;
            ps_obj_release(member);
        }
    }
}

/* User-layout registration (slice (c) of the step-3 layout program): the
   compiler emits one call per counted class at module init, carrying the
   object's field offsets and kinds as parallel arrays it computed from
   the LLVM struct layout itself. The descriptor lands in the static
   table before any instance exists - registration is module-init
   single-threaded by construction, so the table needs no synchronization.
   kind 1 slots point at the backing field's base (the inline buf -
   the walker reads the data word eight bytes in); kind 2 slots point at
   the object pointer field itself. */
void ps_layout_register(int32_t layout, int32_t count, const int64_t *offsets, const int32_t *kinds) {
    if (layout < PS_LAYOUT_USER_BASE || layout >= PS_LAYOUT_TABLE_SIZE || count < 0) {
        return;
    }
    PsFieldDesc *fields = NULL;
    if (count > 0) {
        fields = (PsFieldDesc *)ps_alloc((int64_t)(sizeof(PsFieldDesc) * (size_t)count));
        for (int32_t i = 0; i < count; i++) {
            fields[i].offset = (uint16_t)offsets[i];
            fields[i].kind = (uint8_t)kinds[i];
            fields[i].pad = 0;
        }
    }
    PsLayoutDesc *desc = (PsLayoutDesc *)ps_alloc((int64_t)sizeof(PsLayoutDesc));
    desc->field_count = (uint8_t)count;
    desc->fields = fields;
    ps_layouts[layout].desc = desc;
}

void ps_obj_release(void *obj) {
    if (obj == NULL) {
        return;
    }
    uint64_t word = *(uint64_t *)((char *)obj);
    if (ps_rc_is_immortal(word)) {
        return;
    }
    /* Object members are shells - their rc word is the first member, so
       the dispatch reads it at the object pointer. str/bytes backing is
       never a direct object member (the backing's rc word leads the
       bytes at data - 8 instead); buf cells release through the cell
       walk, not here. Layouts without a registered row leak rather than
       misrelease - the safe direction until their increment lands. */
    uint64_t layout = (word >> 32) & 0x3FFFFFFF;
    if (layout >= PS_LAYOUT_TABLE_SIZE) {
        return;
    }
    PsLayoutEntry *entry = &ps_layouts[layout];
    if (entry->custom != NULL) {
        entry->custom(obj);
        return;
    }
    if (entry->desc != NULL) {
        /* A record family: the rc word is the first member, so the
           countdown acts on the object pointer itself. */
        if (!ps_rc_countdown((uint64_t *)obj)) {
            return;
        }
        ps_walk_record(obj, entry->desc);
        ps_disown(obj);
        ps_free(obj);
        return;
    }
    if (layout >= PS_LAYOUT_USER_BASE) {
        /* The scalar-class fallback (slice (b) of the step-3 layout
           program): a user layout with no registered row is a record
           whose fields carry no counted memory, so the release is the
           bare countdown and free. A class with str or object fields
           must register its descriptor row before its instances join
           the counting discipline - the walk the row carries is what
           ends the member references the field stores retain. Until
           then the unrowed release is exact for scalar classes and
           leak-safe for everything else, never corrupt: members are
           owned by the slots and containers the counting discipline
           already covers, so nothing is owed here. */
        if (!ps_rc_countdown((uint64_t *)obj)) {
            return;
        }
        ps_disown(obj);
        ps_free(obj);
        return;
    }
}

/* The rebind twin of the generic object release: the identity guard the
   shell release pairs carry, so re-storing an unchanged object neither
   releases nor retains - the two guards are what keep a rebind balanced
   when old and new alias. */
void ps_obj_release_rebind(void *obj, void *next) {
    if (obj != next) {
        ps_obj_release(obj);
    }
}

/* The iterator shell: construction retains the source shell, so the
   iterator keeps its sequence alive for its own lifetime exactly like
   CPython's iterator objects; the release ends that retain and frees the
   record. The cursor is plain scalar state the accessors expose so the
   emission keeps using the typed sequence ops it already has. */
PsIter *ps_iter_new(void *seq) {
    PsIter *it = ps_alloc((int64_t)sizeof(PsIter));
    it->rc = ps_rc_new(PS_LAYOUT_ITER);
    it->seq = seq;
    it->idx = 0;
    if (seq != NULL) {
        ps_obj_retain(seq);
    }
    return it;
}

void *ps_iter_seq(PsIter *it) { return it->seq; }

int64_t ps_iter_idx(PsIter *it) { return it->idx; }

void ps_iter_set_idx(PsIter *it, int64_t idx) { it->idx = idx; }

void ps_iter_release_objects(PsIter *it) {
    /* The iterator rides the descriptor table: the release is the
       universal countdown plus the field walk of ps_iter_desc. */
    ps_obj_release(it);
}

void ps_iter_release_objects_rebind(PsIter *it, PsIter *next) {
    if (it != next) {
        ps_iter_release_objects(it);
    }
}

void ps_seq_get(PsSeq *s, int64_t i, void *out) {
    i = ps_index(s->len, i, "list");
    memcpy(out, (char *)s->data + (size_t)i * (size_t)s->elem, (size_t)s->elem);
}

/* The membership index of a sequence used as a set (#382). A set is a
   sequence, and `s.add(x)` lowers to a containment test plus a push, so
   the linear `ps_seq_has_*` scan made every add O(n). The index is a
   hash table over the cells, built once the sequence is long enough for
   the linear scan to dominate (PS_IDX_MIN, so short sequences never pay
   for it), and dropped by any mutation that moves cells around. */

#define PS_IDX_MIN 32
static uint64_t ps_seq_mix64(uint64_t x) {
    x += 0x9E3779B97F4A7C15ULL;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    return x ^ (x >> 31);
}

static int64_t ps_seq_cell_hash(PsSeq *s, int32_t kind, const void *cell) {
    if (kind == 1) {
        int64_t k = 0;
        memcpy(&k, cell, 8);
        return (int64_t)ps_seq_mix64((uint64_t)k);
    }
    PsBuf b;
    memcpy(&b, cell, sizeof b);
    uint64_t h = 0xCBF29CE484222325ULL;
    for (int64_t i = 0; i < b.len; i++) {
        h ^= (unsigned char)b.data[i];
        h *= 0x100000001B3ULL;
    }
    return (int64_t)ps_seq_mix64(h);
}

static int ps_seq_cell_eq(PsSeq *s, int32_t kind, const void *cell, const void *key) {
    if (kind == 1) {
        return memcmp(cell, key, 8) == 0;
    }
    PsBuf a;
    PsBuf b;
    memcpy(&a, cell, sizeof a);
    memcpy(&b, key, sizeof b);
    return a.len == b.len && (a.len == 0 || memcmp(a.data, b.data, (size_t)a.len) == 0);
}

static int64_t ps_seq_idx_count_for(int64_t len) {
    int64_t want = len * 2;
    int64_t n = 64;
    while (n < want) {
        n *= 2;
    }
    return n;
}

/* Build a fresh probe table of `n` slots (a power of two) from the cells.
   An indexed push grows the table by doubling it rather than re-deriving its
   size from the length: deriving it from the length lands the new table at
   exactly load one half, so the next push overflows it again and rebuilds a
   second time, which doubles the rehash work of every doubling. */
static void ps_seq_index_build_n(PsSeq *s, int64_t n) {
    int64_t cells = s->cap > s->len ? s->cap : (s->len > 0 ? s->len : 1);
    int32_t *slots = calloc((size_t)n, sizeof(int32_t));
    int64_t *hashes = malloc((size_t)cells * sizeof(int64_t));
    if (slots == NULL || hashes == NULL) {
        abort();
    }
    free(s->idx_slots);
    free(s->idx_hashes);
    s->idx_slots = slots;
    s->idx_hashes = hashes;
    s->idx_mask = (int32_t)(n - 1);
    s->idx_count = n;
    s->idx_kind = 0;
    for (int64_t i = 0; i < s->len; i++) {
        void *cell = (char *)s->data + (size_t)i * (size_t)s->elem;
        int32_t kind = s->elem == 8 ? 1 : 2;
        int64_t h = ps_seq_cell_hash(s, kind, cell);
        s->idx_hashes[i] = h;
        int64_t at = (uint64_t)h & (uint64_t)s->idx_mask;
        while (s->idx_slots[at] != 0) {
            at = (at + 1) & s->idx_mask;
        }
        s->idx_slots[at] = (int32_t)(i + 1);
        if (s->idx_kind == 0) {
            s->idx_kind = kind;
        }
    }
    if (s->idx_kind == 0) {
        s->idx_kind = s->elem == 8 ? 1 : 2;
    }
}

static void ps_seq_index_build(PsSeq *s) {
    ps_seq_index_build_n(s, ps_seq_idx_count_for(s->len > 0 ? s->len : 1));
}

/* Build the index when the caller asks for the kind the cells carry and the
   sequence is long enough to pay for it. Returns 1 when the index is live. */
static int ps_seq_index_load(PsSeq *s, int32_t kind) {
    if (s->idx_slots != NULL) {
        return s->idx_kind == kind;
    }
    if (s->len < PS_IDX_MIN || (s->elem != 8 && s->elem != 16)) {
        return 0;
    }
    ps_seq_index_build(s);
    return s->idx_kind == kind;
}

/* The cell holding key, or -1 when it is absent. */
static int64_t ps_seq_index_hit(PsSeq *s, const void *key) {
    if (s->idx_slots == NULL || s->len == 0) {
        return -1;
    }
    int64_t h = ps_seq_cell_hash(s, s->idx_kind, key);
    int64_t at = (uint64_t)h & (uint64_t)s->idx_mask;
    while (s->idx_slots[at] != 0) {
        int32_t cell = s->idx_slots[at];
        if (cell > 0 && cell <= s->len) {
            void *p = (char *)s->data + (size_t)(cell - 1) * (size_t)s->elem;
            if (s->idx_hashes[cell - 1] == h && ps_seq_cell_eq(s, s->idx_kind, p, key)) {
                return cell - 1;
            }
        }
        at = (at + 1) & s->idx_mask;
    }
    return -1;
}

static void ps_seq_index_drop(PsSeq *s) {
    free(s->idx_slots);
    free(s->idx_hashes);
    s->idx_slots = NULL;
    s->idx_hashes = NULL;
    s->idx_mask = 0;
    s->idx_count = 0;
    s->idx_kind = 0;
}

/* Drop the membership index: a mutation that moves cells around (an
   insert, a remove, a splice, a sort, a reverse) invalidates it. The next
   containment test rebuilds it from the cells. */
void ps_seq_index_invalidate(PsSeq *s) { ps_seq_index_drop(s); }

/* Grow the hash cache along with the data array, so a push into a live
   index never writes past the cache. */
void ps_seq_index_reserve(PsSeq *s, int64_t cap) {
    if (s->idx_slots == NULL || s->idx_hashes == NULL) {
        return;
    }
    int64_t *hashes = realloc(s->idx_hashes, (size_t)cap * sizeof(int64_t));
    if (hashes == NULL) {
        abort();
    }
    s->idx_hashes = hashes;
}

/* A push keeps a live index in sync when the table still has room; the
   table grows through a rebuild like the map index does. The hash cache
   rides the same capacity as the data array (ps_seq_gap grows it). */
static void ps_seq_index_add(PsSeq *s) {
    if (s->idx_slots == NULL || s->idx_hashes == NULL) {
        return;
    }
    if ((s->len + 1) * 2 > s->idx_count) {
        ps_seq_index_build_n(s, s->idx_count > 0 ? s->idx_count * 2 : 64);
        return;
    }
    void *cell = (char *)s->data + (size_t)(s->len - 1) * (size_t)s->elem;
    int64_t h = ps_seq_cell_hash(s, s->idx_kind, cell);
    s->idx_hashes[s->len - 1] = h;
    int64_t at = (uint64_t)h & (uint64_t)s->idx_mask;
    while (s->idx_slots[at] != 0) {
        at = (at + 1) & s->idx_mask;
    }
    s->idx_slots[at] = (int32_t)s->len;
}

void ps_seq_push(PsSeq *s, const void *src) {
    if (s->len == s->cap) {
        int64_t cap = s->cap == 0 ? 4 : s->cap * 2;
        if (cap < s->len + 1) {
            ps_raise_code(PS_OVERFLOW);
        }
        if ((uint64_t)cap > UINT64_MAX / (uint64_t)s->elem) {
            ps_raise_code(PS_OVERFLOW);
        }
        void *data = realloc(s->data, (size_t)cap * (size_t)s->elem);
        if (data == NULL) {
            abort();
        }
        s->data = data;
        s->cap = cap;
        ps_seq_index_reserve(s, cap);
    }
    memcpy((char *)s->data + (size_t)s->len * (size_t)s->elem, src, (size_t)s->elem);
    s->len += 1;
    ps_seq_index_add(s);
}

void ps_seq_set(PsSeq *s, int64_t i, void *src) {
    i = ps_index(s->len, i, "list");
    void *cell = (char *)s->data + (size_t)i * (size_t)s->elem;
    memcpy(cell, src, (size_t)s->elem);
    ps_seq_index_invalidate(s);
}

/* Emitted-code replacement of a str/bytes element. The caller has already
   acquired the container-owned reference of the incoming value, so the old
   cell's reference can end after the copy even when old and new are the
   same object. Runtime-internal sequence construction keeps using the
   plain ps_seq_set move primitive. */
void ps_seq_set_str(PsSeq *s, int64_t i, void *src) {
    i = ps_index(s->len, i, "list");
    PsBuf *cell = (PsBuf *)((char *)s->data + (size_t)i * (size_t)s->elem);
    char *old = (char *)cell->data;
    memcpy(cell, src, (size_t)s->elem);
    ps_seq_index_invalidate(s);
    ps_rt_str_release(old);
}

static int ps_buf_eq(PsBuf a, PsBuf b) {
    if (a.len != b.len) {
        return 0;
    }
    if (a.len == 0) {
        return 1;
    }
    return memcmp(a.data, b.data, (size_t)a.len) == 0;
}

int32_t ps_seq_has_i64(PsSeq *s, int64_t needle) {
    if (ps_seq_index_load(s, 1) == 0) {
        for (int64_t i = 0; i < s->len; i++) {
            int64_t cur = 0;
            memcpy(&cur, (char *)s->data + (size_t)i * (size_t)s->elem, 8);
            if (cur == needle) {
                return 1;
            }
        }
        return 0;
    }
    return ps_seq_index_hit(s, &needle) >= 0;
}

int32_t ps_seq_has_f64(PsSeq *s, double needle) {
    for (int64_t i = 0; i < s->len; i++) {
        double cur = 0;
        memcpy(&cur, (char *)s->data + (size_t)i * (size_t)s->elem, 8);
        if (cur == needle) {
            return 1;
        }
    }
    return 0;
}

int32_t ps_seq_has_buf(PsSeq *s, int64_t n, char *p) {
    PsBuf needle = {n, p};
    if (ps_seq_index_load(s, 2) == 0) {
        for (int64_t i = 0; i < s->len; i++) {
            PsBuf cur;
            memcpy(&cur, (char *)s->data + (size_t)i * (size_t)s->elem, 16);
            if (ps_buf_eq(cur, needle)) {
                return 1;
            }
        }
        return 0;
    }
    return ps_seq_index_hit(s, &needle) >= 0;
}

/* Splitmix64 for int keys and FNV-1a for str keys: the map's key hashes.
   Both mix all input bits, so sequential int keys land on scattered slots
   and a str key uses every byte. */
static uint64_t ps_mix64(uint64_t x) {
    x += 0x9E3779B97F4A7C15ULL;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    return x ^ (x >> 31);
}

static int64_t ps_key_hash(PsMap *m, const void *key) {
    if (m->key_kind == 1) {
        int64_t k = 0;
        memcpy(&k, key, 8);
        return (int64_t)ps_mix64((uint64_t)k);
    }
    if (m->key_kind == 4) {
        /* The tuple key (issue #1368): the cell holds the record's pointer
           and the record hashes field-wise, the way CPython hashes a
           tuple. */
        void *rec = NULL;
        memcpy(&rec, key, sizeof rec);
        return ps_tuple_key_hash(rec);
    }
    PsBuf b;
    memcpy(&b, key, sizeof b);
    uint64_t h = 0xCBF29CE484222325ULL;
    for (int64_t i = 0; i < b.len; i++) {
        h ^= (unsigned char)b.data[i];
        h *= 0x100000001B3ULL;
    }
    return (int64_t)ps_mix64(h);
}

#define PS_DEAD_HASH ((int64_t)INT64_MIN)

/* The probe table is a power of two with two slots per dense row, so the
   load never passes one half and a probe always ends on an empty slot. */
static int64_t ps_slot_count(int64_t cap) {
    int64_t want = cap * 2;
    int64_t n = 16;
    while (n < want) {
        n *= 2;
    }
    return n;
}

/* Rebuild the probe table from the cached hashes. The hashes live in their
   own array, so a rebuild (a bigger table, or a table full of tombstones)
   never re-hashes a string. */
static void ps_index_build(PsMap *m) {
    int64_t n = ps_slot_count(m->cap);
    int32_t *slots = calloc((size_t)n, sizeof(int32_t));
    if (slots == NULL) {
        abort();
    }
    free(m->slots);
    m->slots = slots;
    m->slot_count = n;
    m->slot_mask = (int32_t)(n - 1);
    m->tombs = 0;
    for (int64_t i = 0; i < m->rows; i++) {
        if (m->hashes[i] == PS_DEAD_HASH) {
            continue;
        }
        int64_t at = (uint64_t)m->hashes[i] & (uint64_t)m->slot_mask;
        while (m->slots[at] != 0) {
            at = (at + 1) & m->slot_mask;
        }
        m->slots[at] = (int32_t)(i + 1);
    }
}

PsMap *ps_map_new_k(int32_t key_kind, int64_t key_size, int64_t val_size, int64_t cap, int32_t val_kind) {
    if (cap < 0 || key_size <= 0 || val_size <= 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    /* ps_alloc, not the arena: the teardown discipline frees map shells
       individually, and the bump-allocated arena memory is never freed
       per object. */
    PsMap *m = ps_alloc((int64_t)sizeof(PsMap));
    m->rc = ps_rc_new(PS_LAYOUT_DICT);
    m->key_kind = key_kind;
    m->val_kind = val_kind;
    m->key_size = key_size;
    m->val_size = val_size;
    m->cap = cap;
    m->len = 0;
    m->rows = 0;
    if (cap > 0) {
        m->keys = calloc((size_t)cap, (size_t)key_size);
        m->vals = calloc((size_t)cap, (size_t)val_size);
        m->hashes = calloc((size_t)cap, sizeof(int64_t));
        m->order = calloc((size_t)cap, sizeof(int32_t));
        m->orderpos = calloc((size_t)cap, sizeof(int32_t));
        if (m->keys == NULL || m->vals == NULL || m->hashes == NULL || m->order == NULL || m->orderpos == NULL) {
            abort();
        }
        ps_index_build(m);
    }
    return m;
}

/* The untagged legacy entry point: kind 0, the leak-safe default. */
PsMap *ps_map_new(int32_t key_kind, int64_t key_size, int64_t val_size, int64_t cap) {
    return ps_map_new_k(key_kind, key_size, val_size, cap, 0);
}

int64_t ps_map_len(PsMap *m) { return m->len; }

static int ps_key_eq(PsMap *m, const void *a, const void *b) {
    if (m->key_kind == 1) {
        int64_t ka = 0;
        int64_t kb = 0;
        memcpy(&ka, a, 8);
        memcpy(&kb, b, 8);
        return ka == kb;
    }
    if (m->key_kind == 4) {
        /* The tuple key (issue #1368): the cells hold the records' pointers
           and the records compare field-wise. */
        void *ra = NULL;
        void *rb = NULL;
        memcpy(&ra, a, sizeof ra);
        memcpy(&rb, b, sizeof rb);
        return ps_tuple_key_eq(ra, rb) != 0;
    }
    PsBuf ba;
    PsBuf bb;
    memcpy(&ba, a, 16);
    memcpy(&bb, b, 16);
    return ps_buf_eq(ba, bb);
}

/* The dense row holding key, or -1 when it is absent. The probe walks live
   keys and tombstones until an empty slot ends the chain; a hit compares
   the cached hash first, then the key bytes, so a miss on a str key never
   re-reads the string. */
static int64_t ps_map_find(PsMap *m, const void *key) {
    if (m->slot_mask == 0 || m->len == 0) {
        return -1;
    }
    int64_t h = ps_key_hash(m, key);
    int64_t at = (uint64_t)h & (uint64_t)m->slot_mask;
    while (m->slots[at] != 0) {
        int32_t cell = m->slots[at];
        if (cell > 0) {
            int64_t i = cell - 1;
            if (m->hashes[i] == h && ps_key_eq(m, (char *)m->keys + (size_t)i * (size_t)m->key_size, key)) {
                return i;
            }
        }
        at = (at + 1) & m->slot_mask;
    }
    return -1;
}

static void ps_map_grow(PsMap *m) {
    int64_t cap = m->cap == 0 ? 4 : m->cap * 2;
    if (cap < m->rows + 1) {
        ps_raise_code(PS_OVERFLOW);
    }
    if ((uint64_t)cap > UINT64_MAX / (uint64_t)m->key_size || (uint64_t)cap > UINT64_MAX / (uint64_t)m->val_size) {
        ps_raise_code(PS_OVERFLOW);
    }
    void *keys = realloc(m->keys, (size_t)cap * (size_t)m->key_size);
    void *vals = realloc(m->vals, (size_t)cap * (size_t)m->val_size);
    int64_t *hashes = realloc(m->hashes, (size_t)cap * sizeof(int64_t));
    int32_t *order = realloc(m->order, (size_t)cap * sizeof(int32_t));
    int32_t *orderpos = realloc(m->orderpos, (size_t)cap * sizeof(int32_t));
    if (keys == NULL || vals == NULL || hashes == NULL || order == NULL || orderpos == NULL) {
        abort();
    }
    m->keys = keys;
    m->vals = vals;
    m->hashes = hashes;
    m->order = order;
    m->orderpos = orderpos;
    m->cap = cap;
    ps_index_build(m);
}

static void ps_map_put_impl(PsMap *m, void *key, void *val, int owning) {
    if (m->slot_mask == 0) {
        ps_index_build(m);
    }
    int64_t h = ps_key_hash(m, key);
    int64_t at = (uint64_t)h & (uint64_t)m->slot_mask;
    while (m->slots[at] != 0) {
        int32_t cell = m->slots[at];
        if (cell > 0) {
            int64_t i = cell - 1;
            if (m->hashes[i] == h && ps_key_eq(m, (char *)m->keys + (size_t)i * (size_t)m->key_size, key)) {
                char *old_val = NULL;
                void *old_obj = NULL;
                if (owning == 1 && m->val_size == (int64_t)sizeof(PsBuf)) {
                    old_val = (char *)((PsBuf *)((char *)m->vals + (size_t)i * (size_t)m->val_size))->data;
                }
                if (owning == 2 && m->val_size == (int64_t)sizeof(void *)) {
                    old_obj = *(void **)((char *)m->vals + (size_t)i * (size_t)m->val_size);
                }
                memcpy((char *)m->vals + (size_t)i * (size_t)m->val_size, val, (size_t)m->val_size);
                if (owning) {
                    if (m->key_size == (int64_t)sizeof(PsBuf)) {
                        /* CPython keeps the first equal key object. The
                           incoming key's container reference was speculative. */
                        ps_rt_str_release((char *)((PsBuf *)key)->data);
                    }
                    ps_rt_str_release(old_val);
                    if (old_obj != NULL) {
                        ps_obj_release(old_obj);
                    }
                }
                return;
            }
        }
        at = (at + 1) & m->slot_mask;
    }
    if (m->rows == m->cap) {
        ps_map_grow(m);
    }
    /* Delete-heavy workloads fill the table with tombstones; rebuild when
       they pass a quarter of the table so the probes stay short. */
    if (m->tombs * 4 >= m->slot_count) {
        ps_index_build(m);
    }
    at = (uint64_t)h & (uint64_t)m->slot_mask;
    while (m->slots[at] != 0) {
        at = (at + 1) & m->slot_mask;
    }
    int64_t i = m->rows;
    m->rows += 1;
    m->len += 1;
    memcpy((char *)m->keys + (size_t)i * (size_t)m->key_size, key, (size_t)m->key_size);
    m->hashes[i] = h;
    m->slots[at] = (int32_t)(i + 1);
    /* The order cache holds the live rows in insertion order. It is
       appendable while it is in sync; a delete leaves a hole in it, so the
       next iteration rebuilds it from the dense rows. */
    if (!m->order_dirty && m->order_len < m->cap) {
        m->order[m->order_len] = (int32_t)i;
        m->orderpos[i] = (int32_t)m->order_len;
        m->order_len += 1;
    } else {
        m->order_dirty = 1;
    }
    memcpy((char *)m->vals + (size_t)i * (size_t)m->val_size, val, (size_t)m->val_size);
}

void ps_map_put(PsMap *m, void *key, void *val) { ps_map_put_impl(m, key, val, 0); }

/* Emitted-code owning put: the caller has already acquired any str/bytes
   key/value references it is offering to the container. On replacement the
   old value reference ends, and the speculative incoming key reference ends
   because the first equal key stays in the map. */
void ps_map_put_owning(PsMap *m, void *key, void *val) { ps_map_put_impl(m, key, val, 1); }
/* The object-valued twin: the overwrite path ends the container reference
   of the replaced shell, where the str twin releases the backing. */
void ps_map_put_owning_obj(PsMap *m, void *key, void *val) { ps_map_put_impl(m, key, val, 2); }

/* The map twin of ps_seq_release_objects: the teardown a proven
   nonescaping dict with shell values gets at scope exit. The entry point
   is a static emission choice - vals must be pointer-sized shells, and
   the guard below keeps a mistagged call leak-safe instead of corrupt.
   Str keys are container-owned since the owning put retains them, so the
   walk ends that reference per live row; int keys carry no memory and
   tuple keys stay out of the counting discipline entirely (their records
   have no rc word). */
void ps_map_release_objects(PsMap *m) {
    if (m == NULL) {
        return;
    }
    if (ps_rc_is_immortal(m->rc)) {
        return;
    }
    if (ps_rc_threaded()) {
        uint64_t next = __atomic_sub_fetch(&m->rc, 1, __ATOMIC_SEQ_CST);
        if (ps_rc_count(next) != 0) {
            return;
        }
    } else {
        uint32_t count = ps_rc_count(m->rc);
        if (count > 1) {
            m->rc -= 1;
            return;
        }
        if (count == 0) {
            (void)write(2, "release of dead map\n", 20);
            abort();
        }
    }
    /* The row walk ends the container's references: shell values when
       val_kind tags them, str keys whenever the rows carry them. Keys are
       container-owned for every value kind - the owning put retains them
       the same for a scalar-valued row as for a shell-valued one - so the
       key release must not sit inside the value-kind guard. */
    int walk_vals = m->vals != NULL && m->val_kind == 2 && m->val_size == (int64_t)sizeof(void *);
    int walk_str_vals = m->vals != NULL && m->val_kind == 1 && m->val_size == (int64_t)sizeof(PsBuf);
    int walk_keys = m->keys != NULL && m->key_kind != 1 && m->key_kind != 4 && m->key_size == (int64_t)sizeof(PsBuf);
    if (walk_vals || walk_str_vals || walk_keys) {
        for (int64_t i = 0; i < m->rows; i++) {
            if (m->hashes[i] == PS_DEAD_HASH) {
                continue;
            }
            if (walk_vals) {
                void *val = *(void **)((char *)m->vals + (size_t)i * (size_t)m->val_size);
                ps_obj_release(val);
            }
            if (walk_str_vals) {
                /* val_kind 1: the cell is a PsBuf whose backing the owning
                   put retained - the same ownership the str keys carry. */
                PsBuf *val = (PsBuf *)((char *)m->vals + (size_t)i * (size_t)m->val_size);
                char *vdata = (char *)val->data;
                val->data = NULL;
                ps_rt_str_release(vdata);
            }
            if (walk_keys) {
                PsBuf *key = (PsBuf *)((char *)m->keys + (size_t)i * (size_t)m->key_size);
                char *data = (char *)key->data;
                key->data = NULL;
                ps_rt_str_release(data);
            }
        }
    }
    free(m->slots);
    free(m->hashes);
    free(m->order);
    free(m->orderpos);
    free(m->keys);
    free(m->vals);
    ps_disown(m);
    ps_free(m);
}

void ps_map_release_objects_rebind(PsMap *m, PsMap *next) {
    if (m != next) {
        ps_map_release_objects(m);
    }
}

void ps_map_get(PsMap *m, void *key, void *out) {
    int64_t at = ps_map_find(m, key);
    if (at < 0) {
        /* CPython's KeyError message is the key's repr: 'missing' or 42. */
        char msg[280];
        if (m->key_kind == 1) {
            snprintf(msg, sizeof msg, "%lld", (long long)*(int64_t *)key);
        } else if (m->key_kind == 4) {
            /* The tuple key (issue #1368): the message is the tuple's
               repr, the way a str key's message is the str's repr. */
            void *rec = NULL;
            memcpy(&rec, key, sizeof rec);
            PsBuf repr;
            ps_tuple_key_repr(rec, &repr);
            snprintf(msg, sizeof msg, "%.*s", (int)(repr.len < 250 ? repr.len : 250), repr.data);
            ps_str_release(repr.data);
        } else {
            PsBuf *k = key;
            PsGrow g;
            PsBuf quoted;
            ps_grow_init(&g);
            ps_report_quoted(&g, k);
            ps_grow_finish(&g, &quoted);
            snprintf(msg, sizeof msg, "%.*s", (int)(quoted.len < 250 ? quoted.len : 250), quoted.data);
            free(quoted.data);
        }
        PsExc *e = ps_exc_new(PS_KEY);
        snprintf(e->message.data, 256, "%s", msg);
        e->message.len = (int64_t)strlen(e->message.data);
        e->flags = PS_EXC_FLAG_PREQUOTED;
        ps_current = e;
        ps_deliver();
    }
    memcpy(out, (char *)m->vals + (size_t)at * (size_t)m->val_size, (size_t)m->val_size);
}

int32_t ps_map_has(PsMap *m, void *key) { return ps_map_find(m, key) >= 0; }

/* Delete the key the probe finds: the dense row is marked dead and its slot
   becomes a tombstone, so the probe chain of the other keys stays intact and
   the survivors keep their insertion order. The order cache is stale after
   this, and ps_map_row_at rebuilds it on the next iteration. */
int64_t ps_map_delete(PsMap *m, void *key) {
    int64_t at = ps_map_find(m, key);
    if (at < 0) {
        return -1;
    }
    int64_t h = m->hashes[at];
    int64_t slot = (uint64_t)h & (uint64_t)m->slot_mask;
    while (m->slots[slot] != 0) {
        if (m->slots[slot] > 0 && m->slots[slot] - 1 == at) {
            m->slots[slot] = -1;
            m->tombs += 1;
            break;
        }
        slot = (slot + 1) & m->slot_mask;
    }
    m->hashes[at] = PS_DEAD_HASH;
    m->len -= 1;
    /* The order cache holds the live rows in insertion order. A delete
       leaves a hole at the dead row's position; while the cache is in sync
       that hole is closed in place (the survivors keep their order), so a
       pop-heavy LRU workload does not force a full rebuild on the next
       iteration. A stale cache is left to the on-demand rebuild. */
    if (!m->order_dirty && m->order != NULL) {
        int64_t p = m->orderpos[at];
        if (0 <= p && p < m->order_len) {
            for (int64_t i = p; i < m->order_len - 1; i++) {
                m->order[i] = m->order[i + 1];
                m->orderpos[m->order[i]] = (int32_t)i;
            }
            m->order_len -= 1;
        }
    } else {
        m->order_dirty = 1;
    }
    return at;
}

/* Owning-delete twin for emitted str/bytes dictionaries. Capture the row's
   owned references before the dense row is marked dead, then end them after
   removal; caller-held references to the same objects stay independent. */
void ps_map_del_owning(PsMap *m, void *key) {
    int64_t at = ps_map_find(m, key);
    if (at < 0) {
        ps_raise_code(PS_KEY);
    }
    char *old_key = NULL;
    char *old_val = NULL;
    if (m->key_size == (int64_t)sizeof(PsBuf)) {
        old_key = (char *)((PsBuf *)((char *)m->keys + (size_t)at * (size_t)m->key_size))->data;
    }
    if (m->val_size == (int64_t)sizeof(PsBuf)) {
        old_val = (char *)((PsBuf *)((char *)m->vals + (size_t)at * (size_t)m->val_size))->data;
    }
    void *old_obj = NULL;
    if (m->val_kind == 2 && m->val_size == (int64_t)sizeof(void *)) {
        old_obj = *(void **)((char *)m->vals + (size_t)at * (size_t)m->val_size);
    }
    (void)ps_map_delete(m, key);
    ps_rt_str_release(old_key);
    ps_rt_str_release(old_val);
    if (old_obj != NULL) {
        ps_obj_release(old_obj);
    }
}

/* Drop every key: the probe table is emptied and the dense rows are
   released, so the map is empty but keeps its capacity. */
void ps_map_reset(PsMap *m) {
    for (int64_t r = 0; r < m->rows; r++) {
        if (m->hashes[r] == PS_DEAD_HASH) {
            continue;
        }
        if (m->key_size == (int64_t)sizeof(PsBuf)) {
            ps_rt_str_release((char *)((PsBuf *)((char *)m->keys + (size_t)r * (size_t)m->key_size))->data);
        }
        if (m->val_size == (int64_t)sizeof(PsBuf)) {
            ps_rt_str_release((char *)((PsBuf *)((char *)m->vals + (size_t)r * (size_t)m->val_size))->data);
        }
        if (m->val_kind == 2 && m->val_size == (int64_t)sizeof(void *)) {
            void *member = *(void **)((char *)m->vals + (size_t)r * (size_t)m->val_size);
            if (member != NULL) {
                ps_obj_release(member);
            }
        }
    }
    if (m->slot_count > 0) {
        memset(m->slots, 0, (size_t)m->slot_count * sizeof(int32_t));
    }
    m->tombs = 0;
    m->len = 0;
    m->rows = 0;
    m->order_len = 0;
    m->order_dirty = 0;
}

/* The dense row of the live key at iteration position p: order[p] when the
   order cache is current, else a rebuild first. Callers walk positions 0
   .. len-1, so one rebuild serves a whole iteration. */
static int64_t ps_map_row_at(PsMap *m, int64_t p) {
    if (p < 0 || p >= m->len) {
        return -1;
    }
    if (m->order == NULL || m->order_len < m->len) {
        m->order_dirty = 1;
    }
    if (m->order_dirty) {
        int64_t live = 0;
        for (int64_t r = 0; r < m->rows && live < m->len; r++) {
            if (m->hashes[r] != PS_DEAD_HASH) {
                m->order[live] = (int32_t)r;
                m->orderpos[r] = (int32_t)live;
                live += 1;
            }
        }
        m->order_len = live;
        m->order_dirty = 0;
    }
    return m->order[p];
}

void ps_map_key_at(PsMap *m, int64_t i, void *out) {
    int64_t r = ps_map_row_at(m, i);
    if (r < 0) {
        ps_raise_code(PS_INDEX);
    }
    memcpy(out, (char *)m->keys + (size_t)r * (size_t)m->key_size, (size_t)m->key_size);
}

PsSeq *ps_dict_keys(PsMap *m) {
    /* The kind tag rides with the key width: str keys are the counted
       members the teardown walk releases (the ps_sorted lesson of #2330);
       int keys stay kind 0. */
    int32_t kkind = m->key_size == (int64_t)sizeof(PsBuf) ? 1 : 0;
    PsSeq *seq = ps_seq_new_k(m->key_size, m->len, kkind);
    for (int64_t p = 0; p < m->len; p++) {
        int64_t r = ps_map_row_at(m, p);
        char *cell = (char *)m->keys + (size_t)r * (size_t)m->key_size;
        if (m->key_size == (int64_t)sizeof(PsBuf)) {
            ps_rt_str_retain((char *)((PsBuf *)cell)->data);
        }
        ps_seq_set(seq, p, cell);
    }
    return seq;
}

void ps_map_val_at(PsMap *m, int64_t i, void *out) {
    int64_t r = ps_map_row_at(m, i);
    if (r < 0) {
        ps_raise_code(PS_INDEX);
    }
    memcpy(out, (char *)m->vals + (size_t)r * (size_t)m->val_size, (size_t)m->val_size);
}

static int ps_space(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f' || c == 0x1c ||
           c == 0x1d || c == 0x1e || c == 0x1f;
}

static void ps_view(PsBuf *out, const char *p, int64_t n) {
    out->len = n;
    out->data = n == 0 ? &ps_empty_byte : (char *)p;
}

void ps_buf_view(PsBuf *out, const char *p, int64_t n) { ps_view(out, p, n); }

char *ps_str_backing(int64_t n) {
    /* The backing bytes of a string value as a heap object: the refcount
       word in front (ps_rc.h), the bytes after it, so the word lives at
       data - 8 exactly as the object layout specifies. Zero-terminated
       at [n] the way every backing in the runtime is. */
    if (n < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    char *base = ps_alloc((size_t)n + 1 + 8);
    if (base == NULL) {
        abort();
    }
    *(uint64_t *)base = ps_rc_new(PS_LAYOUT_STR);
    base[8 + n] = '\0';
    return base + 8;
}

void ps_buf_copy(PsBuf *out, const char *p, int64_t n) {
    if (n < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    char *q = ps_str_backing(n);
    if (n > 0) {
        memcpy(q, p, (size_t)n);
    }
    out->len = n;
    out->data = q;
}

/* Iteration memo (issue #1936): ps_str_counts and ps_all_ascii scan the
   whole string on every call, so a `for ch in s` loop costs O(n^2).
   Strings are immutable, so (p, n) identifies one byte sequence while the
   backing stays alive; under ARC the memo owns one reference per slot so
   the address cannot be reused beneath a later lookup. Thread-local like
   the rest of the runtime's mutable state, so no locking. */
static void ps_memo_pin(const char **slot, const char *p) {
    if (*slot == p) {
        return;
    }
    ps_rt_str_retain((char *)p);
    if (*slot != NULL) {
        ps_rt_str_release((char *)*slot);
    }
    *slot = p;
}
/* Four slots per memo, round-robin replacement (issue #1952): the
   one-entry shape ping-ponged whenever a scan alternated between the
   source string and a slice of 64+ bytes - the slice evicted the
   source's entry every round and the resumed scan re-walked from byte
   zero, an O(n^2) cliff exactly at the small-string threshold. Four
   slots cover the scan/slice/chunk alternation depth of real consumers
   at negligible lookup cost, and stay exact: entries are keyed on the
   (p, n) identity, so a hit never answers for the wrong string. */
#define PS_MEMO_SLOTS 4
static _Thread_local const char *ps_scan_memo_p[PS_MEMO_SLOTS] = {NULL, NULL, NULL, NULL};
static _Thread_local int64_t ps_scan_memo_n[PS_MEMO_SLOTS] = {-1, -1, -1, -1};
static _Thread_local int64_t ps_scan_memo_chars[PS_MEMO_SLOTS] = {0, 0, 0, 0};
static _Thread_local int32_t ps_scan_memo_ascii[PS_MEMO_SLOTS] = {0, 0, 0, 0};
static _Thread_local int64_t ps_scan_memo_lastna[PS_MEMO_SLOTS] = {-1, -1, -1, -1};

/* The memoless one-pass scan both the memoized entry and the raw internal
   entries share. Runtime-internal consumers scanning memory outside the
   program's backing economy (transient grow buffers, parser intermediates)
   must use the raw entries: the memo pins its keys, and pinning memory the
   program does not count corrupts the economy it was never part of. */
static void ps_str_scan_core(int64_t n, const char *p, int64_t *nchars, int32_t *ascii_out, int64_t *lastna_out) {
    int64_t chars = 0;
    int32_t ascii = 1;
    int64_t lastna = -1;
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if ((c & 0xC0) != 0x80) {
            chars++;
        }
        if (c >= 0x80) {
            ascii = 0;
            lastna = i;
        }
    }
    *nchars = chars;
    *ascii_out = ascii;
    *lastna_out = lastna;
}

static void ps_str_scan(int64_t n, const char *p, int64_t *nchars, int32_t *ascii_out) {
    /* Small strings are cheaper to scan than to key, and letting them
       touch the memo would evict the large entries every time a loop
       alternates between the source string and its one-character views
       (the iteration shape of issue #1936). */
    if (n < 64) {
        int64_t small_chars = 0;
        int32_t small_ascii = 1;
        for (int64_t i = 0; i < n; i++) {
            unsigned char c = (unsigned char)p[i];
            if ((c & 0xC0) != 0x80) {
                small_chars++;
            }
            if (c >= 0x80) {
                small_ascii = 0;
            }
        }
        *nchars = small_chars;
        *ascii_out = small_ascii;
        return;
    }
    for (int slot = 0; slot < PS_MEMO_SLOTS; slot++) {
        if (p == ps_scan_memo_p[slot] && n == ps_scan_memo_n[slot]) {
            *nchars = ps_scan_memo_chars[slot];
            *ascii_out = ps_scan_memo_ascii[slot];
            return;
        }
    }
    /* Contained-suffix hit (issue #2158): a consuming loop slices a moving
       window out of one backing - `rest = rest[50:]` and the next read -
       so the (p, n) identity never repeats and the exact memo misses every
       round, one O(len) rescan per round over the shrinking rest, O(n^2)
       on the volume. The scan's answers are exact for any contained range
       whose start sits past the cached extent's last non-ascii byte: that
       range is all ascii, so its code-point count is its byte count. The
       entries are immutable strings in never-reused memory, so the byte
       comparison needs no revalidation. A contained range that does cross
       a non-ascii byte cannot be answered exactly and falls through to
       the scan. */
    for (int slot = 0; slot < PS_MEMO_SLOTS; slot++) {
        const char *base = ps_scan_memo_p[slot];
        int64_t blen = ps_scan_memo_n[slot];
        if (base == NULL || blen < 0) {
            continue;
        }
        if (p >= base && p + n <= base + blen
            && (ps_scan_memo_lastna[slot] < 0 || base + ps_scan_memo_lastna[slot] < p)) {
            *nchars = n;
            *ascii_out = 1;
            return;
        }
    }
    /* Scanning without an early exit lets the compiler vectorize the
       reduction, which matters because the answer is almost always
       "all of it is ascii" and the scan reaches the end anyway. */
    int64_t chars = 0;
    int32_t ascii = 1;
    int64_t lastna = -1;
    ps_str_scan_core(n, p, &chars, &ascii, &lastna);
    /* Same-string slot reuse, like the walk memo: the large source of a
       scan/slice alternation keeps its slot across the rounds, and the
       one-shot slices rotate through the rest. Without the reuse the
       round-robin alone still evicted the source every few slices and
       the rescan stayed superlinear (issue #1952). */
    int slot = -1;
    for (int s = 0; s < PS_MEMO_SLOTS; s++) {
        if (p == ps_scan_memo_p[s] && n == ps_scan_memo_n[s]) {
            slot = s;
            break;
        }
    }
    if (slot < 0) {
        /* Evict the smallest entry, not the round-robin next: a rescan
           costs proportionally to n, so the cheapest eviction victim is
           the smallest string, and the large source of a scan/slice
           alternation keeps its slot no matter how many one-shot slices
           cycle through the rest (issue #1952). */
        slot = 0;
        for (int s = 0; s < PS_MEMO_SLOTS; s++) {
            if (ps_scan_memo_n[s] < ps_scan_memo_n[slot]) {
                slot = s;
            }
        }
    }
    ps_memo_pin(&ps_scan_memo_p[slot], p);
    ps_scan_memo_n[slot] = n;
    ps_scan_memo_chars[slot] = chars;
    ps_scan_memo_ascii[slot] = ascii;
    ps_scan_memo_lastna[slot] = lastna;
    *nchars = chars;
    *ascii_out = ascii;
}

void ps_str_counts(int64_t n, const char *p, int64_t *nchars, int32_t *flags) {
    /* One pass over the UTF-8 bytes: the code-point count and the ASCII
       flag. A continuation byte (10xxxxxx) never starts a code point, so
       the count is the number of bytes that are not continuations. The
       input is a well-formed UTF-8 buffer by construction (every producer
       encodes through ps_utf8_encode or the compiler's literal path), so
       the walk does not re-validate; ps_utf8_decode owns rejection. */
    int64_t chars = 0;
    int32_t ascii = 1;
    ps_str_scan(n, p, &chars, &ascii);
    if (nchars != NULL) {
        *nchars = chars;
    }
    if (flags != NULL) {
        *flags = ascii ? PS_STR_FLAG_ASCII : 0;
    }
}

void ps_str_header(int64_t nbytes, const char *p, int64_t *nchars, int32_t *flags, PsBuf *out) {
    out->len = nbytes;
    out->data = (char *)p;
    ps_str_counts(nbytes, p, nchars, flags);
}

/* ---- UTF-8 cursor helpers (S2, issue #474) ----

A code point is 1 to 4 bytes. The helpers below walk and measure UTF-8 on
buffers the producers already validated (the compiler's literal path and
ps_utf8_decode both reject malformed input), so the fast paths do not
re-check every byte. The ASCII flag makes every ASCII string O(1): the
code-point index is the byte offset. */

int ps_utf8_len(unsigned char c) {
    if (c < 0x80) {
        return 1;
    }
    if ((c & 0xE0) == 0xC0) {
        return 2;
    }
    if ((c & 0xF0) == 0xE0) {
        return 3;
    }
    return 4;
}

/* The byte offset of code point `i` (negative wraps like ps_index), or -1
   when `i` is out of range. A negative index needs the full count first, so
   it pays the same one pass the count itself costs. */
/* The forward-walk memo of ps_str_offset (issue #1936): iteration asks
   for monotonically increasing code-point indexes, so remembering the
   last (index, byte offset) pair of a string turns each step of a `for
   ch in s` loop into one code-point decode instead of a walk from byte
   zero. Sound for the same reason as the scan memo: the slot owns the
   backing it keys, so the address cannot be reused beneath the memo. A
   miss - random access, a different string, a backward
   step - simply walks from the start as before. */
static _Thread_local const char *ps_walk_memo_p[PS_MEMO_SLOTS] = {NULL, NULL, NULL, NULL};
static _Thread_local int64_t ps_walk_memo_n[PS_MEMO_SLOTS] = {-1, -1, -1, -1};
static _Thread_local int64_t ps_walk_memo_idx[PS_MEMO_SLOTS] = {-1, -1, -1, -1};
static _Thread_local int64_t ps_walk_memo_off[PS_MEMO_SLOTS] = {0, 0, 0, 0};

static int64_t ps_str_offset_core(int64_t n, const char *p, int64_t i, int64_t at, int64_t seen) {
    while (at < n && seen < i) {
        at += ps_utf8_len((unsigned char)p[at]);
        seen++;
    }
    return seen == i ? at : -1;
}

/* The memoless entry for memory outside the program backing economy. */
int64_t ps_str_offset_raw(int64_t n, const char *p, int64_t i) {
    if (i < 0) {
        int64_t chars = 0;
        int32_t ascii = 1;
        int64_t lastna = -1;
        ps_str_scan_core(n, p, &chars, &ascii, &lastna);
        i += chars;
        if (i < 0) {
            return -1;
        }
    }
    return ps_str_offset_core(n, p, i, 0, 0);
}

int64_t ps_str_offset(int64_t n, const char *p, int64_t i) {
    int64_t at = 0;
    int64_t seen = 0;
    if (i < 0) {
        int64_t chars = 0;
        int32_t ascii = 1;
        ps_str_scan(n, p, &chars, &ascii);
        i += chars;
        if (i < 0) {
            return -1;
        }
    }
    for (int slot = 0; slot < PS_MEMO_SLOTS; slot++) {
        if (p == ps_walk_memo_p[slot] && n == ps_walk_memo_n[slot] && i >= ps_walk_memo_idx[slot]
            && ps_walk_memo_idx[slot] >= 0 && ps_walk_memo_off[slot] > at) {
            at = ps_walk_memo_off[slot];
            seen = ps_walk_memo_idx[slot];
        }
    }
    int64_t result = ps_str_offset_core(n, p, i, at, seen);
    seen = i;
    if (result >= 0) {
        at = result;
        /* Replace the slot this string already owns when it has one, so a
           backward-and-forward access pattern does not burn two slots on
           one string; otherwise round-robin. */
        int slot = -1;
        for (int s = 0; s < PS_MEMO_SLOTS; s++) {
            if (p == ps_walk_memo_p[s] && n == ps_walk_memo_n[s]) {
                slot = s;
                break;
            }
        }
        if (slot < 0) {
            /* Evict the smallest entry, same argument as the scan memo:
               a walk restart costs proportionally to the position, and
               positions scale with n (issue #1952). */
            slot = 0;
            for (int s = 0; s < PS_MEMO_SLOTS; s++) {
                if (ps_walk_memo_n[s] < ps_walk_memo_n[slot]) {
                    slot = s;
                }
            }
        }
        ps_memo_pin(&ps_walk_memo_p[slot], p);
        ps_walk_memo_n[slot] = n;
        ps_walk_memo_idx[slot] = seen;
        ps_walk_memo_off[slot] = at;
    }
    return result;
}

/* The byte width of the code point at `at` (a lead byte position). */
static int64_t ps_str_char_len(int64_t n, const char *p, int64_t at) {
    int w = ps_utf8_len((unsigned char)p[at]);
    return at + w <= n ? w : n - at;
}

/* The ASCII flag decides the fast path; a buffer whose bytes are all below
   0x80 is the same question the flag answers for well-formed input. */
static int ps_all_ascii(int64_t n, const char *p) {
    /* The memoized scan answers this: iteration over one string hits the
       cache after the first character (issue #1936). */
    int64_t chars = 0;
    int32_t ascii = 1;
    ps_str_scan(n, p, &chars, &ascii);
    return ascii;
}

/* The code-point length of the buffer. */
int64_t ps_str_nchars(int64_t n, const char *p) {
    /* The memoized scan answers the count too, so a loop whose header
       recomputes the length every iteration stays linear (issue #1936). */
    int64_t chars = 0;
    int32_t ascii = 1;
    ps_str_scan(n, p, &chars, &ascii);
    return chars;
}

/* The memoless count for memory outside the program backing economy. */
int64_t ps_str_nchars_raw(int64_t n, const char *p) {
    int64_t chars = 0;
    int32_t ascii = 1;
    int64_t lastna = -1;
    ps_str_scan_core(n, p, &chars, &ascii, &lastna);
    return chars;
}

void ps_grow_init(PsGrow *g) {
    g->data = NULL;
    g->len = 0;
    g->cap = 0;
}

void ps_grow_add(PsGrow *g, const char *p, int64_t n) {
    if (n < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    if (n > INT64_MAX - g->len - 1) {
        ps_raise_code(PS_OVERFLOW);
    }
    if (g->len + n + 1 > g->cap) {
        int64_t cap = g->cap == 0 ? 32 : g->cap;
        while (cap < g->len + n + 1) {
            if (cap > INT64_MAX / 2) {
                ps_raise_code(PS_OVERFLOW);
            }
            cap *= 2;
        }
        char *data = realloc(g->data, (size_t)cap);
        if (data == NULL) {
            abort();
        }
        g->data = data;
        g->cap = cap;
    }
    if (n > 0) {
        memcpy(g->data + g->len, p, (size_t)n);
    }
    g->len += n;
    g->data[g->len] = '\0';
}

void ps_grow_byte(PsGrow *g, unsigned char c) {
    char ch = (char)c;
    ps_grow_add(g, &ch, 1);
}

void ps_grow_finish(PsGrow *g, PsBuf *out) {
    if (g->data == NULL) {
        /* The plain finish answers plain memory in every case: the consumers
           pair it with the system free, so the empty answer cannot be the
           backing copy ps_buf_copy produces. */
        char *empty = malloc(1);
        if (empty == NULL) {
            abort();
        }
        empty[0] = '\0';
        out->len = 0;
        out->data = empty;
        return;
    }
    out->len = g->len;
    out->data = g->data;
    g->data = NULL;
    g->len = 0;
    g->cap = 0;
}

void ps_grow_finish_str(PsGrow *g, PsBuf *out) {
    /* The escaping-string variant: the finished bytes become backing-
       object memory. Stage 1 copies rather than rewrapping the grow
       buffer in place - the headroom-preserving version is the follow-up
       the stage gate measures; the word is written, never read, so the
       copy is the only behavioral difference and it is invisible. */
    ps_buf_copy(out, g->data == NULL ? "" : g->data, g->len);
    free(g->data);
    g->data = NULL;
    g->len = 0;
    g->cap = 0;
}

void ps_str_get(int64_t n, char *p, int64_t i, PsBuf *out) {
    /* s[i] is the i-th code point: a one-byte view on an ASCII string (the
       byte offset is the index), the scanned offset otherwise. */
    if (ps_all_ascii(n, p)) {
        i = ps_index(n, i, "string");
        ps_buf_copy(out, p + i, 1);
        return;
    }
    int64_t at = ps_str_offset(n, p, i);
    if (at < 0) {
        ps_index(ps_str_nchars(n, p), i, "string");
    }
    ps_buf_copy(out, p + at, ps_str_char_len(n, p, at));
}

int64_t ps_buf_at(int64_t n, char *p, int64_t i) {
    i = ps_index(n, i, "string");
    return (unsigned char)p[i];
}

static void ps_trim(int64_t n, const char *p, int which, PsBuf *out) {
    int64_t i = 0;
    int64_t j = n;
    if (which != 2) {
        while (i < j && ps_space((unsigned char)p[i])) {
            i++;
        }
    }
    if (which != 1) {
        while (j > i && ps_space((unsigned char)p[j - 1])) {
            j--;
        }
    }
    ps_buf_copy(out, p + i, j - i);
}

void ps_str_strip(int64_t n, char *p, PsBuf *out) { ps_trim(n, p, 0, out); }
void ps_str_lstrip(int64_t n, char *p, PsBuf *out) { ps_trim(n, p, 1, out); }
void ps_str_rstrip(int64_t n, char *p, PsBuf *out) { ps_trim(n, p, 2, out); }

int32_t ps_str_startswith(int64_t n, char *p, int64_t pn, char *pp) {
    if (pn > n) {
        return 0;
    }
    if (pn == 0) {
        return 1;
    }
    return memcmp(p, pp, (size_t)pn) == 0;
}

int32_t ps_str_endswith(int64_t n, char *p, int64_t pn, char *pp) {
    if (pn > n) {
        return 0;
    }
    if (pn == 0) {
        return 1;
    }
    return memcmp(p + (n - pn), pp, (size_t)pn) == 0;
}

int64_t ps_str_find(int64_t n, char *p, int64_t pn, char *pp) {
    return ps_str_find_from(n, p, pn, pp, 0);
}

int64_t ps_str_find_from(int64_t n, char *p, int64_t pn, char *pp, int64_t start) {
    /* find over code points: the needle's UTF-8 bytes match at exactly one
       code-point boundary (UTF-8 is self-synchronizing, so a byte match
       inside a multi-byte code point cannot happen unless the offsets agree
       with a code-point boundary). The returned offset is already a
       code-point index only on ASCII; the general case counts the code
       points before the match. `start` is a code-point index that CPython
       wraps like a subscript (find("b", -2) searches from the second
       character back), clamped at 0; a start past the end misses unless
       the needle is empty and start is exactly the length (CPython's
       slice semantics: s[len:] is the empty string, s[len+1:] is out of
       range). */
    int64_t chars = ps_str_nchars(n, p);
    if (start < 0) {
        start += chars;
        if (start < 0) {
            start = 0;
        }
    }
    if (start > chars) {
        return -1;
    }
    if (pn == 0) {
        return start;
    }
    int64_t begin = ps_all_ascii(n, p) ? start : ps_str_offset(n, p, start);
    if (begin < 0) {
        return -1;
    }
    if (pn > n - begin) {
        return -1;
    }
    for (int64_t i = begin; i + pn <= n; i++) {
        if (memcmp(p + i, pp, (size_t)pn) == 0) {
            if (ps_all_ascii(n, p)) {
                return i;
            }
            return ps_str_nchars(i, p);
        }
    }
    return -1;
}

int32_t ps_str_eq(int64_t an, char *ap, int64_t bn, char *bp) {
    /* Code-point equality is byte equality: UTF-8 is a bijection between
       code-point sequences and byte sequences, so no decode is needed. */
    PsBuf a = {an, ap};
    PsBuf b = {bn, bp};
    return ps_buf_eq(a, b);
}

int64_t ps_cmp_int_float(int64_t a, double f, int32_t op) {
    /* An int against a float, compared exactly the way CPython does - the
       direct emitter's `_emit_int_float_compare` as a runtime helper so
       the MIR lane answers the same bits. Widening the int side rounds
       past 2**53, so `2**53 + 1 == 2.0**53` would answer True through a
       plain sitofp/fcmp pair. When g != f the rounding is monotone, so
       the ordering of a and f is the ordering of g and f (an equality is
       False). When g == f the two values are within one rounding step:
       the float is then integral, and an int64 compare against the
       truncation decides it. A float at or past 2**63 sits above every
       int64. NaN compares unordered, so `!=` is the only True.
       op: 0 is <, 1 is <=, 2 is >, 3 is >=, 4 is ==, 5 is != */
    double g = (double)a;
    int ne = f != g;
    int ne_out;
    if (op == 0 || op == 1) {
        ne_out = g < f;
    } else if (op == 2 || op == 3) {
        ne_out = g > f;
    } else {
        ne_out = op == 5;
    }
    int inr = f >= -9223372036854775808.0 && f < 9223372036854775808.0;
    double safe = inr ? f : 0.0;
    int64_t truncated = (int64_t)safe;
    int tie;
    switch (op) {
        case 0:
            tie = a < truncated;
            break;
        case 1:
            tie = a <= truncated;
            break;
        case 2:
            tie = a > truncated;
            break;
        case 3:
            tie = a >= truncated;
            break;
        case 4:
            tie = a == truncated;
            break;
        default:
            tie = a != truncated;
            break;
    }
    int above = op == 0 || op == 1 || op == 5;
    int tie_out = inr ? tie : above;
    return ne ? ne_out : tie_out;
}

int32_t ps_str_cmp(int64_t an, char *ap, int64_t bn, char *bp) {
    /* Code-point ordering is byte ordering: UTF-8 preserves code-point
       order, so a memcmp with a length tiebreak is CPython's `<`. */
    int64_t n = an < bn ? an : bn;
    int cmp = n == 0 ? 0 : memcmp(ap, bp, (size_t)n);
    if (cmp < 0) {
        return -1;
    }
    if (cmp > 0) {
        return 1;
    }
    if (an < bn) {
        return -1;
    }
    if (an > bn) {
        return 1;
    }
    return 0;
}

/* The case family. Each function walks code points; the ASCII bytes keep
   the old branch (no table hit), everything else looks up ps_case_map
   (Unicode 16.0.0, generated by scripts/gen_case_tables.py). The full mappings
   match CPython: an expansion (upper of the eszett, fold of the same,
   lower of the dotted I) emits every code point of the mapping. */

static const PsCaseRec *ps_case_find(uint32_t cp) {
    int64_t lo = 0;
    int64_t hi = PS_CASE_MAP_N;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo) / 2;
        if (ps_case_map[mid].cp < cp) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    if (lo < PS_CASE_MAP_N && ps_case_map[lo].cp == cp) {
        return &ps_case_map[lo];
    }
    return NULL;
}

static const char *ps_case_exp(const PsCaseExp *table, int64_t n, uint32_t cp, uint32_t *len) {
    int64_t lo = 0;
    int64_t hi = n;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo) / 2;
        if (table[mid].cp < cp) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    if (lo < n && table[lo].cp == cp) {
        *len = table[lo].len;
        return ps_case_pool + table[lo].off;
    }
    *len = 0;
    return NULL;
}

typedef enum {
    PS_CASE_TO_UPPER = 0,
    PS_CASE_TO_LOWER = 1,
    PS_CASE_TO_FOLD = 2,
    PS_CASE_TO_TITLE = 3
} PsCaseKind;

/* The Cased / Case_Ignorable properties from the generated tables. */
static int ps_case_cased(uint32_t cp) {
    if (cp < 0x80) {
        return (cp >= 'a' && cp <= 'z') || (cp >= 'A' && cp <= 'Z');
    }
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL && (rec->flags & PS_CASE_F_CASED) != 0;
}

/* The Cased property for callers outside ps_rt.c (the S3 predicates in
   ps_more.c): shared with the case family so the property has one owner. */
int ps_str_cased(uint32_t cp) {
    return ps_case_cased(cp);
}

/* Whether the upper/lower mapping changes this code point, for callers
   outside ps_rt.c (the S3 predicates). The multi-character expansions (the
   eszett's upper is "SS") count as a change: CPython's isupper/islower
   follow the Unicode category (Lu and Lt are upper, Ll is lower), and an
   expansion source is by definition not its own opposite case (the eszett
   is Ll, the titlecase digraphs are Lt). */
int ps_str_upper_moves(uint32_t cp) {
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL && rec->up != cp;
}

int ps_str_lower_moves(uint32_t cp) {
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL && rec->lo != cp;
}

static int ps_case_ignorable(uint32_t cp) {
    if (cp < 0x80) {
        return cp == 0x27 || cp == 0x2E || cp == 0x3A || cp == 0x5E || cp == 0x60;
    }
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL && (rec->flags & PS_CASE_F_IGNORABLE) != 0;
}

/* The Final_Sigma context: the sigma at `cps[at]` is final when preceded by
   a cased code point (skipping case-ignorables backwards) and not followed
   by one (skipping case-ignorables forwards, end of string counts as
   not-cased). */
static int ps_sigma_final(const uint32_t *cps, int64_t n, int64_t at) {
    int64_t j = at - 1;
    while (j >= 0 && ps_case_ignorable(cps[j])) {
        j--;
    }
    if (j < 0 || !ps_case_cased(cps[j])) {
        return 0;
    }
    int64_t k = at + 1;
    while (k < n && ps_case_ignorable(cps[k])) {
        k++;
    }
    return k >= n || !ps_case_cased(cps[k]);
}

/* Decode the code point starting at p[at] (n is the byte length). Writes
   the code point and its width; invalid UTF-8 cannot reach the case
   functions (the decoder validated the bytes). */
static void ps_case_decode(int64_t n, const char *p, int64_t at, uint32_t *cp, int *w) {
    unsigned char c = (unsigned char)p[at];
    if (c < 0x80) {
        *cp = c;
        *w = 1;
        return;
    }
    int width = ps_utf8_len(c);
    uint32_t v = 0;
    switch (width) {
    case 2:
        v = (uint32_t)(c & 0x1F);
        break;
    case 3:
        v = (uint32_t)(c & 0x0F);
        break;
    default:
        v = (uint32_t)(c & 0x07);
        break;
    }
    for (int k = 1; k < width && at + k < n; k++) {
        v = (v << 6) | (uint32_t)((unsigned char)p[at + k] & 0x3F);
    }
    *cp = v;
    *w = width;
}

/* Emit one code point as UTF-8. */
static void ps_case_emit_cp(PsGrow *g, uint32_t want) {
    if (want < 0x80) {
        ps_grow_byte(g, (unsigned char)want);
    } else if (want < 0x800) {
        ps_grow_byte(g, (unsigned char)(0xC0 | (want >> 6)));
        ps_grow_byte(g, (unsigned char)(0x80 | (want & 0x3F)));
    } else if (want < 0x10000) {
        ps_grow_byte(g, (unsigned char)(0xE0 | (want >> 12)));
        ps_grow_byte(g, (unsigned char)(0x80 | ((want >> 6) & 0x3F)));
        ps_grow_byte(g, (unsigned char)(0x80 | (want & 0x3F)));
    } else {
        ps_grow_byte(g, (unsigned char)(0xF0 | (want >> 18)));
        ps_grow_byte(g, (unsigned char)(0x80 | ((want >> 12) & 0x3F)));
        ps_grow_byte(g, (unsigned char)(0x80 | ((want >> 6) & 0x3F)));
        ps_grow_byte(g, (unsigned char)(0x80 | (want & 0x3F)));
    }
}

/* True when the code point's title mapping is the identity: the titlecase
   letters swapcase to themselves (unlike the digraph upper letters, whose
   title mapping moves). */
static int ps_case_is_title_identity(uint32_t cp) {
    uint32_t tlen = 0;
    const char *ts = ps_case_exp(ps_case_exp_title, PS_CASE_EXP_TITLE_N, cp, &tlen);
    if (ts == NULL) {
        /* Not in the specials table: the title mapping is the upper
           mapping, which differs for every char with both directions
           differing - the only callers of this predicate. */
        return 0;
    }
    char buf[4];
    int w = 0;
    if (cp < 0x80) {
        buf[w++] = (char)cp;
    } else if (cp < 0x800) {
        buf[w++] = (char)(0xC0 | (cp >> 6));
        buf[w++] = (char)(0x80 | (cp & 0x3F));
    } else if (cp < 0x10000) {
        buf[w++] = (char)(0xE0 | (cp >> 12));
        buf[w++] = (char)(0x80 | ((cp >> 6) & 0x3F));
        buf[w++] = (char)(0x80 | (cp & 0x3F));
    } else {
        buf[w++] = (char)(0xF0 | (cp >> 18));
        buf[w++] = (char)(0x80 | ((cp >> 12) & 0x3F));
        buf[w++] = (char)(0x80 | ((cp >> 6) & 0x3F));
        buf[w++] = (char)(0x80 | (cp & 0x3F));
    }
    return tlen == (uint32_t)w && memcmp(ts, buf, (size_t)w) == 0;
}

/* The lower mapping of one code point inside a sequence: the final-sigma
   rule maps U+03A3 to U+03C2 in final position. `cps` may be NULL when the
   caller only has the single code point (then the context is empty). */
static uint32_t ps_case_lower_cp(const uint32_t *cps, int64_t n, int64_t at, uint32_t cp) {
    if (cp == 0x3A3 && cps != NULL && ps_sigma_final(cps, n, at)) {
        return 0x3C2;
    }
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL ? rec->lo : cp;
}

/* The replacement for one code point under `kind`: appended to `g`.
   The title kind uses the title mapping (the specials table, then upper)
   at a word start and the lower mapping otherwise; lower expands the
   final sigma. Returns nothing; *prev_cased receives the Cased property
   of the input code point (the title word scan feeds it back). */
static void ps_case_apply(PsGrow *g, uint32_t cp, PsCaseKind kind, int title_first, const uint32_t *cps, int64_t n, int64_t at, int *prev_cased) {
    const PsCaseRec *rec = ps_case_find(cp);
    uint32_t want;
    /* The kind whose expansion table answers a PS_CASE_EXP want: the
       non-start path of title lowers, so its expansions are lower ones. */
    PsCaseKind exp_kind = kind;
    if (kind == PS_CASE_TO_UPPER) {
        want = rec != NULL ? rec->up : cp;
    } else if (kind == PS_CASE_TO_LOWER) {
        want = ps_case_lower_cp(cps, n, at, cp);
    } else if (kind == PS_CASE_TO_FOLD) {
        want = rec != NULL ? rec->fold : cp;
    } else {
        /* Title: the specials table first (the titlecase letters and the
           eszett), then the upper mapping for a word start, the lower
           mapping otherwise. */
        uint32_t tlen = 0;
        const char *ts = title_first ? ps_case_exp(ps_case_exp_title, PS_CASE_EXP_TITLE_N, cp, &tlen) : NULL;
        if (ts != NULL) {
            ps_grow_add(g, ts, (int64_t)tlen);
            *prev_cased = ps_case_cased(cp);
            return;
        }
        if (title_first) {
            want = rec != NULL ? rec->up : cp;
        } else {
            want = ps_case_lower_cp(cps, n, at, cp);
            exp_kind = PS_CASE_TO_LOWER;
        }
    }
    if (want == PS_CASE_EXP) {
        const PsCaseExp *table = exp_kind == PS_CASE_TO_UPPER ? ps_case_exp_up
                                 : exp_kind == PS_CASE_TO_LOWER ? ps_case_exp_lo
                                 : exp_kind == PS_CASE_TO_TITLE ? ps_case_exp_up
                                                              : ps_case_exp_fold;
        int64_t n_exp = exp_kind == PS_CASE_TO_UPPER ? PS_CASE_EXP_UP_N
                        : exp_kind == PS_CASE_TO_LOWER ? PS_CASE_EXP_LO_N
                        : exp_kind == PS_CASE_TO_TITLE ? PS_CASE_EXP_UP_N
                                                       : PS_CASE_EXP_FOLD_N;
        uint32_t len = 0;
        const char *s = ps_case_exp(table, n_exp, cp, &len);
        if (s != NULL && len > 0) {
            ps_grow_add(g, s, (int64_t)len);
            *prev_cased = ps_case_cased(cp);
            return;
        }
        /* The expansion table of this kind has no entry: fall through to
           the single-value path. */
    }
    /* A single-code-point mapping: emit the mapped value as UTF-8. The
       identity (want == cp) lands here too, which is the unmapped pass-
       through the case functions need. */
    ps_case_emit_cp(g, want);
    *prev_cased = ps_case_cased(cp);
}

/* Decode the whole byte string into a code-point array (allocation via
   malloc; the case functions abort on OOM like the rest of the runtime). */
static uint32_t *ps_casecps(int64_t n, const char *p, int64_t *out_n) {
    int64_t cap = n + 1;
    uint32_t *cps = malloc((size_t)cap * sizeof(uint32_t));
    if (cps == NULL) {
        abort();
    }
    int64_t at = 0;
    int64_t m = 0;
    while (at < n) {
        uint32_t cp;
        int w;
        ps_case_decode(n, p, at, &cp, &w);
        cps[m++] = cp;
        at += w;
    }
    *out_n = m;
    return cps;
}

static void ps_case_run(int64_t n, const char *p, PsCaseKind kind, PsBuf *out) {
    uint32_t *cps = NULL;
    int64_t m = 0;
    if (n > 0) {
        cps = ps_casecps(n, p, &m);
    }
    PsGrow g;
    ps_grow_init(&g);
    int word_start = 1;
    for (int64_t i = 0; i < m; i++) {
        int prev_cased = 0;
        ps_case_apply(&g, cps[i], kind, kind == PS_CASE_TO_TITLE && word_start, cps, m, i, &prev_cased);
        word_start = !prev_cased;
    }
    free(cps);
    ps_grow_finish_str(&g, out);
}

void ps_str_upper(int64_t n, char *p, PsBuf *out) { ps_case_run(n, p, PS_CASE_TO_UPPER, out); }
void ps_str_lower(int64_t n, char *p, PsBuf *out) { ps_case_run(n, p, PS_CASE_TO_LOWER, out); }
void ps_str_title(int64_t n, const char *p, PsBuf *out) { ps_case_run(n, p, PS_CASE_TO_TITLE, out); }
void ps_str_capitalize(int64_t n, const char *p, PsBuf *out) {
    /* CPython's capitalize: the first code point takes the title mapping,
       every following one the context-aware lower (the final-sigma rule
       sees the whole string). */
    uint32_t *cps = NULL;
    int64_t m = 0;
    if (n > 0) {
        cps = ps_casecps(n, p, &m);
    }
    PsGrow g;
    ps_grow_init(&g);
    for (int64_t i = 0; i < m; i++) {
        int prev_cased = 0;
        ps_case_apply(&g, cps[i], PS_CASE_TO_TITLE, i == 0, cps, m, i, &prev_cased);
    }
    free(cps);
    ps_grow_finish_str(&g, out);
}
void ps_str_casefold(int64_t n, const char *p, PsBuf *out) { ps_case_run(n, p, PS_CASE_TO_FOLD, out); }
void ps_str_swapcase(int64_t n, const char *p, PsBuf *out) {
    /* CPython's swapcase: a lower code point takes the full upper mapping,
       an upper one the context-aware lower (the final-sigma rule applies),
       everything else is identity. The tables classify a code point by
       which mapping directions differ from identity: only up differs means
       a lower char, only lo differs an upper char, and both differing is
       an Lt (title == identity, swaps to itself) or a digraph Lu (title !=
       identity, swaps down). */
    uint32_t *cps = NULL;
    int64_t m = 0;
    if (n > 0) {
        cps = ps_casecps(n, p, &m);
    }
    PsGrow g;
    ps_grow_init(&g);
    for (int64_t i = 0; i < m; i++) {
        uint32_t cp = cps[i];
        const PsCaseRec *rec = ps_case_find(cp);
        int up_diff = rec != NULL && rec->up != cp;
        int lo_diff = rec != NULL && rec->lo != cp;
        int prev_cased = 0;
        if (up_diff && !lo_diff) {
            ps_case_apply(&g, cp, PS_CASE_TO_UPPER, 0, cps, m, i, &prev_cased);
        } else if (lo_diff && (!up_diff || !ps_case_is_title_identity(cp))) {
            ps_case_apply(&g, cp, PS_CASE_TO_LOWER, 0, cps, m, i, &prev_cased);
        } else {
            ps_case_emit_cp(&g, cp);
        }
    }
    free(cps);
    ps_grow_finish_str(&g, out);
}

void ps_str_repeat(int64_t n, char *p, int64_t count, PsBuf *out) {
    if (count < 0) {
        count = 0;
    }
    if (count != 0 && n > INT64_MAX / count) {
        ps_raise_code(PS_OVERFLOW);
    }
    int64_t total = n * count;
    char *q = ps_str_backing((int64_t)(total));
    if (q == NULL) {
        abort();
    }
    for (int64_t i = 0; i < count; i++) {
        memcpy(q + i * n, p, (size_t)n);
    }
    q[total] = '\0';
    out->len = total;
    out->data = q;
}

void ps_str_replace(int64_t n, char *p, int64_t on, char *op, int64_t nn, char *np, PsBuf *out) {
    if (on == 0) {
        if (n > INT64_MAX - 1 || (nn > 0 && (n + 1) > INT64_MAX / nn)) {
            ps_raise_code(PS_OVERFLOW);
        }
        int64_t total = (n + 1) * nn + n;
        char *q = ps_str_backing((int64_t)(total));
        if (q == NULL) {
            abort();
        }
        char *w = q;
        for (int64_t i = 0; i < n; i++) {
            if (nn > 0) {
                memcpy(w, np, (size_t)nn);
                w += nn;
            }
            *w++ = p[i];
        }
        if (nn > 0) {
            memcpy(w, np, (size_t)nn);
            w += nn;
        }
        *w = '\0';
        out->len = total;
        out->data = q;
        return;
    }
    int64_t count = 0;
    for (int64_t i = 0; i + on <= n;) {
        if (memcmp(p + i, op, (size_t)on) == 0) {
            count++;
            i += on;
        } else {
            i++;
        }
    }
    int64_t total = n + count * (nn - on);
    if (total < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    char *q = ps_str_backing((int64_t)(total));
    if (q == NULL) {
        abort();
    }
    char *w = q;
    for (int64_t i = 0; i < n;) {
        if (i + on <= n && memcmp(p + i, op, (size_t)on) == 0) {
            if (nn > 0) {
                memcpy(w, np, (size_t)nn);
                w += nn;
            }
            i += on;
        } else {
            *w++ = p[i++];
        }
    }
    *w = '\0';
    out->len = total;
    out->data = q;
}

static int64_t ps_double_to_i64(double y) {
    if (isnan(y)) {
        ps_raise_cstr(PS_VALUE, "cannot convert float NaN to integer");
    }
    if (isinf(y) || y >= 9223372036854775808.0 || y < -9223372036854775808.0) {
        ps_raise_cstr(PS_OVERFLOW, "cannot convert float to i64");
    }
    return (int64_t)y;
}

int64_t ps_float_to_int(double x) { return ps_double_to_i64(trunc(x)); }

int64_t ps_math_floor(double x) { return ps_double_to_i64(floor(x)); }
int64_t ps_math_ceil(double x) { return ps_double_to_i64(ceil(x)); }
int64_t ps_math_trunc(double x) { return ps_double_to_i64(trunc(x)); }

double ps_math_asin(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x < -1.0 || x > 1.0) {
        ps_raise_cstr(PS_VALUE, "expected a number in range from -1 up to 1");
    }
    return asin(x);
}

double ps_math_acos(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x < -1.0 || x > 1.0) {
        ps_raise_cstr(PS_VALUE, "expected a number in range from -1 up to 1");
    }
    return acos(x);
}

double ps_math_atan(double x) { return atan(x); }

static double ps_hyperbolic(double x, double (*fn)(double)) {
    double r = fn(x);
    if (isfinite(x) && isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_sinh(double x) { return ps_hyperbolic(x, sinh); }
double ps_math_cosh(double x) { return ps_hyperbolic(x, cosh); }
double ps_math_tanh(double x) { return tanh(x); }
double ps_math_asinh(double x) { return asinh(x); }

double ps_math_acosh(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x < 1.0) {
        ps_raise_cstr(PS_VALUE, "expected argument value not less than 1");
    }
    return acosh(x);
}

double ps_math_atanh(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x <= -1.0 || x >= 1.0) {
        ps_raise_cstr(PS_VALUE, "expected a number between -1 and 1");
    }
    return atanh(x);
}

double ps_math_degrees(double x) { return x * (180.0 / 3.14159265358979323846); }
double ps_math_radians(double x) { return x * (3.14159265358979323846 / 180.0); }

double ps_math_fmod(double x, double y) {
    if (isnan(y)) {
        return y;
    }
    if (isinf(x) || y == 0.0) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    return fmod(x, y);
}

int64_t ps_math_factorial(int64_t n) {
    if (n < 0) {
        ps_raise_cstr(PS_VALUE, "factorial() not defined for negative values");
    }
    uint64_t acc = 1;
    for (int64_t i = 2; i <= n; i++) {
        uint64_t next = acc * (uint64_t)i;
        if (next / (uint64_t)i != acc) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
        acc = next;
    }
    return (int64_t)acc;
}

int64_t ps_math_lcm(int64_t a, int64_t b) {
    uint64_t ua = a < 0 ? 0 - (uint64_t)a : (uint64_t)a;
    uint64_t ub = b < 0 ? 0 - (uint64_t)b : (uint64_t)b;
    if (ua == 0 || ub == 0) {
        return 0;
    }
    uint64_t x = ua;
    uint64_t y = ub;
    while (y != 0) {
        uint64_t t = x % y;
        x = y;
        y = t;
    }
    uint64_t prod = (ua / x) * ub;
    if (prod > (uint64_t)INT64_MAX) {
        ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
    }
    return (int64_t)prod;
}

/* The integer helpers (issue #493). CPython's ints are arbitrary precision,
   so a result that does not fit an i64 raises the same OverflowError the
   `factorial` helper raises; the values that fit agree digit for digit. */
int64_t ps_math_comb(int64_t n, int64_t k) {
    if (n < 0) {
        ps_raise_cstr(PS_VALUE, "n must be a non-negative integer");
    }
    if (k < 0) {
        ps_raise_cstr(PS_VALUE, "k must be a non-negative integer");
    }
    if (k > n) {
        return 0;
    }
    if (k > n - k) {
        k = n - k;
    }
    __int128 acc = 1;
    for (int64_t i = 1; i <= k; i++) {
        /* The partial value is C(n-k+i, i), an integer at every step, so the
           division is exact. */
        acc = acc * (__int128)(n - k + i) / (__int128)i;
        if (acc > (__int128)INT64_MAX) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
    }
    return (int64_t)acc;
}

int64_t ps_math_perm(int64_t n, int64_t k) {
    if (n < 0) {
        ps_raise_cstr(PS_VALUE, "n must be a non-negative integer");
    }
    if (k < 0) {
        ps_raise_cstr(PS_VALUE, "k must be a non-negative integer");
    }
    if (k > n) {
        return 0;
    }
    __int128 acc = 1;
    for (int64_t i = 0; i < k; i++) {
        acc = acc * (__int128)(n - i);
        if (acc > (__int128)INT64_MAX) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
    }
    return (int64_t)acc;
}

int64_t ps_math_isqrt(int64_t n) {
    if (n < 0) {
        ps_raise_cstr(PS_VALUE, "isqrt() argument must be nonnegative");
    }
    if (n < 2) {
        return n;
    }
    int64_t r = (int64_t)sqrt((double)n);
    /* The double root is off by at most one for the magnitudes an i64
       reaches, so the correction loops settle on the exact floor. */
    while (r > 0 && r > n / r) {
        r--;
    }
    while (r + 1 <= n / (r + 1)) {
        r++;
    }
    return r;
}

/* The float helpers (issue #493). Each one is the libm function CPython
   calls, so the digits agree with the oracle. */
double ps_math_copysign(double x, double y) { return copysign(x, y); }

double ps_math_cbrt(double x) { return cbrt(x); }

double ps_math_erf(double x) { return erf(x); }

double ps_math_erfc(double x) { return erfc(x); }

/* The gamma family (issue #493). CPython 3.14 computes `math.gamma` and
   `math.lgamma` with its own Lanczos approximation (Modules/mathmodule.c in
   CPython 3.14), not with the platform libm: the libm tgamma and lgamma
   differ from CPython's by an ulp or two, and the oracle diff reads the
   digits. The code below is a port of that implementation (PSF License
   Agreement; see docs/reference/runtime-pack.md), so `math.gamma(0.5)`
   spells the same digits here as it does on the oracle. */
#define PS_PI 3.14159265358979323846
#define PS_LANCZOS_N 13
static const double ps_lanczos_g = 6.024680040776729583740234375;
static const double ps_lanczos_g_minus_half = 5.524680040776729583740234375;
static const double ps_lanczos_num_coeffs[PS_LANCZOS_N] = {
    23531376880.410759688572007674451636754734846804940,
    42919803642.649098768957899047001988850926355848959,
    35711959237.355668049440185451547166705960488635843,
    17921034426.037209699919755754458931112671403265390,
    6039542586.3520280050642916443072979210699388420708,
    1439720407.3117216736632230727949123939715485786772,
    248874557.86205415651146038641322942321632125127801,
    31426415.585400194380614231628318205362874684987640,
    2876370.6289353724412254090516208496135991145378768,
    186056.26539522349504029498971604569928220784236328,
    8071.6720023658162106380029022722506138218516325024,
    210.82427775157934587250973392071336271166969580291,
    2.5066282746310002701649081771338373386264310793408
};

/* The denominator is x*(x+1)*...*(x+LANCZOS_N-2). */
static const double ps_lanczos_den_coeffs[PS_LANCZOS_N] = {
    0.0, 39916800.0, 120543840.0, 150917976.0, 105258076.0, 45995730.0,
    13339535.0, 2637558.0, 357423.0, 32670.0, 1925.0, 66.0, 1.0};

/* The gamma values for the small positive integers, 1 through 22. */
#define PS_NGAMMA_INTEGRAL 23
static const double ps_gamma_integral[PS_NGAMMA_INTEGRAL] = {
    1.0, 1.0, 2.0, 6.0, 24.0, 120.0, 720.0, 5040.0, 40320.0, 362880.0,
    3628800.0, 39916800.0, 479001600.0, 6227020800.0, 87178291200.0,
    1307674368000.0, 20922789888000.0, 355687428096000.0,
    6402373705728000.0, 121645100408832000.0, 2432902008176640000.0,
    51090942171709440000.0, 1124000727777607680000.0,
};

static double ps_sinpi(double x) {
    double y = fmod(fabs(x), 2.0);
    double r;
    int n = (int)round(2.0 * y);
    switch (n) {
    case 0:
        r = sin(PS_PI * y);
        break;
    case 1:
        r = cos(PS_PI * (y - 0.5));
        break;
    case 2:
        /* Not -sin(pi*(y-1.0)): that gives -0.0 where this gives 0.0. */
        r = sin(PS_PI * (1.0 - y));
        break;
    case 3:
        r = -cos(PS_PI * (y - 1.5));
        break;
    default:
        r = sin(PS_PI * (y - 2.0));
        break;
    }
    return copysign(1.0, x) * r;
}

/* Lanczos' sum L_g(x), for positive x. The rational function is evaluated
   in 1/x for the large x, where the plain form would overflow. */
static double ps_lanczos_sum(double x) {
    double num = 0.0;
    double den = 0.0;
    if (x < 5.0) {
        for (int i = PS_LANCZOS_N; --i >= 0;) {
            num = num * x + ps_lanczos_num_coeffs[i];
            den = den * x + ps_lanczos_den_coeffs[i];
        }
    } else {
        for (int i = 0; i < PS_LANCZOS_N; i++) {
            num = num / x + ps_lanczos_num_coeffs[i];
            den = den / x + ps_lanczos_den_coeffs[i];
        }
    }
    return num / den;
}

static double ps_tgamma(double x) {
    double absx;
    double r;
    double y;
    double z;
    double sqrtpow;

    if (!isfinite(x)) {
        if (isnan(x) || x > 0.0) {
            return x;
        }
        errno = EDOM;
        return NAN;
    }
    if (x == 0.0) {
        errno = EDOM;
        return copysign(INFINITY, x);
    }
    if (x == floor(x)) {
        if (x < 0.0) {
            errno = EDOM;
            return NAN;
        }
        if (x <= (double)PS_NGAMMA_INTEGRAL) {
            return ps_gamma_integral[(int)x - 1];
        }
    }
    absx = fabs(x);
    if (absx < 1e-20) {
        r = 1.0 / x;
        if (isinf(r)) {
            errno = ERANGE;
        }
        return r;
    }
    if (absx > 200.0) {
        if (x < 0.0) {
            return 0.0 / ps_sinpi(x);
        }
        errno = ERANGE;
        return INFINITY;
    }
    y = absx + ps_lanczos_g_minus_half;
    /* The error in the sum x+g-0.5, which the correction below folds in. */
    if (absx > ps_lanczos_g_minus_half) {
        double q = y - absx;
        z = q - ps_lanczos_g_minus_half;
    } else {
        double q = y - ps_lanczos_g_minus_half;
        z = q - absx;
    }
    z = z * ps_lanczos_g / y;
    if (x < 0.0) {
        r = -PS_PI / ps_sinpi(absx) / absx * exp(y) / ps_lanczos_sum(absx);
        r -= z * r;
        if (absx < 140.0) {
            r /= pow(y, absx - 0.5);
        } else {
            sqrtpow = pow(y, absx / 2.0 - 0.25);
            r /= sqrtpow;
            r /= sqrtpow;
        }
    } else {
        r = ps_lanczos_sum(absx) / exp(y);
        r += z * r;
        if (absx < 140.0) {
            r *= pow(y, absx - 0.5);
        } else {
            sqrtpow = pow(y, absx / 2.0 - 0.25);
            r *= sqrtpow;
            r *= sqrtpow;
        }
    }
    if (isinf(r)) {
        errno = ERANGE;
    }
    return r;
}

static double ps_lgamma(double x) {
    double r;
    double absx;

    if (!isfinite(x)) {
        if (isnan(x)) {
            return x;
        }
        return INFINITY;
    }
    if (x == floor(x) && x <= 2.0) {
        if (x <= 0.0) {
            errno = EDOM;
            return INFINITY;
        }
        return 0.0;
    }
    absx = fabs(x);
    if (absx < 1e-20) {
        return -log(absx);
    }
    r = log(ps_lanczos_sum(absx)) - ps_lanczos_g;
    r += (absx - 0.5) * (log(absx + ps_lanczos_g - 0.5) - 1);
    if (x < 0.0) {
        r = log(PS_PI) - log(fabs(ps_sinpi(absx))) - log(absx) - r;
    }
    if (isinf(r)) {
        errno = ERANGE;
    }
    return r;
}

/* CPython's `math.gamma` and `math.lgamma` raise a ValueError naming the
   argument when the argument is a non-positive integer, and an OverflowError
   when the result overflows. */
static void ps_math_value_error(const char *prefix, double x) {
    char repr[64];
    snprintf(repr, sizeof repr, "%.17g", x);
    if (strpbrk(repr, ".eEnN") == NULL) {
        /* CPython's repr keeps the `.0` on a whole number. */
        size_t len = strlen(repr);
        if (len + 3 < sizeof repr) {
            repr[len] = '.';
            repr[len + 1] = '0';
            repr[len + 2] = '\0';
        }
    }
    char msg[192];
    snprintf(msg, sizeof msg, "%s, got %s", prefix, repr);
    ps_raise_cstr(PS_VALUE, msg);
}

double ps_math_gamma(double x) {
    errno = 0;
    double r = ps_tgamma(x);
    if (errno == EDOM) {
        ps_math_value_error("expected a noninteger or positive integer", x);
    }
    if (errno == ERANGE && !(fabs(r) < 1.5)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_lgamma(double x) {
    errno = 0;
    double r = ps_lgamma(x);
    if (errno == EDOM) {
        ps_math_value_error("expected a noninteger or positive integer", x);
    }
    if (errno == ERANGE && !(fabs(r) < 1.5)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

/* `math.fsum`: the exact partials sum. The partials list holds
   non-overlapping partial sums; the fold at the end rounds once, which is
   what makes `fsum([0.1, 0.2, 0.3])` spell 0.6 and `fsum([1e16, 1.0,
   -1e16])` come out 1.0. The algorithm is CPython's `msum` (Raymond
   Hettinger's recipe with Mark Dickinson's exact partials), ported from
   Modules/mathmodule.c in CPython 3.14 (PSF License Agreement; see
   docs/reference/runtime-pack.md). */
static double ps_fsum_doubles(const double *xs, int64_t n) {
    int64_t cap = 32;
    int64_t m = 0;
    double *partials = (double *)malloc((size_t)cap * sizeof(double));
    if (partials == NULL) {
        abort();
    }
    double special_sum = 0.0;
    double inf_sum = 0.0;
    for (int64_t k = 0; k < n; k++) {
        double x = xs[k];
        double xsave = x;
        int64_t i = 0;
        for (int64_t j = 0; j < m; j++) {
            double y = partials[j];
            if (fabs(x) < fabs(y)) {
                double t = x;
                x = y;
                y = t;
            }
            double hi = x + y;
            double yr = hi - x;
            double lo = y - yr;
            if (lo != 0.0) {
                partials[i++] = lo;
            }
            x = hi;
        }
        m = i;
        if (x != 0.0) {
            if (!isfinite(x)) {
                /* A non-finite partial is either an intermediate overflow or
                   a non-finite summand. */
                if (isfinite(xsave)) {
                    free(partials);
                    ps_raise_cstr(PS_OVERFLOW, "intermediate overflow in fsum");
                }
                if (isinf(xsave)) {
                    inf_sum += xsave;
                }
                special_sum += xsave;
                m = 0;
            } else {
                if (m >= cap) {
                    cap = cap * 2;
                    double *grown = (double *)realloc(partials, (size_t)cap * sizeof(double));
                    if (grown == NULL) {
                        free(partials);
                        abort();
                    }
                    partials = grown;
                }
                partials[m++] = x;
            }
        }
    }
    double result = 0.0;
    if (special_sum != 0.0) {
        if (isnan(inf_sum)) {
            free(partials);
            ps_raise_cstr(PS_VALUE, "-inf + inf in fsum");
        }
        result = special_sum;
    } else {
        double hi = 0.0;
        double lo = 0.0;
        if (m > 0) {
            hi = partials[--m];
            /* Sum the partials from the top and stop when the sum turns
               inexact. */
            while (m > 0) {
                double x = hi;
                double y = partials[--m];
                hi = x + y;
                double yr = hi - x;
                lo = y - yr;
                if (lo != 0.0) {
                    break;
                }
            }
            /* The half-even rounding across several partials: the sign of
               the last partial decides the tie. */
            if (m > 0 && ((lo < 0.0 && partials[m - 1] < 0.0) || (lo > 0.0 && partials[m - 1] > 0.0))) {
                double y = lo * 2.0;
                double x = hi + y;
                double yr = x - hi;
                if (y == yr) {
                    hi = x;
                }
            }
        }
        result = hi;
    }
    free(partials);
    return result;
}

double ps_math_fsum_f64(PsSeq *s) {
    int64_t n = ps_seq_len(s);
    if (n == 0) {
        return 0.0;
    }
    double *xs = (double *)malloc((size_t)n * sizeof(double));
    if (xs == NULL) {
        abort();
    }
    for (int64_t i = 0; i < n; i++) {
        double item;
        memcpy(&item, (char *)s->data + (size_t)i * (size_t)s->elem, sizeof item);
        xs[i] = item;
    }
    double result = ps_fsum_doubles(xs, n);
    free(xs);
    return result;
}

double ps_math_fsum_i64(PsSeq *s) {
    int64_t n = ps_seq_len(s);
    if (n == 0) {
        return 0.0;
    }
    double *xs = (double *)malloc((size_t)n * sizeof(double));
    if (xs == NULL) {
        abort();
    }
    for (int64_t i = 0; i < n; i++) {
        int64_t item;
        memcpy(&item, (char *)s->data + (size_t)i * (size_t)s->elem, sizeof item);
        xs[i] = (double)item;
    }
    double result = ps_fsum_doubles(xs, n);
    free(xs);
    return result;
}

/* `math.prod`: the product of the elements. An int list keeps the int type
   (an empty list is 1), a float list stays a float. */
int64_t ps_math_prod_i64(PsSeq *s) {
    int64_t acc = 1;
    int64_t n = ps_seq_len(s);
    for (int64_t i = 0; i < n; i++) {
        int64_t item;
        memcpy(&item, (char *)s->data + (size_t)i * (size_t)s->elem, sizeof item);
        if (__builtin_mul_overflow(acc, item, &acc)) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
    }
    return acc;
}

double ps_math_prod_f64(PsSeq *s) {
    double acc = 1.0;
    int64_t n = ps_seq_len(s);
    for (int64_t i = 0; i < n; i++) {
        double item;
        memcpy(&item, (char *)s->data + (size_t)i * (size_t)s->elem, sizeof item);
        acc = acc * item;
    }
    return acc;
}

double ps_math_sqrt(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x < 0) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    return sqrt(x);
}

double ps_math_fabs(double x) { return fabs(x); }

static double ps_finite(double x, double (*fn)(double)) {
    if (isinf(x)) {
        ps_raise_cstr(PS_VALUE, "expected a finite input");
    }
    return fn(x);
}

double ps_math_sin(double x) { return ps_finite(x, sin); }
double ps_math_cos(double x) { return ps_finite(x, cos); }
double ps_math_tan(double x) { return ps_finite(x, tan); }

double ps_math_exp(double x) {
    if (isnan(x)) {
        return x;
    }
    double r = exp(x);
    if (isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

static double ps_positive(double x, double (*fn)(double)) {
    if (isnan(x)) {
        return x;
    }
    if (!(x > 0.0)) {
        ps_raise_cstr(PS_VALUE, "expected a positive input");
    }
    return fn(x);
}

double ps_math_log(double x) { return ps_positive(x, log); }
double ps_math_log2(double x) { return ps_positive(x, log2); }
double ps_math_log10(double x) { return ps_positive(x, log10); }

/* `math.log(x, base)`: CPython divides the two natural logarithms, so the
   base form inherits the same positive-input check on both sides. */
double ps_math_log_base(double x, double base) {
    double num = ps_math_log(x);
    double den = ps_math_log(base);
    if (den == 0.0) {
        ps_raise_cstr(PS_ZERO_DIV, "division by zero");
    }
    return num / den;
}

double ps_math_hypot(double x, double y) {
    double r = hypot(x, y);
    if (isfinite(x) && isfinite(y) && isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_atan2(double y, double x) { return atan2(y, x); }

int64_t ps_math_gcd(int64_t a, int64_t b) {
    uint64_t x = a < 0 ? 0 - (uint64_t)a : (uint64_t)a;
    uint64_t y = b < 0 ? 0 - (uint64_t)b : (uint64_t)b;
    while (y != 0) {
        uint64_t t = x % y;
        x = y;
        y = t;
    }
    if (x > (uint64_t)INT64_MAX) {
        ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
    }
    return (int64_t)x;
}

int32_t ps_math_isclose(double a, double b, double rel_tol, double abs_tol) {
    if (rel_tol < 0.0 || abs_tol < 0.0) {
        ps_raise_cstr(PS_VALUE, "tolerances must be non-negative");
    }
    if (a == b) {
        return 1;
    }
    if (isinf(a) || isinf(b)) {
        return 0;
    }
    double diff = fabs(b - a);
    return (diff <= fabs(rel_tol * b) || diff <= fabs(rel_tol * a) || diff <= abs_tol) ? 1 : 0;
}

double ps_math_pow(double x, double y) {
    if (isnan(x)) {
        return pow(x, y);
    }
    if (x == 0.0 && y < 0.0 && !isnan(y)) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    if (x < 0.0 && !isnan(y)) {
        double t = trunc(y);
        if (t != y) {
            ps_raise_cstr(PS_VALUE, "math domain error");
        }
    }
    double r = pow(x, y);
    if (isfinite(x) && isfinite(y) && isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

static int64_t ps_slice_at(int64_t n, int64_t i, int64_t present, int64_t fallback) {
    if (!present) {
        return fallback;
    }
    if (i < 0) {
        if (n == 0 || i < -n) {
            return 0;
        }
        i += n;
    }
    if (i < 0) {
        return 0;
    }
    if (i > n) {
        return n;
    }
    return i;
}

static void ps_slice_bounds(
    int64_t n, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t *lo, int64_t *hi
) {
    int64_t left = ps_slice_at(n, start, has_start, 0);
    int64_t right = ps_slice_at(n, stop, has_stop, n);
    if (right < left) {
        right = left;
    }
    *lo = left;
    *hi = right;
}

static void ps_slice_step_ok(int64_t step) {
    if (step == 0) {
        ps_raise_cstr(PS_VALUE, "slice step cannot be zero");
    }
}

static int64_t ps_slice_count(int64_t lo, int64_t hi, int64_t step) {
    if (hi <= lo) {
        return 0;
    }
    int64_t span = hi - lo;
    int64_t count = span / step;
    if (span % step != 0) {
        count++;
    }
    return count;
}

/* Negative steps clamp like CPython: wrap negatives, then pin to [-1, n-1].
   Missing start defaults to n-1, missing stop to -1 (walk through index 0). */
static int64_t ps_slice_at_neg(int64_t n, int64_t i, int64_t present, int64_t fallback) {
    if (!present) {
        return fallback;
    }
    if (i < 0) {
        i += n;
    }
    if (i < 0) {
        return -1;
    }
    if (i > n - 1) {
        return n - 1;
    }
    return i;
}

static void ps_slice_bounds_neg(
    int64_t n, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t *lo, int64_t *hi
) {
    *lo = ps_slice_at_neg(n, start, has_start, n - 1);
    *hi = ps_slice_at_neg(n, stop, has_stop, -1);
}

static int64_t ps_slice_count_neg(int64_t from, int64_t to, int64_t step) {
    if (from <= to) {
        return 0;
    }
    return (from - to - 1) / (-step) + 1;
}

void ps_buf_slice(
    int64_t n, const char *p, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t step, PsBuf *out
) {
    /* A bytes slice counts bytes: one index is one byte, so the bounds
       arithmetic runs over n directly (no ASCII fast path, no code-point
       scan). The step-1 result is a view; a stepped slice copies the
       bytes it picks. Issue #1416. */
    ps_slice_step_ok(step);
    if (step > 0) {
        int64_t lo = 0;
        int64_t hi = 0;
        ps_slice_bounds(n, start, stop, has_start, has_stop, &lo, &hi);
        if (step == 1) {
            ps_buf_copy(out, p + lo, hi - lo);
            return;
        }
        int64_t count = ps_slice_count(lo, hi, step);
        if (count == 0) {
            ps_view(out, "", 0);
            return;
        }
        char *q = ps_str_backing((int64_t)(count));
        if (q == NULL) {
            abort();
        }
        int64_t i = lo;
        for (int64_t w = 0; w < count; w++) {
            q[w] = p[i];
            i += step;
        }
        q[count] = '\0';
        out->len = count;
        out->data = q;
        return;
    }
    int64_t lo = 0;
    int64_t hi = 0;
    ps_slice_bounds_neg(n, start, stop, has_start, has_stop, &lo, &hi);
    int64_t count = ps_slice_count_neg(lo, hi, step);
    if (count == 0) {
        ps_view(out, "", 0);
        return;
    }
    char *q = ps_str_backing((int64_t)(count));
    if (q == NULL) {
        abort();
    }
    int64_t i = lo;
    for (int64_t w = 0; w < count; w++) {
        q[w] = p[i];
        i += step;
    }
    q[count] = '\0';
    out->len = count;
    out->data = q;
}

void ps_str_slice(
    int64_t n, const char *p, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t step, PsBuf *out
) {
    /* Slice bounds are code-point bounds. An ASCII string keeps the byte
       arithmetic (the flag makes one code point one byte); a non-ASCII
       string maps both ends through the O(n) scan once each. The step-1
       result is a view; a stepped slice copies the code points it picks. */
    ps_slice_step_ok(step);
    if (step > 0) {
        int64_t lo = 0;
        int64_t hi = 0;
        if (ps_all_ascii(n, p)) {
            ps_slice_bounds(n, start, stop, has_start, has_stop, &lo, &hi);
            if (step == 1) {
                ps_buf_copy(out, p + lo, hi - lo);
                return;
            }
            int64_t count = ps_slice_count(lo, hi, step);
            if (count == 0) {
                ps_view(out, "", 0);
                return;
            }
            char *q = ps_str_backing((int64_t)(count));
            if (q == NULL) {
                abort();
            }
            int64_t i = lo;
            for (int64_t w = 0; w < count; w++) {
                q[w] = p[i];
                i += step;
            }
            q[count] = '\0';
            out->len = count;
            out->data = q;
            return;
        }
        int64_t chars = ps_str_nchars(n, p);
        ps_slice_bounds(chars, start, stop, has_start, has_stop, &lo, &hi);
        int64_t at = ps_str_offset(n, p, lo);
        int64_t end = hi >= chars ? n : ps_str_offset(n, p, hi);
        if (step == 1) {
            ps_buf_copy(out, p + at, end - at);
            return;
        }
        int64_t count = ps_slice_count(lo, hi, step);
        if (count == 0) {
            ps_view(out, "", 0);
            return;
        }
        PsGrow grow;
        ps_grow_init(&grow);
        int64_t i = lo;
        for (int64_t w = 0; w < count; w++) {
            int64_t off = ps_str_offset(n, p, i);
            ps_grow_add(&grow, p + off, ps_str_char_len(n, p, off));
            i += step;
        }
        ps_grow_finish_str(&grow, out);
        return;
    }
    /* Negative step: code-point indices, walked right to left. */
    int64_t chars = ps_str_nchars(n, p);
    int64_t lo = 0;
    int64_t hi = 0;
    ps_slice_bounds_neg(chars, start, stop, has_start, has_stop, &lo, &hi);
    int64_t count = ps_slice_count_neg(lo, hi, step);
    if (count == 0) {
        ps_view(out, "", 0);
        return;
    }
    PsGrow grow;
    ps_grow_init(&grow);
    int64_t i = lo;
    for (int64_t w = 0; w < count; w++) {
        int64_t off = ps_str_offset(n, p, i);
        ps_grow_add(&grow, p + off, ps_str_char_len(n, p, off));
        i += step;
    }
    ps_grow_finish_str(&grow, out);
}

PsSeq *ps_seq_slice(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t step) {
    ps_slice_step_ok(step);
    int64_t lo = 0;
    int64_t hi = 0;
    if (step < 0) {
        ps_slice_bounds_neg(s->len, start, stop, has_start, has_stop, &lo, &hi);
    } else {
        ps_slice_bounds(s->len, start, stop, has_start, has_stop, &lo, &hi);
    }
    if (step == 1) {
        int64_t count = hi - lo;
        PsSeq *out = ps_seq_new_k(s->elem, count, s->cell_kind);
        if (count > 0 && s->data != NULL) {
            memcpy(out->data, (char *)s->data + (size_t)lo * (size_t)s->elem, (size_t)count * (size_t)s->elem);
            for (int64_t w = 0; w < count; w++) {
                ps_seq_cell_retain(out, (char *)out->data + (size_t)w * (size_t)s->elem);
            }
        }
        return out;
    }
    int64_t count = step < 0 ? ps_slice_count_neg(lo, hi, step) : ps_slice_count(lo, hi, step);
    PsSeq *out = ps_seq_new_k(s->elem, count, s->cell_kind);
    if (count > 0 && s->data != NULL) {
        int64_t i = lo;
        for (int64_t w = 0; w < count; w++) {
            void *out_cell = (char *)out->data + (size_t)w * (size_t)s->elem;
            memcpy(out_cell, (char *)s->data + (size_t)i * (size_t)s->elem, (size_t)s->elem);
            ps_seq_cell_retain(out, out_cell);
            i += step;
        }
    }
    return out;
}

/* `xs[a:b] = items` with the step-1 bounds of ps_seq_slice. Grows through the
same capacity policy as ps_seq_push, then shifts the tail once. */
void ps_seq_splice(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, PsSeq *items) {
    int64_t lo = 0;
    int64_t hi = 0;
    ps_slice_bounds(s->len, start, stop, has_start, has_stop, &lo, &hi);
    if (items->elem != s->elem) {
        ps_raise_code(PS_VALUE);
    }
    int64_t drop = hi - lo;
    int64_t add = items->len;
    int64_t len = s->len - drop + add;
    if (len > s->cap) {
        int64_t cap = s->cap == 0 ? 4 : s->cap;
        while (cap < len) {
            cap *= 2;
        }
        if ((uint64_t)cap > UINT64_MAX / (uint64_t)s->elem) {
            ps_raise_code(PS_OVERFLOW);
        }
        void *data = realloc(s->data, (size_t)cap * (size_t)s->elem);
        if (data == NULL) {
            abort();
        }
        s->data = data;
        s->cap = cap;
    }
    /* Acquire the incoming member references before any old cell can end:
       the insertion source can share objects with the dropped window (or be
       the same sequence). The raw self-splice snapshot below is still needed
       because the memmove can overwrite the cells the copy reads. */
    int counted = s->elem == (int64_t)sizeof(PsBuf);
    if (counted) {
        for (int64_t w = 0; w < add; w++) {
            ps_seq_cell_retain(items, (char *)items->data + (size_t)w * (size_t)items->elem);
        }
    }
    char **dropped = NULL;
    if (counted && drop > 0) {
        dropped = malloc((size_t)drop * sizeof(char *));
        if (dropped == NULL) {
            abort();
        }
        for (int64_t w = 0; w < drop; w++) {
            PsBuf *cell = (PsBuf *)((char *)s->data + (size_t)(lo + w) * (size_t)s->elem);
            dropped[w] = (char *)cell->data;
        }
    }
    /* `xs[a:b] = xs` reads its own cells; snapshot them before the shift. */
    void *src = items->data;
    void *held = NULL;
    if (items == s && add > 0) {
        held = malloc((size_t)add * (size_t)s->elem);
        if (held == NULL) {
            abort();
        }
        memcpy(held, items->data, (size_t)add * (size_t)s->elem);
        src = held;
    }
    /* A same-length replacement leaves the tail exactly where it sits:
       the memmove would copy it onto itself, so the splice of a window
       inside a long list costs the window, not the list (issue #1947). */
    if (drop != add) {
        memmove(
            (char *)s->data + (size_t)(lo + add) * (size_t)s->elem,
            (char *)s->data + (size_t)hi * (size_t)s->elem,
            (size_t)(s->len - hi) * (size_t)s->elem
        );
    }
    if (add > 0) {
        memcpy((char *)s->data + (size_t)lo * (size_t)s->elem, src, (size_t)add * (size_t)s->elem);
    }
    s->len = len;
    free(held);
    if (dropped != NULL) {
        for (int64_t w = 0; w < drop; w++) {
            ps_rt_str_release(dropped[w]);
        }
        free(dropped);
    }
    ps_seq_index_invalidate(s);
}

void ps_seq_fill_splice(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, void *cell, int64_t count) {
    /* `xs[a:b] = [v] * k` without materializing the multiply: the splice
       semantics of ps_seq_splice with the source generated in place. List
       multiply shallow-copies the same object into every slot, so filling
       the cell bytes into each slot is exactly the materialized behavior
       (issue #2059). */
    int64_t lo = 0;
    int64_t hi = 0;
    ps_slice_bounds(s->len, start, stop, has_start, has_stop, &lo, &hi);
    int64_t add = count > 0 ? count : 0;
    int64_t drop = hi - lo;
    int64_t len = s->len - drop + add;
    if (len > s->cap) {
        int64_t cap = s->cap == 0 ? 4 : s->cap;
        while (cap < len) {
            cap *= 2;
        }
        if ((uint64_t)cap > UINT64_MAX / (uint64_t)s->elem) {
            ps_raise_code(PS_OVERFLOW);
        }
        void *data = realloc(s->data, (size_t)cap * (size_t)s->elem);
        if (data == NULL) {
            abort();
        }
        s->data = data;
        s->cap = cap;
    }
    int counted = s->elem == (int64_t)sizeof(PsBuf);
    if (counted) {
        for (int64_t w = 0; w < add; w++) {
            ps_rt_str_retain((char *)((PsBuf *)cell)->data);
        }
    }
    char **dropped = NULL;
    if (counted && drop > 0) {
        dropped = malloc((size_t)drop * sizeof(char *));
        if (dropped == NULL) {
            abort();
        }
        for (int64_t w = 0; w < drop; w++) {
            PsBuf *old_cell = (PsBuf *)((char *)s->data + (size_t)(lo + w) * (size_t)s->elem);
            dropped[w] = (char *)old_cell->data;
        }
    }
    if (drop != add) {
        memmove(
            (char *)s->data + (size_t)(lo + add) * (size_t)s->elem,
            (char *)s->data + (size_t)hi * (size_t)s->elem,
            (size_t)(s->len - hi) * (size_t)s->elem
        );
    }
    if (add > 0) {
        char *dst = (char *)s->data + (size_t)lo * (size_t)s->elem;
        memcpy(dst, cell, (size_t)s->elem);
        /* Exponential fill: one element is in place, so double it - log2(add)
           copies of growing size instead of add fixed-cost memcpy calls. The
           copy never overlaps: chunk is at most the already-filled length. */
        int64_t copied = 1;
        while (copied < add) {
            int64_t chunk = copied < add - copied ? copied : add - copied;
            memcpy(dst + (size_t)copied * (size_t)s->elem, dst, (size_t)chunk * (size_t)s->elem);
            copied += chunk;
        }
    }
    s->len = len;
    if (dropped != NULL) {
        for (int64_t w = 0; w < drop; w++) {
            ps_rt_str_release(dropped[w]);
        }
        free(dropped);
    }
    ps_seq_index_invalidate(s);
}

static int ps_ascii_space(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f';
}

static int ps_text_space(unsigned char c) { return ps_space(c) || c == 0x85 || c == 0xa0; }

static void ps_push_view(PsSeq *seq, const char *p, int64_t n) {
    PsBuf piece;
    ps_buf_copy(&piece, p, n);
    ps_seq_push(seq, &piece);
}

PsSeq *ps_str_split(int64_t n, const char *p, int64_t sn, const char *sp, int64_t mode) {
    /* The members are fresh copies owned by their cells (ps_push_view moves
       a ps_buf_copy product into the sequence), so the result carries the
       str cell kind: the teardown walk releases each member exactly once. */
    PsSeq *seq = ps_seq_new_k(sizeof(PsBuf), 0, 1);

    if (mode == 0 && sn == 0) {
        ps_raise_cstr(PS_VALUE, "empty separator");
    }
    if (mode != 0) {
        int64_t i = 0;
        while (i < n) {
            unsigned char c = (unsigned char)p[i];
            int space = mode == 2 ? ps_ascii_space(c) : ps_text_space(c);
            if (space) {
                i++;
                continue;
            }
            int64_t j = i + 1;
            while (j < n) {
                unsigned char d = (unsigned char)p[j];
                int gap = mode == 2 ? ps_ascii_space(d) : ps_text_space(d);
                if (gap) {
                    break;
                }
                j++;
            }
            ps_push_view(seq, p + i, j - i);
            i = j;
        }
        return seq;
    }
    int64_t i = 0;
    while (i <= n) {
        int64_t j = i;
        int found = 0;
        while (j + sn <= n) {
            if (memcmp(p + j, sp, (size_t)sn) == 0) {
                found = 1;
                break;
            }
            j++;
        }
        if (!found) {
            ps_push_view(seq, p + i, n - i);
            break;
        }
        ps_push_view(seq, p + i, j - i);
        i = j + sn;
        if (i == n) {
            ps_push_view(seq, p + n, 0);
            break;
        }
    }
    return seq;
}

void ps_str_join(int64_t n, const char *sep, PsSeq *parts, PsBuf *out) {
    if (parts->elem != (int64_t)sizeof(PsBuf)) {
        ps_raise_cstr(PS_VALUE, "join takes a list of str or bytes");
    }
    if (parts->len == 0) {
        ps_buf_copy(out, "", 0);
        return;
    }
    int64_t total = 0;
    for (int64_t i = 0; i < parts->len; i++) {
        PsBuf piece;
        memcpy(&piece, (char *)parts->data + (size_t)i * sizeof(PsBuf), sizeof(PsBuf));
        if (i > 0) {
            if (n < 0 || total > INT64_MAX - n) {
                ps_raise_code(PS_OVERFLOW);
            }
            total += n;
        }
        if (piece.len < 0 || total > INT64_MAX - piece.len) {
            ps_raise_code(PS_OVERFLOW);
        }
        total += piece.len;
    }
    char *q = ps_str_backing((int64_t)(total));
    if (q == NULL) {
        abort();
    }
    char *w = q;
    for (int64_t i = 0; i < parts->len; i++) {
        PsBuf piece;
        memcpy(&piece, (char *)parts->data + (size_t)i * sizeof(PsBuf), sizeof(PsBuf));
        if (i > 0 && n > 0) {
            memcpy(w, sep, (size_t)n);
            w += n;
        }
        if (piece.len > 0) {
            memcpy(w, piece.data, (size_t)piece.len);
            w += piece.len;
        }
    }
    *w = '\0';
    out->len = total;
    out->data = q;
}

/* ascii encode is the latin-1 walk with the boundary at U+007F: the
   strict raise names the character, the code-point position and the
   range, the way CPython does. */
void ps_ascii_encode(int64_t n, const char *p, PsBuf *out) {
    int64_t pos = 0;
    int64_t at = 0;
    while (at < n) {
        unsigned char c = (unsigned char)p[at];
        unsigned int cp = c;
        int w = 1;
        if (c >= 0x80) {
            w = ps_utf8_len(c);
            cp = (unsigned int)(c & (w == 2 ? 0x1F : w == 3 ? 0x0F : 0x07));
            for (int k = 1; k < w && at + k < n; k++) {
                cp = (cp << 6) | (unsigned int)((unsigned char)p[at + k] & 0x3F);
            }
        }
        if (cp > 0x7F) {
            char msg[128];
            if (cp < 0x100) {
                snprintf(msg, sizeof msg, "'ascii' codec can't encode character '\\x%02x' in position %lld: ordinal not in range(128)", cp, (long long)pos);
            } else if (cp < 0x10000) {
                snprintf(msg, sizeof msg, "'ascii' codec can't encode character '\\u%04x' in position %lld: ordinal not in range(128)", cp, (long long)pos);
            } else {
                snprintf(msg, sizeof msg, "'ascii' codec can't encode character '\\U%08x' in position %lld: ordinal not in range(128)", cp, (long long)pos);
            }
            ps_raise_cstr(PS_UNICODEENCODE, msg);
        }
        pos++;
        at += w;
    }
    ps_buf_copy(out, p, n);
}

/* ascii decode copies the bytes when every one is ASCII; a high byte
   raises with the byte, the position and the range, CPython's words. */
void ps_ascii_decode(int64_t n, const char *p, PsBuf *out) {
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if (c >= 0x80) {
            char msg[96];
            snprintf(msg, sizeof msg, "'ascii' codec can't decode byte 0x%02x in position %lld: ordinal not in range(128)", (unsigned)c, (long long)i);
            ps_raise_cstr(PS_UNICODEDECODE, msg);
        }
    }
    ps_buf_copy(out, p, n);
}

void ps_utf8_encode(int64_t n, const char *p, PsBuf *out) {
    /* encode("utf-8"): the buffer holds code points as UTF-8 already, so
       this is a copy. The name is kept for the emitter's ABI stability; the
       Latin-1 lifting the old two-byte body did is gone with the model. */
    ps_buf_copy(out, p, n);
}

void ps_utf8_decode(int64_t n, const char *p, PsBuf *out) {
    /* decode("utf-8") over raw bytes: one to four byte sequences, with
       CPython's rejections (surrogates, overlongs, above U+10FFFF,
       continuation or truncated tails) as ValueError-family raises. The
       valid result is the bytes themselves, so validation is the work. */
    int64_t i = 0;
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        if (c < 0x80) {
            i++;
            continue;
        }
        unsigned int cp;
        int w;
        if ((c & 0xE0) == 0xC0) {
            w = 2;
            cp = (unsigned int)(c & 0x1F);
        } else if ((c & 0xF0) == 0xE0) {
            w = 3;
            cp = (unsigned int)(c & 0x0F);
        } else if ((c & 0xF8) == 0xF0) {
            w = 4;
            cp = (unsigned int)(c & 0x07);
        } else {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid continuation byte");
        }
        if (i + w > n) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: unexpected end of data");
        }
        for (int k = 1; k < w; k++) {
            unsigned char cc = (unsigned char)p[i + k];
            if ((cc & 0xC0) != 0x80) {
                ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid continuation byte");
            }
            cp = (cp << 6) | (unsigned int)(cc & 0x3F);
        }
        if (w == 2 && cp < 0x80) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid start byte");
        }
        if (w == 3 && cp < 0x800) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid start byte");
        }
        if (w == 4 && cp < 0x10000) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid start byte");
        }
        if (cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: code point out of range");
        }
        i += w;
    }
    ps_buf_copy(out, p, n);
}

/* The first byte offset at which `p` stops being strict UTF-8, or -1 when
   all `n` bytes are valid. `*why` names CPython's reason for the first bad
   sequence. The text I/O boundaries (stdin, text files, argv, the
   environment) call this: the OS hands over bytes, and a str holds only
   valid code points, so a bad sequence is a named UnicodeDecodeError, never
   a silent replacement (the S6 surrogate policy, decision D88). */
int64_t ps_utf8_first_error(int64_t n, const char *p, const char **why) {
    int64_t i = 0;
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        int w;
        unsigned int cp;
        unsigned char lo = 0x80;
        unsigned char hi = 0xBF;
        if (c < 0x80) {
            i++;
            continue;
        }
        if (c >= 0xC2 && c <= 0xDF) {
            w = 2;
            cp = c & 0x1F;
        } else if (c >= 0xE0 && c <= 0xEF) {
            w = 3;
            cp = c & 0x0F;
            if (c == 0xE0) {
                lo = 0xA0;
            } else if (c == 0xED) {
                hi = 0x9F;
            }
        } else if (c >= 0xF0 && c <= 0xF4) {
            w = 4;
            cp = c & 0x07;
            if (c == 0xF0) {
                lo = 0x90;
            } else if (c == 0xF4) {
                hi = 0x8F;
            }
        } else {
            *why = "invalid start byte";
            return i;
        }
        for (int k = 1; k < w; k++) {
            if (i + k >= n) {
                *why = "unexpected end of data";
                return i;
            }
            unsigned char cc = (unsigned char)p[i + k];
            if (cc < (k == 1 ? lo : 0x80) || cc > (k == 1 ? hi : 0xBF)) {
                *why = "invalid continuation byte";
                return i;
            }
            cp = (cp << 6) | (cc & 0x3F);
        }
        (void)cp;
        i += w;
    }
    return -1;
}

/* Raise UnicodeDecodeError when `p` is not strict UTF-8. `what` names the
   source in the message tail (`sys.argv[1]`, `os.environ['HOME']`); NULL
   leaves the CPython wording unchanged. */
void ps_utf8_require(int64_t n, const char *p, const char *what) {
    const char *why = NULL;
    int64_t at = ps_utf8_first_error(n, p, &why);
    if (at < 0) {
        return;
    }
    char msg[256];
    if (what != NULL) {
        snprintf(msg, sizeof msg, "'utf-8' codec can't decode byte 0x%02x in position %lld: %s (%s)",
                 (unsigned)(unsigned char)p[at], (long long)at, why, what);
    } else {
        snprintf(msg, sizeof msg, "'utf-8' codec can't decode byte 0x%02x in position %lld: %s",
                 (unsigned)(unsigned char)p[at], (long long)at, why);
    }
    ps_raise_cstr(PS_UNICODEDECODE, msg);
}

void ps_latin1_encode(int64_t n, const char *p, PsBuf *out) {
    /* encode("latin-1") is one byte per code point, not the UTF-8 form:
       the walk re-decodes the buffer and emits the low byte, and a code
       point above U+00FF raises with CPython's own words - the character,
       the code-point position and the range reminder. */
    char *q = ps_str_backing((int64_t)(n));
    if (q == NULL) {
        abort();
    }
    int64_t total = 0;
    int64_t pos = 0;
    int64_t at = 0;
    while (at < n) {
        unsigned char c = (unsigned char)p[at];
        unsigned int cp = c;
        int w = 1;
        if (c >= 0x80) {
            w = ps_utf8_len(c);
            cp = (unsigned int)(c & (w == 2 ? 0x1F : w == 3 ? 0x0F : 0x07));
            for (int k = 1; k < w && at + k < n; k++) {
                cp = (cp << 6) | (unsigned int)((unsigned char)p[at + k] & 0x3F);
            }
        }
        if (cp > 0xFF) {
            char msg[128];
            if (cp < 0x10000) {
                snprintf(msg, sizeof msg, "'latin-1' codec can't encode character '\\u%04x' in position %lld: ordinal not in range(256)", cp, (long long)pos);
            } else {
                snprintf(msg, sizeof msg, "'latin-1' codec can't encode character '\\U%08x' in position %lld: ordinal not in range(256)", cp, (long long)pos);
            }
            ps_raise_cstr(PS_UNICODEENCODE, msg);
        }
        q[total++] = (char)cp;
        pos++;
        at += w;
    }
    q[total] = '\0';
    out->len = total;
    out->data = q;
}
void ps_latin1_decode(int64_t n, const char *p, PsBuf *out) {
    /* decode("latin-1"): every byte becomes the code point of the same
       value, so the UTF-8 encoding of the result is the bytes lifted
       through the two/three-byte forms. */
    PsGrow grow;
    ps_grow_init(&grow);
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if (c < 0x80) {
            ps_grow_byte(&grow, c);
        } else {
            ps_grow_byte(&grow, (unsigned char)(0xC0 | (c >> 6)));
            ps_grow_byte(&grow, (unsigned char)(0x80 | (c & 0x3F)));
        }
    }
    ps_grow_finish_str(&grow, out);
}

void ps_i64_str(int64_t v, PsBuf *out) {
    char tmp[32];
    int wrote = snprintf(tmp, sizeof tmp, "%lld", (long long)v);
    if (wrote < 0) {
        ps_raise_cstr(PS_VALUE, "int to str failed");
    }
    ps_buf_copy(out, tmp, wrote);
}

static void ps_normalize_exp(char *tmp) {
    char *exp = strchr(tmp, 'e');
    if (exp == NULL) {
        exp = strchr(tmp, 'E');
    }
    if (exp == NULL) {
        return;
    }
    *exp = 'e';
    char *digits = exp + 1;
    int sign = 1;
    if (*digits == '+') {
        digits++;
    } else if (*digits == '-') {
        sign = -1;
        digits++;
    }
    int value = 0;
    while (*digits >= '0' && *digits <= '9') {
        value = value * 10 + (*digits - '0');
        digits++;
    }
    snprintf(exp, 8, "e%c%02d", sign < 0 ? '-' : '+', value);
}

void ps_f64_str(double v, PsBuf *out) {
    char tmp[128];
    if (isnan(v)) {
        ps_buf_copy(out, "nan", 3);
        return;
    }
    if (isinf(v)) {
        ps_buf_copy(out, signbit(v) ? "-inf" : "inf", signbit(v) ? 4 : 3);
        return;
    }
    if (v == 0.0) {
        ps_buf_copy(out, signbit(v) ? "-0.0" : "0.0", signbit(v) ? 4 : 3);
        return;
    }
    int prec = 1;
    for (; prec <= 17; prec++) {
        snprintf(tmp, sizeof tmp, "%.*g", prec, v);
        char *end = NULL;
        double back = strtod(tmp, &end);
        if (end != tmp && end != NULL && *end == '\0' && back == v) {
            break;
        }
    }
    int has_dot = 0;
    int has_exp = 0;
    for (char *cursor = tmp; *cursor != '\0'; cursor++) {
        if (*cursor == '.') {
            has_dot = 1;
        }
        if (*cursor == 'e' || *cursor == 'E') {
            has_exp = 1;
        }
    }
    if (!has_dot && !has_exp) {
        size_t len = strlen(tmp);
        if (len + 3 < sizeof tmp) {
            tmp[len] = '.';
            tmp[len + 1] = '0';
            tmp[len + 2] = '\0';
        }
    }
    if (has_exp) {
        /* CPython's repr keeps the fixed notation while the exponent sits
           in [-4, 16): `10.0` is `10.0`, `1e+16` stays scientific. Re-render
           the same significant digits in the plain form. */
        int expval = 0;
        int seen_e = 0;
        int expneg = 0;
        for (char *cursor = tmp; *cursor != '\0'; cursor++) {
            if (*cursor == 'e' || *cursor == 'E') {
                seen_e = 1;
                expneg = *(cursor + 1) == '-';
                cursor++;
                expval = 0;
                continue;
            }
            if (seen_e && *cursor >= '0' && *cursor <= '9') {
                expval = expval * 10 + (*cursor - '0');
            }
        }
        if (expneg) {
            expval = -expval;
        }
        if (expval >= -4 && expval < 16) {
            int frac = prec - 1 - expval;
            if (frac < 0) {
                frac = 0;
            }
            snprintf(tmp, sizeof tmp, "%.*f", frac, v);
            if (strchr(tmp, '.') == NULL && strlen(tmp) + 2 < sizeof tmp) {
                size_t len = strlen(tmp);
                tmp[len] = '.';
                tmp[len + 1] = '0';
                tmp[len + 2] = '\0';
            }
        } else {
            ps_normalize_exp(tmp);
        }
    }
    ps_buf_copy(out, tmp, (int64_t)strlen(tmp));
}

static int64_t ps_seq_i64(PsSeq *s, int64_t index) {
    int64_t value = 0;
    memcpy(&value, (char *)s->data + (size_t)index * (size_t)s->elem, sizeof(int64_t));
    return value;
}

int64_t ps_bisect_left(PsSeq *s, int64_t key) {
    if (s->elem != (int64_t)sizeof(int64_t)) {
        ps_raise_cstr(PS_VALUE, "bisect takes a list of int");
    }
    int64_t lo = 0;
    int64_t hi = s->len;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo) / 2;
        if (ps_seq_i64(s, mid) < key) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return lo;
}

int64_t ps_bisect_right(PsSeq *s, int64_t key) {
    if (s->elem != (int64_t)sizeof(int64_t)) {
        ps_raise_cstr(PS_VALUE, "bisect takes a list of int");
    }
    int64_t lo = 0;
    int64_t hi = s->len;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo) / 2;
        if (ps_seq_i64(s, mid) <= key) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return lo;
}

/* The issue #493 math tail. The scalar rows keep CPython 3.14's edge
   behavior from Modules/mathmodule.c; dist and sumprod take the two list
   arguments the lowerer passes as PsSeq pointers. */

double ps_math_ulp(double x) {
    if (isnan(x)) {
        return x;
    }
    x = fabs(x);
    if (isinf(x)) {
        return x;
    }
    double x2 = nextafter(x, INFINITY);
    if (isinf(x2)) {
        x2 = nextafter(x, -INFINITY);
        return x - x2;
    }
    return x2 - x;
}

double ps_math_nextafter(double x, double y) { return nextafter(x, y); }

double ps_math_modf_first(double x) {
    if (isinf(x) || isnan(x)) {
        return isnan(x) ? x : copysign(0.0, x);
    }
    double whole;
    return modf(x, &whole);
}

double ps_math_modf_second(double x) {
    if (isinf(x) || isnan(x)) {
        return x;
    }
    double whole;
    (void)modf(x, &whole);
    return whole;
}

double ps_math_frexp_first(double x) {
    if (!isfinite(x) || x == 0.0) {
        return x;
    }
    int e;
    return frexp(x, &e);
}

int64_t ps_math_frexp_second(double x) {
    if (!isfinite(x) || x == 0.0) {
        return 0;
    }
    int e;
    (void)frexp(x, &e);
    return e;
}

double ps_math_ldexp(double x, int64_t exp) {
    if (x == 0.0 || !isfinite(x)) {
        return x;
    }
    if (exp > INT_MAX) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    if (exp < INT_MIN) {
        return copysign(0.0, x);
    }
    double r = ldexp(x, (int)exp);
    if (isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_expm1(double x) {
    if (isnan(x)) {
        return x;
    }
    double r = expm1(x);
    if (isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_log1p(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x <= -1.0) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    double r = log1p(x);
    if (isnan(r)) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    return r;
}

double ps_math_fma(double x, double y, double z) {
    double r = fma(x, y, z);
    if (isnan(r) && !isnan(x) && !isnan(y) && !isnan(z)) {
        ps_raise_cstr(PS_VALUE, "invalid operation in fma");
    }
    if (isinf(r) && isfinite(x) && isfinite(y) && isfinite(z)) {
        ps_raise_cstr(PS_OVERFLOW, "overflow in fma");
    }
    return r;
}

/* The extended-precision pieces CPython's math.dist and math.sumprod use.
   DoubleLength and TripleLength follow the Ogita/Rump/Oishi algorithms in
   Modules/mathmodule.c; dl_mul relies on the C99 fma contract. */

typedef struct {
    double hi;
    double lo;
} PsDoubleLength;

typedef struct {
    double hi;
    double lo;
    double tiny;
} PsTripleLength;

static PsDoubleLength ps_dl_fast_sum(double a, double b) {
    double x = a + b;
    double y = (a - x) + b;
    return (PsDoubleLength){x, y};
}

static PsDoubleLength ps_dl_sum(double a, double b) {
    double x = a + b;
    double z = x - a;
    double y = (a - (x - z)) + (b - z);
    return (PsDoubleLength){x, y};
}

static PsDoubleLength ps_dl_mul(double x, double y) {
    double z = x * y;
    double zz = fma(x, y, -z);
    return (PsDoubleLength){z, zz};
}

static PsTripleLength ps_tl_fma(double x, double y, PsTripleLength total) {
    PsDoubleLength pr = ps_dl_mul(x, y);
    PsDoubleLength sm = ps_dl_sum(total.hi, pr.hi);
    PsDoubleLength r1 = ps_dl_sum(total.lo, pr.lo);
    PsDoubleLength r2 = ps_dl_sum(r1.hi, sm.lo);
    return (PsTripleLength){sm.hi, r2.hi, total.tiny + r1.lo + r2.lo};
}

static double ps_tl_to_d(PsTripleLength total) {
    PsDoubleLength last = ps_dl_sum(total.lo, total.hi);
    return total.tiny + last.lo + last.hi;
}

static double ps_vector_norm(int64_t n, double *vec, double max, int found_nan) {
    if (isinf(max)) {
        return max;
    }
    if (found_nan) {
        return NAN;
    }
    if (max == 0.0 || n <= 1) {
        return max;
    }
    int max_e;
    (void)frexp(max, &max_e);
    if (max_e < -1023) {
        for (int64_t i = 0; i < n; i++) {
            vec[i] /= DBL_MIN;
        }
        return DBL_MIN * ps_vector_norm(n, vec, max / DBL_MIN, found_nan);
    }
    double scale = ldexp(1.0, -max_e);
    double csum = 1.0;
    double frac1 = 0.0;
    double frac2 = 0.0;
    for (int64_t i = 0; i < n; i++) {
        double x = vec[i] * scale;
        PsDoubleLength pr = ps_dl_mul(x, x);
        PsDoubleLength sm = ps_dl_fast_sum(csum, pr.hi);
        csum = sm.hi;
        frac1 += pr.lo;
        frac2 += sm.lo;
    }
    double h = sqrt(csum - 1.0 + (frac1 + frac2));
    PsDoubleLength pr = ps_dl_mul(-h, h);
    PsDoubleLength sm = ps_dl_fast_sum(csum, pr.hi);
    csum = sm.hi;
    frac1 += pr.lo;
    frac2 += sm.lo;
    double x = csum - 1.0 + (frac1 + frac2);
    h += x / (2.0 * h);
    return h / scale;
}

static void ps_seq_f64_at(PsSeq *s, int64_t index, double *out) {
    memcpy(out, (char *)s->data + (size_t)index * (size_t)s->elem, sizeof *out);
}

double ps_math_dist_f64(PsSeq *p, PsSeq *q) {
    int64_t n = ps_seq_len(p);
    if (n != ps_seq_len(q)) {
        ps_raise_cstr(PS_VALUE, "both points must have the same number of dimensions");
    }
    if (n == 0) {
        return 0.0;
    }
    double *diffs = (double *)malloc((size_t)n * sizeof(double));
    if (diffs == NULL) {
        abort();
    }
    double max = 0.0;
    int found_nan = 0;
    for (int64_t i = 0; i < n; i++) {
        double px;
        double qx;
        ps_seq_f64_at(p, i, &px);
        ps_seq_f64_at(q, i, &qx);
        double x = fabs(px - qx);
        diffs[i] = x;
        found_nan |= (int)isnan(x);
        if (x > max) {
            max = x;
        }
    }
    double result = ps_vector_norm(n, diffs, max, found_nan);
    free(diffs);
    return result;
}

double ps_math_dist_i64(PsSeq *p, PsSeq *q) {
    int64_t n = ps_seq_len(p);
    if (n != ps_seq_len(q)) {
        ps_raise_cstr(PS_VALUE, "both points must have the same number of dimensions");
    }
    if (n == 0) {
        return 0.0;
    }
    double *diffs = (double *)malloc((size_t)n * sizeof(double));
    if (diffs == NULL) {
        abort();
    }
    double max = 0.0;
    int found_nan = 0;
    for (int64_t i = 0; i < n; i++) {
        int64_t px;
        int64_t qx;
        memcpy(&px, (char *)p->data + (size_t)i * (size_t)p->elem, sizeof px);
        memcpy(&qx, (char *)q->data + (size_t)i * (size_t)q->elem, sizeof qx);
        double x = fabs((double)px - (double)qx);
        diffs[i] = x;
        if (x > max) {
            max = x;
        }
    }
    double result = ps_vector_norm(n, diffs, max, found_nan);
    free(diffs);
    return result;
}

int64_t ps_math_sumprod_i64(PsSeq *p, PsSeq *q) {
    int64_t n = ps_seq_len(p);
    if (n != ps_seq_len(q)) {
        ps_raise_cstr(PS_VALUE, "Inputs are not the same length");
    }
    int64_t total = 0;
    for (int64_t i = 0; i < n; i++) {
        int64_t pi;
        int64_t qi;
        memcpy(&pi, (char *)p->data + (size_t)i * (size_t)p->elem, sizeof pi);
        memcpy(&qi, (char *)q->data + (size_t)i * (size_t)q->elem, sizeof qi);
        int64_t prod;
        int64_t step;
        if (__builtin_mul_overflow(pi, qi, &prod) || __builtin_add_overflow(total, prod, &step)) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
        total = step;
    }
    return total;
}

double ps_math_sumprod_f64(PsSeq *p, PsSeq *q) {
    int64_t n = ps_seq_len(p);
    if (n != ps_seq_len(q)) {
        ps_raise_cstr(PS_VALUE, "Inputs are not the same length");
    }
    PsTripleLength total = {0.0, 0.0, 0.0};
    for (int64_t i = 0; i < n; i++) {
        double pi;
        double qi;
        ps_seq_f64_at(p, i, &pi);
        ps_seq_f64_at(q, i, &qi);
        total = ps_tl_fma(pi, qi, total);
    }
    return ps_tl_to_d(total);
}

int ps_rc_threads_live = 0;

void ps_rc_note_thread(void) {
    __atomic_store_n(&ps_rc_threads_live, 1, __ATOMIC_RELEASE);
}

/* The emitted-program entry points of the counting pair (stage 2 of #2337):
   the inline pair in ps_rc.h serves the runtime translation units, while the
   compiled program needs extern symbols to call. The wrappers keep the
   emitted reference surface two symbols wide. */
void ps_rt_str_retain(char *data) {
    if (data != NULL) {
        uint64_t *word = (uint64_t *)(data - 8);
        uint64_t rc = *word;
        if (!ps_rc_is_immortal(rc)) {
            uint32_t layout = ps_rc_layout(rc);
            uint32_t count = ps_rc_count(rc);
            if ((layout != 1 && layout != 8) || count == 0 || count > 1000000) {
                (void)write(2, "retain of non-backing memory\n", 29);
                abort();
            }
        }
    }
    ps_str_retain(data);
}

void ps_rt_str_release(char *data) {
    if (data != NULL) {
        uint64_t *word = (uint64_t *)(data - 8);
        uint64_t rc = *word;
        if (!ps_rc_is_immortal(rc)) {
            uint32_t layout = ps_rc_layout(rc);
            uint32_t count = ps_rc_count(rc);
            /* Debug canary while the escape audit completes: a release of
               memory that was never backing-shaped reads garbage bits. */
            if ((layout != 1 && layout != 8) || count == 0 || count > 1000000) {
                (void)write(2, "release of non-backing memory\n", 29);
                abort();
            }
        }
    }
    ps_str_release(data);
}
