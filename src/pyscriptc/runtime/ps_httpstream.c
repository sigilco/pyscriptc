/* SPDX-License-Identifier: Apache-2.0 */
/* The streaming HTTP response transport: incremental reads of a response
   body, the way CPython's urllib response object is a lazy file-like.

   curl's easy perform is blocking whole-transfer, so the transfer runs
   on a worker thread and the write callback appends into the handle's
   mutex-protected buffer; the consumer pulls bytes off the buffer,
   blocking on the condition variable until enough land or the worker
   finishes. urlopen blocks in ps_httpstream_open until the response
   headers have arrived — the blank row terminating the header block is
   the end-of-headers event — then answers the handle with the status
   and header block committed, so the response object's flat fields read
   exactly like the one-shot client always answered them.

   The consumption spellings mirror the file object they replace:
   ps_httpstream_read_all drains everything remaining (read()), and
   ps_httpstream_read_line blocks for the next `\n`-terminated line with
   the newline kept, so a blank line answers "\n" and only EOF answers
   empty — exactly CPython's readline on a socket file. Both share the
   one cursor, so interleaved reads compose. ps_httpstream_close asks
   the transfer to abort (the write callback answers zero once the stop
   flag is set, which curl treats as a write error and unwinds), joins
   the worker and frees the record.

   The plaintext-fallback half (no libcurl) never constructs the worker
   shape: ps_httpstream_wrap buffers an already-complete body and the
   same consumers drain it — byte-identical semantics, just not
   incremental, which is the documented degradation of that path.

   Host-only like the rest of the transport: a WASI or Windows build
   raises the same unsupported-target error shape ps_http.c writes. */
#include "ps_rt.h"
#include "ps_rc.h"
#include <stddef.h>
#if !defined(__wasi__) && !defined(_WIN32)
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

void ps_httpstream_close(void *box);

typedef struct PsHttpStream {
    pthread_t worker;
    int started;
    pthread_mutex_t lock;
    pthread_cond_t cond;
    char *buf;
    size_t len;
    size_t cap;
    size_t off;
    int done;
    int stop;
    int headers_ready;
    int has_location;
    int64_t status;
    char *hblock;
    size_t hlen;
    size_t hcap;
    void *easy;
    char *urlz;
    char *bodycopy;
    void *slist;
    char *methodz;
} PsHttpStream;

/* The buffer append both the curl write callback and the buffered
   constructor share. Caller holds the lock. */
static int ps_hs_append(PsHttpStream *rec, const char *ptr, size_t n) {
    if (rec->len + n + 1 > rec->cap) {
        size_t cap = rec->cap == 0 ? 4096 : rec->cap;
        while (cap < rec->len + n + 1) {
            cap *= 2;
        }
        char *grown = realloc(rec->buf, cap);
        if (grown == NULL) {
            return 0;
        }
        rec->buf = grown;
        rec->cap = cap;
    }
    if (n > 0) {
        memcpy(rec->buf + rec->len, ptr, n);
        rec->len += n;
    }
    return 1;
}

/* Consume n bytes off the buffer into out. Caller holds the lock. */
static void ps_hs_take(PsHttpStream *rec, PsBuf *out, size_t n) {
    ps_buf_copy(out, rec->buf + rec->off, (int64_t)n);
    rec->off += n;
    if (rec->off == rec->len) {
        rec->off = 0;
        rec->len = 0;
    }
}

#ifdef PSC_HAVE_CURL

typedef void CURL;
typedef int CURLcode;
#define PS_CURL_OPT_URL 10002
#define PS_CURL_OPT_POST 47
#define PS_CURL_OPT_POSTFIELDS 10015
#define PS_CURL_OPT_POSTFIELDSIZE_LARGE 30120
#define PS_CURL_OPT_CUSTOMREQUEST 10036
#define PS_CURL_OPT_HTTPHEADER 10023
#define PS_CURL_OPT_WRITEFUNCTION 20011
#define PS_CURL_OPT_WRITEDATA 10001
#define PS_CURL_OPT_HEADERFUNCTION 20079
#define PS_CURL_OPT_HEADERDATA 10029
#define PS_CURL_OPT_FOLLOWLOCATION 52
#define PS_CURL_OPT_MAXREDIRS 68
#define PS_CURL_OPT_SSL_VERIFYPEER 64
#define PS_CURL_OPT_SSL_VERIFYHOST 81
#define PS_CURL_OPT_NOSIGNAL 99
#define PS_CURL_OPT_NOPROGRESS 43
#define PS_CURL_OPT_XFERINFOFUNCTION 20219
#define PS_CURL_OPT_ERRORBUFFER 10010
#define PS_CURL_INFO_RESPONSE_CODE 0x200002

extern CURL *curl_easy_init(void);
extern CURLcode curl_easy_perform(CURL *);
extern void curl_easy_cleanup(CURL *);
extern CURLcode curl_easy_getinfo(CURL *, int, ...);
extern CURLcode curl_easy_setopt(CURL *, int, ...);
extern const char *curl_easy_strerror(CURLcode);

struct curl_slist {
    char *data;
    struct curl_slist *next;
};
extern struct curl_slist *curl_slist_append(struct curl_slist *, const char *);
extern void curl_slist_free_all(struct curl_slist *);

/* The write callback, running on the worker: append the chunk and wake
   the consumer. A stop request answers zero, the write-error count curl
   aborts the transfer on. */
static size_t ps_hs_write(char *ptr, size_t size, size_t nmemb, void *userdata) {
    PsHttpStream *rec = userdata;
    size_t n = size * nmemb;
    pthread_mutex_lock(&rec->lock);
    if (rec->stop) {
        pthread_mutex_unlock(&rec->lock);
        return 0;
    }
    if (!ps_hs_append(rec, ptr, n)) {
        pthread_mutex_unlock(&rec->lock);
        return 0;
    }
    pthread_cond_signal(&rec->cond);
    pthread_mutex_unlock(&rec->lock);
    return n;
}

/* The header callback: accumulate the rows into the header block, and on
   the blank row terminating a block commit the status and the block and
   wake whoever waits in open. Redirect hops commit again, so the last
   block before the body starts is the one the consumer sees — the same
   end state the one-shot client's FOLLOWLOCATION answers. Rows are kept
   CRLF-free "Name: value\n" shaped, the block r.info() always returned. */
static size_t ps_hs_header(char *ptr, size_t size, size_t nmemb, void *userdata) {
    PsHttpStream *rec = userdata;
    size_t n = size * nmemb;
    size_t end = n;
    while (end > 0 && (ptr[end - 1] == '\n' || ptr[end - 1] == '\r')) {
        end--;
    }
    pthread_mutex_lock(&rec->lock);
    if (end == 0) {
        /* The blank row terminating one header block. With FOLLOWLOCATION
           on, a redirect status carrying a Location is an intermediate
           hop: curl follows it, so the block resets and the wait goes on
           — committing here would answer the redirect as if it were the
           final response. A redirect without a Location is the final
           response (curl does not follow those), as is every non-redirect
           status. When the redirect count exceeds the cap the transfer
           fails instead, and the open path raises the way the one-shot
           client raises. */
        long code = 0;
        curl_easy_getinfo((CURL *)rec->easy, PS_CURL_INFO_RESPONSE_CODE, &code);
        int redirect = code == 301 || code == 302 || code == 303 || code == 307 || code == 308;
        if (redirect && rec->has_location) {
            rec->hlen = 0;
            rec->has_location = 0;
            pthread_mutex_unlock(&rec->lock);
            return n;
        }
        rec->status = (int64_t)code;
        rec->headers_ready = 1;
        pthread_cond_broadcast(&rec->cond);
        pthread_mutex_unlock(&rec->lock);
        return n;
    }
    if (end >= 5 && memcmp(ptr, "HTTP/", 5) == 0) {
        pthread_mutex_unlock(&rec->lock);
        return n;
    }
    if ((end >= 9 && memcmp(ptr, "Location:", 9) == 0) || (end >= 9 && memcmp(ptr, "location:", 9) == 0)) {
        rec->has_location = 1;
    }
    if (rec->hlen + end + 2 > rec->hcap) {
        size_t cap = rec->hcap == 0 ? 1024 : rec->hcap;
        while (cap < rec->hlen + end + 2) {
            cap *= 2;
        }
        char *grown = realloc(rec->hblock, cap);
        if (grown == NULL) {
            pthread_mutex_unlock(&rec->lock);
            return n;
        }
        rec->hblock = grown;
        rec->hcap = cap;
    }
    memcpy(rec->hblock + rec->hlen, ptr, end);
    rec->hlen += end;
    rec->hblock[rec->hlen] = '\n';
    rec->hlen += 1;
    pthread_mutex_unlock(&rec->lock);
    return n;
}

/* The progress callback fires through curl's own wait loop, once a
   second or better even when the stream is idle: the close path's
   abort lands within a beat without a byte having to arrive. */
static int ps_hs_progress(void *userdata, long long dltotal, long long dlnow, long long ultotal, long long ulnow) {
    PsHttpStream *rec = userdata;
    (void)dltotal;
    (void)dlnow;
    (void)ultotal;
    (void)ulnow;
    return rec->stop ? 1 : 0;
}

static void *ps_hs_worker(void *arg) {
    PsHttpStream *rec = arg;
    CURLcode rc = curl_easy_perform((CURL *)rec->easy);
    (void)rc;
    pthread_mutex_lock(&rec->lock);
    rec->done = 1;
    /* A transfer that fails before the headers (resolve, connect, TLS)
       leaves headers_ready clear; the open path reads done without
       headers as the wire failure and raises the connection error shape
       the one-shot client raises. */
    pthread_cond_broadcast(&rec->cond);
    pthread_mutex_unlock(&rec->lock);
    return NULL;
}

#endif /* PSC_HAVE_CURL */

/* The shared record constructor. */
static PsHttpStream *ps_hs_alloc(void) {
    PsHttpStream *rec = calloc(1, sizeof(PsHttpStream));
    if (rec == NULL) {
        abort();
    }
    pthread_mutex_init(&rec->lock, NULL);
    pthread_cond_init(&rec->cond, NULL);
    return rec;
}

/* ps_httpstream_curl: 1 when this build links the libcurl streaming
   transport, 0 when urlopen must use the plaintext fallback. */
int ps_httpstream_curl(void) {
#ifdef PSC_HAVE_CURL
    return 1;
#else
    return 0;
#endif
}

/* ps_httpstream_wrap(status, headers, body): the buffered shape — a
   complete response the plaintext fallback already holds, served
   through the same consumers. done is set, no worker ever runs. */
void *ps_httpstream_wrap(
    int64_t status,
    int64_t headers_len,
    const char *headers_ptr,
    int64_t body_len,
    const char *body_ptr
) {
    PsHttpStream *rec = ps_hs_alloc();
    rec->status = status;
    rec->done = 1;
    rec->headers_ready = 1;
    pthread_mutex_lock(&rec->lock);
    if (headers_len > 0) {
        rec->hblock = malloc((size_t)headers_len + 1);
        if (rec->hblock == NULL) {
            abort();
        }
        memcpy(rec->hblock, headers_ptr, (size_t)headers_len);
        rec->hlen = (size_t)headers_len;
        rec->hcap = (size_t)headers_len + 1;
    }
    ps_hs_append(rec, body_ptr, (size_t)body_len);
    pthread_mutex_unlock(&rec->lock);
    return rec;
}

#ifdef PSC_HAVE_CURL

/* ps_httpstream_open(url, method, headers, body) -> handle, blocking
   until the response headers arrive. The spellings are ps_http_request's:
   the method str, the rendered header block lines separated by \r\n, the
   body bytes (empty for a GET). A wire failure before the headers raises
   the OSError shape the one-shot client raises for it. */
void *ps_httpstream_open(int64_t ulen, const char *url, int64_t mlen, const char *method, int64_t hlen,
                         const char *headers, int64_t blen, const char *body, double timeout) {
    PsHttpStream *rec = ps_hs_alloc();
    rec->easy = curl_easy_init();
    if (rec->easy == NULL) {
        free(rec);
        ps_raise_cstr(PS_OSERROR, "HTTP request failed: curl_easy_init returned NULL");
    }
    rec->urlz = malloc((size_t)ulen + 1);
    if (rec->urlz == NULL) {
        abort();
    }
    memcpy(rec->urlz, url, (size_t)ulen);
    rec->urlz[ulen] = '\0';
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_URL, rec->urlz);
    int is_post = blen > 0;
    if (is_post) {
        rec->bodycopy = malloc((size_t)blen);
        memcpy(rec->bodycopy, body, (size_t)blen);
        curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_POST, 1L);
        curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_POSTFIELDS, rec->bodycopy);
        curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_POSTFIELDSIZE_LARGE, (long long)blen);
    }
    if (mlen > 0 && !(mlen == 3 && memcmp(method, "GET", 3) == 0) && !(is_post && mlen == 4 && memcmp(method, "POST", 4) == 0)) {
        rec->methodz = malloc((size_t)mlen + 1);
        if (rec->methodz == NULL) {
            abort();
        }
        memcpy(rec->methodz, method, (size_t)mlen);
        rec->methodz[mlen] = '\0';
        curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_CUSTOMREQUEST, rec->methodz);
    }
    struct curl_slist *request_headers = NULL;
    const char *cursor = headers;
    while (hlen > 0 && cursor < headers + hlen && *cursor != '\0') {
        const char *end = strstr(cursor, "\r\n");
        size_t len = end != NULL ? (size_t)(end - cursor) : strlen(cursor);
        char *row = malloc(len + 1);
        memcpy(row, cursor, len);
        row[len] = '\0';
        struct curl_slist *appended = curl_slist_append(request_headers, row);
        free(row);
        if (appended == NULL) {
            break;
        }
        request_headers = appended;
        if (end == NULL || end + 2 >= headers + hlen) {
            break;
        }
        cursor = end + 2;
    }
    rec->slist = request_headers;
    if (request_headers != NULL) {
        curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_HTTPHEADER, request_headers);
    }
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_FOLLOWLOCATION, 1L);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_MAXREDIRS, 10L);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_SSL_VERIFYPEER, 1L);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_SSL_VERIFYHOST, 2L);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_NOSIGNAL, 1L);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_WRITEFUNCTION, ps_hs_write);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_WRITEDATA, rec);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_HEADERFUNCTION, ps_hs_header);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_HEADERDATA, rec);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_NOPROGRESS, 0L);
    curl_easy_setopt((CURL *)rec->easy, PS_CURL_OPT_XFERINFOFUNCTION, ps_hs_progress);
    curl_easy_setopt((CURL *)rec->easy, 10057, rec); /* CURLOPT_XFERINFODATA */
    ps_rc_note_thread();
    if (pthread_create(&rec->worker, NULL, ps_hs_worker, rec) != 0) {
        curl_easy_cleanup((CURL *)rec->easy);
        curl_slist_free_all((struct curl_slist *)rec->slist);
        free(rec->urlz);
        free(rec->methodz);
        free(rec->bodycopy);
        free(rec);
        ps_raise_cstr(PS_OSERROR, "HTTP request failed: the transfer thread did not start");
    }
    rec->started = 1;
    /* Block for the headers. A worker that finishes without committing
       them never reached the server: raise the connection failure shape.
       The open wait is unbounded like the one-shot client's whole-request
       timeout default (0.0 spells no timeout); the per-call timeout the
       spelling carries still bounds the one-shot fallback, and the
       streaming reads are the incremental consumption the caller asked
       for — they block, by design, the way a socket read blocks. */
    pthread_mutex_lock(&rec->lock);
    if (timeout > 0.0) {
        /* A spelled timeout bounds the wait for the response head, the
           connect+headers half of the one-shot client's whole-request
           budget. The streaming reads after it block by design — they
           are the incremental consumption the caller asked for. */
        struct timespec at;
        clock_gettime(CLOCK_REALTIME, &at);
        at.tv_sec += (time_t)timeout;
        at.tv_nsec += (long)((timeout - (double)(time_t)timeout) * 1e9);
        if (at.tv_nsec >= 1000000000L) {
            at.tv_sec += 1;
            at.tv_nsec -= 1000000000L;
        }
        while (!rec->headers_ready && !rec->done) {
            if (pthread_cond_timedwait(&rec->cond, &rec->lock, &at) != 0) {
                pthread_mutex_unlock(&rec->lock);
                ps_httpstream_close(rec);
                ps_raise_cstr(PS_OSERROR, "timed out");
            }
        }
    } else {
        while (!rec->headers_ready && !rec->done) {
            pthread_cond_wait(&rec->cond, &rec->lock);
        }
    }
    int ready = rec->headers_ready;
    pthread_mutex_unlock(&rec->lock);
    if (!ready) {
        ps_httpstream_close(rec);
        ps_raise_cstr(PS_OSERROR, "HTTP request failed: connection failed");
    }
    return rec;
}

#else /* !PSC_HAVE_CURL */

void *ps_httpstream_open(int64_t ulen, const char *url, int64_t mlen, const char *method, int64_t hlen,
                         const char *headers, int64_t blen, const char *body, double timeout) {
    (void)ulen;
    (void)url;
    (void)mlen;
    (void)method;
    (void)hlen;
    (void)headers;
    (void)blen;
    (void)body;
    (void)timeout;
    ps_raise_cstr(PS_OSERROR, "HTTPS requests need libcurl, which this build did not link");
}

#endif /* PSC_HAVE_CURL */

/* The accessors urlopen's record construction reads once, after open
   commits them. */
int64_t ps_httpstream_status(void *box) {
    PsHttpStream *rec = box;
    int64_t status;
    pthread_mutex_lock(&rec->lock);
    status = rec->status;
    pthread_mutex_unlock(&rec->lock);
    return status;
}

void ps_httpstream_headers(void *box, PsBuf *out) {
    PsHttpStream *rec = box;
    pthread_mutex_lock(&rec->lock);
    ps_buf_copy(out, rec->hblock != NULL ? rec->hblock : "", (int64_t)rec->hlen);
    pthread_mutex_unlock(&rec->lock);
}

/* read_all: drain everything remaining into out — CPython's read() with
   no size. Blocks until the worker finishes whatever is in flight. */
void ps_httpstream_read_all(void *box, PsBuf *out) {
    PsHttpStream *rec = box;
    pthread_mutex_lock(&rec->lock);
    while (!rec->done && !rec->stop) {
        pthread_cond_wait(&rec->cond, &rec->lock);
    }
    ps_hs_take(rec, out, rec->len - rec->off);
    pthread_mutex_unlock(&rec->lock);
}

/* read_line: block for the next `\n`-terminated line and copy it into
   out with the newline kept — CPython's file readline spelling, so a
   blank keepalive answers "\n" and only EOF (the transfer done and the
   buffer drained) answers empty. */
void ps_httpstream_read_line(void *box, PsBuf *out) {
    PsHttpStream *rec = box;
    pthread_mutex_lock(&rec->lock);
    for (;;) {
        size_t i = rec->off;
        while (i < rec->len && rec->buf[i] != '\n') {
            i++;
        }
        if (i < rec->len) {
            ps_hs_take(rec, out, i + 1 - rec->off);
            pthread_mutex_unlock(&rec->lock);
            return;
        }
        if (rec->done) {
            /* The partial tail, when the stream ends without a newline. */
            ps_hs_take(rec, out, rec->len - rec->off);
            pthread_mutex_unlock(&rec->lock);
            return;
        }
        pthread_cond_wait(&rec->cond, &rec->lock);
    }
}

/* close: ask the transfer to abort, join the worker, free the record. */
void ps_httpstream_close(void *box) {
    PsHttpStream *rec = box;
    if (rec == NULL) {
        return;
    }
    pthread_mutex_lock(&rec->lock);
    rec->stop = 1;
    pthread_cond_broadcast(&rec->cond);
    pthread_mutex_unlock(&rec->lock);
    if (rec->started) {
        pthread_join(rec->worker, NULL);
    }
#ifdef PSC_HAVE_CURL
    if (rec->easy != NULL) {
        curl_easy_cleanup((CURL *)rec->easy);
        curl_slist_free_all((struct curl_slist *)rec->slist);
    }
#endif
    pthread_mutex_destroy(&rec->lock);
    pthread_cond_destroy(&rec->cond);
    free(rec->buf);
    free(rec->hblock);
    free(rec->urlz);
    free(rec->methodz);
    free(rec->bodycopy);
    free(rec);
}

#else /* __wasi__ || _WIN32 */

int ps_httpstream_curl(void) { return 0; }

void *ps_httpstream_wrap(int64_t status, int64_t headers_len, const char *headers_ptr, int64_t body_len,
                         const char *body_ptr) {
    (void)status;
    (void)headers_len;
    (void)headers_ptr;
    (void)body_len;
    (void)body_ptr;
    return NULL;
}
void *ps_httpstream_open(int64_t ulen, const char *url, int64_t mlen, const char *method, int64_t hlen,
                         const char *headers, int64_t blen, const char *body, double timeout) {
    (void)ulen;
    (void)url;
    (void)mlen;
    (void)method;
    (void)hlen;
    (void)headers;
    (void)blen;
    (void)body;
    (void)timeout;
    ps_raise_cstr(PS_OSERROR, "urlopen is not supported on this target");
}
int64_t ps_httpstream_status(void *box) {
    (void)box;
    return 0;
}
void ps_httpstream_headers(void *box, PsBuf *out) {
    (void)box;
    ps_buf_copy(out, "", 0);
}
void ps_httpstream_read_all(void *box, PsBuf *out) {
    (void)box;
    ps_buf_copy(out, "", 0);
}
void ps_httpstream_read_line(void *box, PsBuf *out) {
    (void)box;
    ps_buf_copy(out, "", 0);
}
void ps_httpstream_close(void *box) {
    (void)box;
}
#endif
