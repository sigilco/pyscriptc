/* SPDX-License-Identifier: Apache-2.0 */
/* The SSE client over the libcurl substrate (issue #1835): incremental
   reads of a streaming response.

   The shape follows the substrate rule the http.server half writes down:
   the runtime owns the bytes and the synchronization, the lowering owns
   the iteration spelling. curl's easy perform is blocking whole-transfer,
   so the transfer runs on a worker thread and the write callback appends
   into the handle's mutex-protected buffer; the consumer pulls one line
   at a time off the buffer, blocking on the condition variable until a
   newline lands or the worker finishes. SSE event reassembly (blank-line
   framing, the `data:` field join) is string work the lowering does in
   the language; the runtime answers lines.

   Lifecycle: ps_sse_open builds the curl handle on the calling thread
   (TLS setup, headers, method and body the same spellings ps_http_curl
   writes), spawns the worker, and answers the handle. ps_sse_read_line
   blocks for the next `\n`-terminated line, answers it without the
   newline, and answers empty at EOF once the worker is done and the
   buffer is drained. ps_sse_close asks the transfer to abort (the write
   callback answers zero once the stop flag is set, which curl treats as
   a write error and unwinds), joins the worker and frees the record.
   The status line is read off the handle once the response headers have
   arrived: the header callback records it on the first row.

   Host-only like the rest of the transport: a WASI or no-curl build
   raises the same runtime error shape the plaintext fallback uses. */
#include "ps_rt.h"
#include <stddef.h>
#if !defined(__wasi__) && !defined(_WIN32) && defined(PSC_HAVE_CURL)
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

typedef void CURL;
typedef int CURLcode;
#define PS_CURL_OK 0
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

typedef struct PsSseRec {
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
    int64_t status;
    CURL *easy;
    char *urlz;
    char *bodycopy;
    struct curl_slist *slist;
    char *methodz;
} PsSseRec;

/* The write callback, running on the worker: append the chunk and wake
   the consumer. A stop request answers zero, the write-error count curl
   aborts the transfer on. */
static size_t ps_sse_write(char *ptr, size_t size, size_t nmemb, void *userdata) {
    PsSseRec *rec = userdata;
    size_t n = size * nmemb;
    pthread_mutex_lock(&rec->lock);
    if (rec->stop) {
        pthread_mutex_unlock(&rec->lock);
        return 0;
    }
    if (rec->len + n + 1 > rec->cap) {
        size_t cap = rec->cap == 0 ? 4096 : rec->cap;
        while (cap < rec->len + n + 1) {
            cap *= 2;
        }
        char *grown = realloc(rec->buf, cap);
        if (grown == NULL) {
            pthread_mutex_unlock(&rec->lock);
            return 0;
        }
        rec->buf = grown;
        rec->cap = cap;
    }
    if (n > 0) {
        memcpy(rec->buf + rec->len, ptr, n);
        rec->len += n;
    }
    pthread_cond_signal(&rec->cond);
    pthread_mutex_unlock(&rec->lock);
    return n;
}

/* The header callback records the response status on its first row: the
   status is meaningful as soon as the status line has arrived, long
   before the transfer ends. */
static size_t ps_sse_header(char *ptr, size_t size, size_t nmemb, void *userdata) {
    PsSseRec *rec = userdata;
    size_t n = size * nmemb;
    if (rec->status == 0) {
        long code = 0;
        curl_easy_getinfo(rec->easy, PS_CURL_INFO_RESPONSE_CODE, &code);
        pthread_mutex_lock(&rec->lock);
        rec->status = (int64_t)code;
        pthread_mutex_unlock(&rec->lock);
    }
    (void)ptr;
    return n;
}

/* The progress callback fires through curl's own wait loop, once a
   second or better even when the stream is idle: the close path's
   abort lands within a beat without a byte having to arrive. */
static int ps_sse_progress(void *userdata, long long dltotal, long long dlnow, long long ultotal, long long ulnow) {
    PsSseRec *rec = userdata;
    (void)dltotal;
    (void)dlnow;
    (void)ultotal;
    (void)ulnow;
    return rec->stop ? 1 : 0;
}

static void *ps_sse_worker(void *arg) {
    PsSseRec *rec = arg;
    CURLcode rc = curl_easy_perform(rec->easy);
    (void)rc;
    pthread_mutex_lock(&rec->lock);
    rec->done = 1;
    pthread_cond_broadcast(&rec->cond);
    pthread_mutex_unlock(&rec->lock);
    return NULL;
}

/* ps_sse_open(url, method, headers, body) -> handle. The spellings are the
   ps_http_request one's: the method str, the rendered header block lines
   separated by \r\n, the body bytes (empty for a GET). */
void *ps_sse_open(int64_t ulen, const char *url, int64_t mlen, const char *method, int64_t hlen, const char *headers,
                  int64_t blen, const char *body) {
    PsSseRec *rec = calloc(1, sizeof(PsSseRec));
    if (rec == NULL) {
        abort();
    }
    pthread_mutex_init(&rec->lock, NULL);
    pthread_cond_init(&rec->cond, NULL);
    rec->easy = curl_easy_init();
    if (rec->easy == NULL) {
        free(rec);
        ps_raise_cstr(PS_RUNTIME, "sse: curl_easy_init failed");
    }
    rec->urlz = malloc((size_t)ulen + 1);
    memcpy(rec->urlz, url, (size_t)ulen);
    rec->urlz[ulen] = '\0';
    curl_easy_setopt(rec->easy, PS_CURL_OPT_URL, rec->urlz);
    int is_post = blen > 0;
    if (is_post) {
        rec->bodycopy = malloc((size_t)blen);
        memcpy(rec->bodycopy, body, (size_t)blen);
        curl_easy_setopt(rec->easy, PS_CURL_OPT_POST, 1L);
        curl_easy_setopt(rec->easy, PS_CURL_OPT_POSTFIELDS, rec->bodycopy);
        curl_easy_setopt(rec->easy, PS_CURL_OPT_POSTFIELDSIZE_LARGE, (long long)blen);
    }
    if (mlen > 0 && !(mlen == 3 && memcmp(method, "GET", 3) == 0) && !(is_post && mlen == 4 && memcmp(method, "POST", 4) == 0)) {
        rec->methodz = malloc((size_t)mlen + 1);
        memcpy(rec->methodz, method, (size_t)mlen);
        rec->methodz[mlen] = '\0';
        curl_easy_setopt(rec->easy, PS_CURL_OPT_CUSTOMREQUEST, rec->methodz);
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
        curl_easy_setopt(rec->easy, PS_CURL_OPT_HTTPHEADER, request_headers);
    }
    curl_easy_setopt(rec->easy, PS_CURL_OPT_FOLLOWLOCATION, 1L);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_MAXREDIRS, 10L);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_SSL_VERIFYPEER, 1L);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_SSL_VERIFYHOST, 2L);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_NOSIGNAL, 1L);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_WRITEFUNCTION, ps_sse_write);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_WRITEDATA, rec);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_HEADERFUNCTION, ps_sse_header);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_HEADERDATA, rec);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_NOPROGRESS, 0L);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_XFERINFOFUNCTION, ps_sse_progress);
    curl_easy_setopt(rec->easy, PS_CURL_OPT_WRITEDATA, rec);
    curl_easy_setopt(rec->easy, 10057, rec); /* CURLOPT_XFERINFODATA, the PROGRESSDATA number */
    if (pthread_create(&rec->worker, NULL, ps_sse_worker, rec) != 0) {
        curl_easy_cleanup(rec->easy);
        curl_slist_free_all(rec->slist);
        free(rec->urlz);
    free(rec->methodz);
        free(rec->bodycopy);
        free(rec);
        ps_raise_cstr(PS_RUNTIME, "sse: the worker thread did not start");
    }
    rec->started = 1;
    return rec;
}

/* ps_sse_status(handle) -> the response status once the headers have
   landed (0 before), the way the urllib record answers it. */
int64_t ps_sse_status(void *box) {
    PsSseRec *rec = box;
    int64_t status;
    pthread_mutex_lock(&rec->lock);
    status = rec->status;
    pthread_mutex_unlock(&rec->lock);
    return status;
}

/* ps_sse_read_line(handle, out): block for the next `\n`-terminated line
   and copy it into out with the newline kept, the way CPython's file
   readline spells it — so a blank keepalive line answers "\n" and only
   EOF (the worker done and the buffer drained) answers empty. */
void ps_sse_read_line(void *box, PsBuf *out) {
    PsSseRec *rec = box;
    pthread_mutex_lock(&rec->lock);
    for (;;) {
        size_t i = rec->off;
        while (i < rec->len && rec->buf[i] != '\n') {
            i++;
        }
        if (i < rec->len) {
            size_t n = i + 1 - rec->off;
            ps_buf_copy(out, rec->buf + rec->off, (int64_t)n);
            rec->off = i + 1;
            if (rec->off == rec->len) {
                rec->off = 0;
                rec->len = 0;
            }
            pthread_mutex_unlock(&rec->lock);
            return;
        }
        if (rec->done) {
            /* The partial tail, when the stream ends without a newline. */
            if (rec->len > rec->off) {
                ps_buf_copy(out, rec->buf + rec->off, (int64_t)(rec->len - rec->off));
                rec->off = rec->len;
            } else {
                ps_buf_copy(out, "", 0);
            }
            pthread_mutex_unlock(&rec->lock);
            return;
        }
        pthread_cond_wait(&rec->cond, &rec->lock);
    }
}

/* ps_sse_close(handle): ask the transfer to abort, join the worker, free
   the record. */
void ps_sse_close(void *box) {
    PsSseRec *rec = box;
    if (rec == NULL) {
        return;
    }
    pthread_mutex_lock(&rec->lock);
    rec->stop = 1;
    pthread_mutex_unlock(&rec->lock);
    if (rec->started) {
        pthread_join(rec->worker, NULL);
    }
    curl_easy_cleanup(rec->easy);
    curl_slist_free_all(rec->slist);
    pthread_mutex_destroy(&rec->lock);
    pthread_cond_destroy(&rec->cond);
    free(rec->buf);
    free(rec->urlz);
    free(rec->methodz);
    free(rec->bodycopy);
    free(rec);
}

#else
void *ps_sse_open(int64_t ulen, const char *url, int64_t mlen, const char *method, int64_t hlen, const char *headers,
                  int64_t blen, const char *body) {
    (void)ulen;
    (void)url;
    (void)mlen;
    (void)method;
    (void)hlen;
    (void)headers;
    (void)blen;
    (void)body;
    ps_raise_cstr(PS_RUNTIME, "sse needs the libcurl transport, which this target has no story for");
}
int64_t ps_sse_status(void *box) {
    (void)box;
    return 0;
}
void ps_sse_read_line(void *box, PsBuf *out) {
    (void)box;
    ps_buf_copy(out, "", 0);
}
void ps_sse_close(void *box) {
    (void)box;
}
#endif
