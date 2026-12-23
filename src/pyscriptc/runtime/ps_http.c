/* urllib.request native subset: urlopen over blocking BSD sockets.

The closed surface (issues #60, #225, #226): http:// GET, HEAD and the other
methods through `Request`, bytes bodies, request headers, chunked
transfer-encoding decoding, error statuses (4xx/5xx raise HTTPError with a
readable body), timeouts (TimeoutError), and redirects (301, 302, 303, 307,
308, bounded at 10 hops like CPython's HTTPRedirectHandler).

libcurl's easy API is the production HTTP client for http:// and https://
when the driver links it (ps_http_curl.c). It performs the whole request,
redirects included, and fills the response shapes below. The owned plaintext
transport remains only as the explicit degraded fallback of a no-curl build;
without libcurl linked, an https:// target raises URLError (OSError). The
response is the HttpResponse record: status, the
header block as one "Name: value\n" buffer, and the decoded body. Blocking
sockets only; `Connection: close` and read to EOF, except a chunked body
ends at the 0-chunk. No keep-alive, no proxies, no cookies.

The bytes travel on a transport: four calls (connect, read, write, close)
plus the verify-hostname flag, so the HTTP layer above never touches a
socket. The plaintext TCP backend is the backend for http://; the transport
interface stays for a later mbedTLS stream backend.

The redirect Location is resolved against the request URL with
urllib.parse.urljoin semantics (absolute, scheme-relative, absolute path,
and relative path with . and .. segments).
*/

#include "ps_rt.h"
#include "ps_rc.h"
#include "ps_tls.h"

#if !defined(__wasi__) && !defined(_WIN32)

#include <arpa/inet.h>
#include <errno.h>
#include <netdb.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

/* The HttpResponse record: the layout the HttpResponse class in
   stdmore.CLASS_FIELDS uses. Field order is status, headers, body; a PsBuf
   is two words, so this matches the emitted class layout. */
typedef struct {
    uint64_t rc;
    int64_t status;
    PsBuf headers;
    PsBuf body;
} PsHttpResp;

/* The HttpRequest record: the layout the HttpRequest class in
   stdmore.CLASS_FIELDS uses. Field order is url, method, body, timeout. */
typedef struct {
    uint64_t rc;
    PsBuf url;
    PsBuf method;
    PsBuf body;
    PsBuf headers;
    double timeout;
} PsHttpReq;

#define PS_HTTP_MAX_REDIRECTS 10

static void ps_http_fail(const char *what) { ps_raise_cstr(PS_OSERROR, what); }

static char *ps_http_dup(int64_t n, const char *s) {
    char *text;
    if (n < 0) {
        ps_raise_code(PS_VALUE);
    }
    text = malloc((size_t)(n) + 1);
    if (text == NULL) {
        abort();
    }
    if (n > 0) {
        memcpy(text, s, (size_t)n);
    }
    text[n] = '\0';
    return text;
}

/* The URL text is not modified: the redirect loop needs the whole URL to
   resolve a relative Location against it. The host and the path are copies.
   `out->tls` says whether the request goes to the TLS backend. */
typedef struct {
    const char *host;
    int port;
    const char *path;
    int tls;
} PsHttpUrl;

/* The libcurl HTTP client (ps_http_curl.c). A strong declaration:
   ps_http_curl.c always defines the symbol (a stub returning 0 when the
   driver skipped libcurl), so nothing rides on weak-symbol link behavior,
   which Mach-O does not give for undefined symbols. A build without libcurl
   gets the stub and the https:// request keeps raising the URLError below,
   the way it always has. */
int ps_http_curl_request(
    const char *url,
    const char *method,
    const char *extra_headers,
    const char *body,
    int64_t body_len,
    double timeout,
    int64_t *status,
    PsGrow *headers,
    PsGrow *out_body
);

/* The scheme each hop carries. An https hop goes to the TLS backend when
   one is linked, to libcurl when it is linked with the library, and is
   refused when neither is. */
static void ps_http_split(const char *url, PsHttpUrl *out) {
    size_t n = strlen(url);
    const char *cursor = url;
    out->port = 80;
    out->tls = 0;
    if (n >= 7 && strncmp(cursor, "http://", 7) == 0) {
        cursor += 7;
    } else if (n >= 8 && strncmp(cursor, "https://", 8) == 0) {
        out->tls = 1;
        out->port = 443;
        cursor += 8;
    } else {
        ps_http_fail("urlopen supports http:// URLs");
    }
    const char *host_end = cursor;
    while (*host_end != '\0' && *host_end != '/' && *host_end != ':' && *host_end != '?') {
        host_end++;
    }
    if (host_end == cursor) {
        ps_http_fail("URL has no host");
    }
    /* The host ends at the colon (the port follows) or at the path. */
    const char *path_start = host_end;
    if (*host_end == ':') {
        long port = 0;
        const char *digits = host_end + 1;
        if (*digits < '0' || *digits > '9') {
            ps_http_fail("URL port is not a number");
        }
        while (*digits >= '0' && *digits <= '9') {
            port = port * 10 + (*digits - '0');
            digits++;
        }
        if (port <= 0 || port > 65535) {
            ps_http_fail("URL port is out of range");
        }
        out->port = (int)port;
        path_start = digits;
    }
    out->host = ps_http_dup((int64_t)(host_end - cursor), cursor);
    if (*path_start != '\0') {
        out->path = ps_http_dup((int64_t)strlen(path_start), path_start);
    } else {
        out->path = ps_http_dup(1, "/");
    }
}

/* The deadline every read and write shares: one timeout for the whole
   request, not per syscall. */
typedef struct {
    struct timeval at;
    int on;
} PsHttpDeadline;

static void ps_http_deadline_start(PsHttpDeadline *dl, double timeout) {
    if (timeout > 0) {
        gettimeofday(&dl->at, NULL);
        dl->at.tv_sec += (time_t)timeout;
        double frac = timeout - (double)(time_t)timeout;
        dl->at.tv_usec += (suseconds_t)(frac * 1e6);
        if (dl->at.tv_usec >= 1000000) {
            dl->at.tv_sec += 1;
            dl->at.tv_usec -= 1000000;
        }
        dl->on = 1;
        return;
    }
    dl->on = 0;
}

/* The seconds left on the deadline, or the fallback when there is no
   deadline. An expired deadline raises, so a call never happens with no
   time left. */static double ps_http_left(const PsHttpDeadline *dl) {
    if (!dl->on) {
        return 60.0;
    }
    struct timeval now;
    gettimeofday(&now, NULL);
    double left = (double)(dl->at.tv_sec - now.tv_sec) + (double)(dl->at.tv_usec - now.tv_usec) / 1e6;
    if (left <= 0.0) {
        ps_http_fail("timed out");
    }
    return left;
}


/* Connect to host:port. The timeout applies to the connect through the
   socket's own send and receive timeouts. */
static int64_t ps_tcp_connect(const char *host, int port, double timeout) {
    ps_perm_check_net((int64_t)strlen(host), host, (int64_t)port);
    char port_text[8];
    struct addrinfo hints;
    struct addrinfo *res = NULL;
    snprintf(port_text, sizeof port_text, "%d", port);
    memset(&hints, 0, sizeof hints);
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    int gai = getaddrinfo(host, port_text, &hints, &res);
    if (gai != 0 || res == NULL) {
        ps_http_fail(gai == 0 ? "no address for host" : gai_strerror(gai));
    }
    int fd = -1;
    for (struct addrinfo *ai = res; ai != NULL; ai = ai->ai_next) {
        fd = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
        if (fd < 0) {
            continue;
        }
        if (connect(fd, ai->ai_addr, ai->ai_addrlen) == 0) {
            break;
        }
        close(fd);
        fd = -1;
    }
    freeaddrinfo(res);
    if (fd < 0) {
        ps_http_fail("connection refused");
    }
    if (timeout > 0) {
        struct timeval tv;
        tv.tv_sec = (time_t)timeout;
        tv.tv_usec = (suseconds_t)((timeout - (double)tv.tv_sec) * 1e6);
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
    }
    return (int64_t)fd;
}

/* Wait for the socket to be readable, then read once. */
static int64_t ps_tcp_read(int64_t handle, char *buf, int64_t len, double timeout) {
    int fd = (int)handle;
    for (;;) {
        fd_set rf;
        struct timeval left;
        left.tv_sec = (time_t)timeout;
        left.tv_usec = (suseconds_t)((timeout - (double)left.tv_sec) * 1e6);
        FD_ZERO(&rf);
        FD_SET(fd, &rf);
        int n = select(fd + 1, &rf, NULL, NULL, &left);
        if (n < 0 && errno == EINTR) {
            continue;
        }
        if (n <= 0) {
            return PS_HTTP_IO_TIMEOUT;
        }
        ssize_t got = read(fd, buf, (size_t)len);
        if (got == 0) {
            return 0;
        }
        if (got < 0) {
            if (errno == EINTR) {
                continue;
            }
            return PS_HTTP_IO_ERROR;
        }
        return (int64_t)got;
    }
}

/* Wait for the socket to be writable, then write once. */
static int64_t ps_tcp_write(int64_t handle, const char *buf, int64_t len, double timeout) {
    int fd = (int)handle;
    for (;;) {
        fd_set wf;
        struct timeval left;
        left.tv_sec = (time_t)timeout;
        left.tv_usec = (suseconds_t)((timeout - (double)left.tv_sec) * 1e6);
        FD_ZERO(&wf);
        FD_SET(fd, &wf);
        int n = select(fd + 1, NULL, &wf, NULL, &left);
        if (n < 0 && errno == EINTR) {
            continue;
        }
        if (n <= 0) {
            return PS_HTTP_IO_TIMEOUT;
        }
        ssize_t wrote = write(fd, buf, (size_t)len);
        if (wrote < 0 && errno == EINTR) {
            continue;
        }
        if (wrote <= 0) {
            return PS_HTTP_IO_ERROR;
        }
        return (int64_t)wrote;
    }
}

static void ps_tcp_close(int64_t handle) { close((int)handle); }

/* The default TLS backend: none. A TLS implementation (mbedTLS first,
   #235) defines a strong `ps_tls_backend` in its own file and returns its
   transport; the link picks it over this weak definition. With none
   linked, an https:// request raises URLError below, the way it always
   has. */
__attribute__((weak)) const PsHttpTransport *ps_tls_backend(void) { return NULL; }

/* The plaintext TCP backend: the reference implementation of the transport
   contract. A plaintext stream carries no certificate, so the verification
   flag has nothing to act on here and stays at its default. */
static const PsHttpTransport ps_tcp_transport = {
    ps_tcp_connect,
    ps_tcp_read,
    ps_tcp_write,
    ps_tcp_close,
    1,
};

/* The backend for the scheme of the current hop. An https hop goes to the
   TLS backend, which `ps_http_split` already proved is linked, and refuses
   it when the backend reports certificate hostname verification off: there
   is no silent insecure fallback (#235). */
static const PsHttpTransport *ps_http_transport_for(int tls) {
    if (!tls) {
        return &ps_tcp_transport;
    }
    const PsHttpTransport *backend = ps_tls_backend();
    if (backend == NULL) {
        ps_http_fail("https is not supported yet (TLS is planned, issue 235)");
    }
    if (backend->connect == NULL || backend->read == NULL || backend->write == NULL || backend->close == NULL) {
        ps_http_fail("the TLS backend is incomplete");
    }
    if (!backend->verify_hostname) {
        ps_http_fail("the TLS backend does not verify hostnames");
    }
    return backend;
}

/* Read up to `want` bytes into the grow buffer, at most `limit` in total.
   `limit` of -1 reads until EOF. Returns the bytes read. */
static int64_t ps_http_read_into(
    const PsHttpTransport *t,
    int64_t handle,
    PsGrow *g,
    int64_t limit,
    const PsHttpDeadline *dl
) {
    char chunk[8192];
    int64_t got = 0;
    for (;;) {
        if (limit >= 0 && got >= limit) {
            return got;
        }
        size_t want = sizeof chunk;
        if (limit >= 0 && limit - got < (int64_t)want) {
            want = (size_t)(limit - got);
        }
        int64_t n = t->read(handle, chunk, (int64_t)want, ps_http_left(dl));
        if (n == 0) {
            return got;
        }
        if (n < 0) {
            ps_http_fail(n == PS_HTTP_IO_TIMEOUT ? "timed out" : "socket read failed");
        }
        ps_grow_add(g, chunk, n);
        got += n;
    }
}

/* Read one CRLF-terminated line (without the CRLF). */
static void ps_http_read_line(const PsHttpTransport *t, int64_t handle, PsGrow *g, const PsHttpDeadline *dl) {
    char ch;
    for (;;) {
        int64_t n = t->read(handle, &ch, 1, ps_http_left(dl));
        if (n == 0) {
            ps_http_fail("connection closed mid-response");
        }
        if (n < 0) {
            ps_http_fail(n == PS_HTTP_IO_TIMEOUT ? "timed out" : "socket read failed");
        }
        if (ch == '\n') {
            return;
        }
        if (ch != '\r') {
            ps_grow_add(g, &ch, 1);
        }
    }
}

static int64_t ps_http_status_of(const char *line) {
    /* "HTTP/1.1 200 OK" */
    if (strncmp(line, "HTTP/", 5) != 0) {
        ps_http_fail("malformed status line");
    }
    const char *space = strchr(line, ' ');
    if (space == NULL) {
        ps_http_fail("malformed status line");
    }
    space++;
    if (space[0] < '0' || space[0] > '9' || space[1] < '0' || space[1] > '9' || space[2] < '0' || space[2] > '9') {
        ps_http_fail("malformed status line");
    }
    return (space[0] - '0') * 100 + (space[1] - '0') * 10 + (space[2] - '0');
}

static int ps_http_ci_eq(const char *a, const char *b) {
    while (*a != '\0' && *b != '\0') {
        char ca = *a >= 'A' && *a <= 'Z' ? (char)(*a + 32) : *a;
        char cb = *b >= 'A' && *b <= 'Z' ? (char)(*b + 32) : *b;
        if (ca != cb) {
            return 0;
        }
        a++;
        b++;
    }
    return *a == *b;
}

/* A header name (lowercased) compared case-insensitively against a literal. */
static int ps_http_is_header(const char *name, const char *want) { return ps_http_ci_eq(name, want); }

/* Write the whole request buffer. */
static void ps_http_write_all(
    const PsHttpTransport *t,
    int64_t handle,
    const char *data,
    int64_t len,
    const PsHttpDeadline *dl
) {
    int64_t done = 0;
    while (done < len) {
        int64_t wrote = t->write(handle, data + done, len - done, ps_http_left(dl));
        if (wrote < 0) {
            ps_http_fail(wrote == PS_HTTP_IO_TIMEOUT ? "timed out" : "socket write failed");
        }
        if (wrote == 0) {
            ps_http_fail("socket write failed");
        }
        done += wrote;
    }
}

/* One https:// round trip over libcurl. The response shapes are the ones
   the plaintext round trip fills; the header block keeps the "Name:
   value\n" rows the plaintext parser produces, so the Location scan and
   r.info() see the same shape on both schemes. */
static int ps_http_roundtrip_curl(
    const PsHttpUrl *url,
    const char *url_text,
    const char *method,
    const char *extra_headers,
    const char *body,
    int64_t body_len,
    const PsHttpDeadline *dl,
    PsHttpResp *out
) {
    (void)url;
    PsGrow headers;
    PsGrow bodyg;
    int64_t status = 0;
    if (ps_http_curl_request(
            url_text, method, extra_headers, body, body_len, ps_http_left(dl), &status, &headers, &bodyg
        )
        == 0) {
        return 0;
    }
    ps_grow_finish(&headers, &out->headers);
    ps_grow_finish(&bodyg, &out->body);
    out->status = status;
    return 1;
}

/* One request and response round trip. `headers` is the caller's extra
   header block (already CRLF-terminated lines). Fills the record and, when
   the status is a redirect, hands back the Location value (owned). */
static void ps_http_roundtrip(
    const PsHttpTransport *t,
    const PsHttpUrl *url,
    const char *method,
    const char *extra_headers,
    const char *body,
    int64_t body_len,
    const PsHttpDeadline *dl,
    PsHttpResp *out,
    char **location
) {
    int64_t handle = t->connect(url->host, url->port, dl->on ? (double)dl->at.tv_sec : 0.0);
    if (handle < 0) {
        ps_http_fail("connection refused");
    }
    PsGrow req;
    ps_grow_init(&req);
    char head[512];
    int n = snprintf(head, sizeof head, "%s %s HTTP/1.1\r\n", method, url->path);
    ps_grow_add(&req, head, (int64_t)n);
    n = snprintf(head, sizeof head, "Host: %s\r\n", url->host);
    ps_grow_add(&req, head, (int64_t)n);
    if (body_len > 0) {
        n = snprintf(head, sizeof head, "Content-Length: %lld\r\n", (long long)body_len);
        ps_grow_add(&req, head, (int64_t)n);
    }
    n = snprintf(head, sizeof head, "Connection: close\r\n");
    ps_grow_add(&req, head, (int64_t)n);
    if (extra_headers != NULL && extra_headers[0] != '\0') {
        ps_grow_add(&req, extra_headers, (int64_t)strlen(extra_headers));
    }
    ps_grow_add(&req, "\r\n", 2);
    if (body_len > 0) {
        ps_grow_add(&req, body, body_len);
    }
    PsBuf wire;
    ps_grow_finish(&req, &wire);
    ps_http_write_all(t, handle, wire.data, wire.len, dl);
    free(wire.data);

    /* Status line. */
    PsGrow line;
    ps_grow_init(&line);
    ps_http_read_line(t, handle, &line, dl);
    PsBuf status_line;
    ps_grow_finish(&line, &status_line);
    int64_t status = ps_http_status_of(status_line.data);
    free(status_line.data);

    /* Headers. */
    PsGrow block;
    ps_grow_init(&block);
    char *loc = NULL;
    int64_t clen = -1;
    int chunked = 0;
    for (;;) {
        PsGrow hl;
        ps_grow_init(&hl);
        ps_http_read_line(t, handle, &hl, dl);
        int64_t row_len = hl.len;
        PsBuf row_buf;
        ps_grow_finish(&hl, &row_buf);
        if (row_len == 0) {
            free(row_buf.data);
            break;
        }
        char *row = row_buf.data;
        char *colon = strchr(row, ':');
        if (colon != NULL) {
            /* The name ends at the colon: terminate it so the comparison
               sees the name alone. */
            *colon = '\0';
            char *name = row;
            char *value = colon + 1;
            while (*value == ' ' || *value == '\t') {
                value++;
            }
            if (ps_http_is_header(name, "location")) {
                free(loc);
                loc = ps_http_dup((int64_t)strlen(value), value);
            }
            if (ps_http_is_header(name, "content-length")) {
                clen = 0;
                const char *digits = value;
                while (*digits >= '0' && *digits <= '9') {
                    clen = clen * 10 + (*digits - '0');
                    digits++;
                }
            }
            if (ps_http_is_header(name, "transfer-encoding") && strstr(value, "chunked") != NULL) {
                chunked = 1;
            }
        }
        ps_grow_add(&block, row, row_len);
        ps_grow_add(&block, "\n", 1);
        free(row);
    }
    ps_grow_finish(&block, &out->headers);

    /* Body. */
    PsGrow bodyg;
    ps_grow_init(&bodyg);
    if (chunked) {
        for (;;) {
            PsGrow szl;
            ps_grow_init(&szl);
            ps_http_read_line(t, handle, &szl, dl);
            PsBuf size_buf;
            ps_grow_finish(&szl, &size_buf);
            int64_t size = strtoll(size_buf.data, NULL, 16);
            free(size_buf.data);
            if (size <= 0) {
                /* Trailers run to the blank line. */
                for (;;) {
                    PsGrow tl;
                    ps_grow_init(&tl);
                    ps_http_read_line(t, handle, &tl, dl);
                    int64_t tl_len = tl.len;
                    ps_grow_finish(&tl, &size_buf);
                    free(size_buf.data);
                    if (tl_len == 0) {
                        break;
                    }
                }
                break;
            }
            ps_http_read_into(t, handle, &bodyg, size, dl);
            /* The CRLF that ends the chunk. */
            PsGrow crlf;
            ps_grow_init(&crlf);
            ps_http_read_line(t, handle, &crlf, dl);
            ps_grow_finish(&crlf, &size_buf);
            free(size_buf.data);
        }
    } else if (clen >= 0) {
        ps_http_read_into(t, handle, &bodyg, clen, dl);
    } else {
        ps_http_read_into(t, handle, &bodyg, -1, dl);
    }
    ps_grow_finish(&bodyg, &out->body);
    t->close(handle);
    *location = loc;
    out->status = status;
}

/* Resolve a Location against the request URL with urllib.parse.urljoin
   semantics: an absolute URL replaces the request, a scheme-relative URL
   keeps the scheme, an absolute path keeps the origin, and a relative path
   merges with the base path's directory with . and .. resolved. The result
   is owned. */
static char *ps_http_resolve(const char *base, const char *loc) {
    if (strstr(loc, "://") != NULL) {
        return ps_http_dup((int64_t)strlen(loc), loc);
    }
    const char *scheme_end = strstr(base, "://");
    if (scheme_end == NULL) {
        return ps_http_dup((int64_t)strlen(loc), loc);
    }
    if (strncmp(loc, "//", 2) == 0) {
        size_t scheme_len = (size_t)(scheme_end - base) + 1;
        size_t loc_len = strlen(loc);
        char *out = malloc(scheme_len + loc_len + 1);
        if (out == NULL) {
            abort();
        }
        memcpy(out, base, scheme_len);
        memcpy(out + scheme_len, loc, loc_len + 1);
        return out;
    }
    const char *slash = strchr(scheme_end + 3, '/');
    if (loc[0] == '/') {
        size_t keep = (size_t)(slash - base);
        size_t loc_len = strlen(loc);
        char *out = malloc(keep + loc_len + 1);
        if (out == NULL) {
            abort();
        }
        memcpy(out, base, keep);
        memcpy(out + keep, loc, loc_len + 1);
        return out;
    }
    /* Relative path: the base directory plus the location, with . and ..
       resolved over the path part. */
    size_t origin_len = (size_t)(slash - base);
    size_t dir_len = (size_t)(slash - base);
    const char *query = strchr(slash, '?');
    if (query != NULL) {
        dir_len = (size_t)(query - base);
    }
    const char *last_slash = NULL;
    for (const char *p = slash; p < base + dir_len; p++) {
        if (*p == '/') {
            last_slash = p;
        }
    }
    size_t keep_len = last_slash != NULL ? (size_t)(last_slash - base) + 1 : origin_len;
    size_t loc_len = strlen(loc);
    char *merged = malloc(keep_len + loc_len + 1);
    if (merged == NULL) {
        abort();
    }
    memcpy(merged, base, keep_len);
    memcpy(merged + keep_len, loc, loc_len + 1);

    /* Resolve . and .. over the path part of the merged URL. */
    char *path = merged + origin_len;
    char *segments[256];
    int nseg = 0;
    char *save = NULL;
    char *token = strtok_r(path, "/", &save);
    while (token != NULL) {
        if (strcmp(token, ".") == 0) {
            /* skip */
        } else if (strcmp(token, "..") == 0) {
            if (nseg > 0) {
                nseg--;
            }
        } else if (nseg < 256) {
            segments[nseg++] = token;
        }
        token = strtok_r(NULL, "/", &save);
    }
    char *out = malloc(origin_len + strlen(path) + 2);
    if (out == NULL) {
        abort();
    }
    memcpy(out, merged, origin_len);
    char *w = out + origin_len;
    for (int i = 0; i < nseg; i++) {
        *w++ = '/';
        size_t len = strlen(segments[i]);
        memcpy(w, segments[i], len);
        w += len;
    }
    *w = '\0';
    free(merged);
    return out;
}

/* Method and body rules for redirects, matching urllib.request: 303 always
   switches to GET without a body, 301 and 302 rewrite a POST to a GET, and
   307 and 308 keep the method and the body. */
static void ps_http_redirect_method(int status, const char *method, const char **out_method, int *keep_body) {
    if (status == 303 || ((status == 301 || status == 302) && strcmp(method, "POST") == 0)) {
        *out_method = "GET";
        *keep_body = 0;
        return;
    }
    *out_method = method;
    *keep_body = 1;
}

/* The streaming transport (ps_httpstream.c): the libcurl-backed half of
   urlopen. The response record keeps the flat status/headers slots — they
   are committed when the response head arrives, before urlopen returns —
   and the body slot carries the stream handle: len -1 marks the streaming
   shape, data the opaque pointer. Reads consume through the handle. */
extern int ps_httpstream_curl(void);
extern void *ps_httpstream_open(int64_t, const char *, int64_t, const char *, int64_t, const char *, int64_t, const char *, double);
extern void *ps_httpstream_wrap(int64_t, int64_t, const char *, int64_t, const char *);
extern int64_t ps_httpstream_status(void *);
extern void ps_httpstream_headers(void *, PsBuf *);
extern void ps_httpstream_read_all(void *, PsBuf *);
extern void ps_httpstream_read_line(void *, PsBuf *);
extern void ps_httpstream_close(void *);

PsHttpResp *ps_http_request(
    int64_t url_len,
    const char *url_ptr,
    int64_t method_len,
    const char *method_ptr,
    int64_t body_len,
    const char *body_ptr,
    int64_t headers_len,
    const char *headers_ptr,
    double timeout
) {
    PsHttpResp *out = ps_alloc((int64_t)sizeof(PsHttpResp));
    char *url = ps_http_dup(url_len, url_ptr);
    char *method = ps_http_dup(method_len, method_ptr);
    char *headers = headers_len > 0 ? ps_http_dup(headers_len, headers_ptr) : NULL;
    char *body = body_len > 0 ? ps_http_dup(body_len, body_ptr) : NULL;
    if (ps_httpstream_curl()) {
        /* libcurl is the production semantic authority for both schemes,
           and the response is the streaming shape: the transfer runs on
           the worker, open blocks for the response head, and the body
           arrives incrementally the way CPython's file-like answer
           behaves. Redirects are curl's own (FOLLOWLOCATION), so the
           plaintext hop loop below never enters. */
        void *stream = ps_httpstream_open(url_len, url_ptr, method_len, method_ptr, headers_len, headers_ptr, body_len, body_ptr, timeout);
        free(url);
        free(method);
        free(headers);
        free(body);
        out->status = ps_httpstream_status(stream);
        ps_httpstream_headers(stream, &out->headers);
        out->body.data = (char *)stream;
        out->body.len = -1;
        if (out->status >= 400) {
            int32_t code = ps_exc_code_by_name("HTTPError");
            if (code == 0) {
                code = PS_OSERROR;
            }
            int status_copy = (int)out->status;
            ps_httpstream_close(stream);
            char msg[128];
            snprintf(msg, sizeof msg, "HTTP Error %d", status_copy);
            /* The payload record the field reads dereference (#1896): status
               is the first i64 field of the synthetic layout. */
            PsExc *exc = ps_exc_make_cstr(code, msg);
            if (exc->payload != NULL) {
                *(int64_t *)((char *)exc->payload + sizeof(uint64_t)) = (int64_t)status_copy;
            }
            ps_raise_exc(exc);
        }
        return out;
    }

    PsHttpDeadline dl;
    ps_http_deadline_start(&dl, timeout);

    int status = 0;
    char *loc = NULL;
    for (int hop = 0; hop <= PS_HTTP_MAX_REDIRECTS; hop++) {
        PsHttpUrl parsed;
        ps_http_split(url, &parsed);
        free(loc);
        loc = NULL;
        if (ps_http_roundtrip_curl(&parsed, url, method, headers, body, body_len, &dl, out)) {
            /* libcurl is the production semantic authority for both schemes:
               the whole request is one call, redirects included, so the loop
               above only re-checks the final status. */
            status = (int)out->status;
            break;
        }
        /* Without libcurl the owned transport is the explicit degraded
           plaintext fallback; an https hop still needs a registered TLS
           backend, which transport_for proves. */
        ps_http_roundtrip(ps_http_transport_for(parsed.tls), &parsed, method, headers, body, body_len, &dl, out, &loc);
        status = (int)out->status;
        if (status != 301 && status != 302 && status != 303 && status != 307 && status != 308) {
            break;
        }
        if (loc == NULL) {
            /* A redirect status without a Location is an error response. */
            break;
        }
        if (hop == PS_HTTP_MAX_REDIRECTS) {
            ps_http_fail("HTTP Error 310: Exceeded redirect limit");
        }
        char *next = ps_http_resolve(url, loc);
        free(url);
        url = next;
        const char *next_method;
        int keep_body;
        ps_http_redirect_method(status, method, &next_method, &keep_body);
        if (strcmp(method, next_method) != 0) {
            free(method);
            method = ps_http_dup((int64_t)strlen(next_method), next_method);
        }
        if (!keep_body) {
            free(body);
            body = NULL;
            body_len = 0;
        }
    }
    free(loc);
    free(url);
    free(method);
    free(headers);
    free(body);

    /* The plaintext fallback's round trips are one-shot — the degraded
       transport never streams — but the record takes the same streaming
       shape so reads consume uniformly: the complete body is buffered
       into a finished stream. */
    {
        void *memstream = ps_httpstream_wrap(out->status, out->headers.len, out->headers.data, out->body.len, out->body.data);
        free(out->body.data);
        out->body.data = (char *)memstream;
        out->body.len = -1;
    }

    if (status >= 400) {
        /* HTTPError semantics: the class the module registered (when the
           script imported urllib.error) matches `except HTTPError` through
           the OSError chain; a script without the import still catches the
           same raise as OSError. */
        int32_t code = ps_exc_code_by_name("HTTPError");
        if (code == 0) {
            code = PS_OSERROR;
        }
        char msg[128];
        snprintf(msg, sizeof msg, "HTTP Error %d", status);
        /* The payload record the field reads dereference (#1896): status
           is the first field of the synthetic layout, one word behind the
           rc word every class record now heads with. */
        PsExc *exc = ps_exc_make_cstr(code, msg);
        if (exc->payload != NULL) {
            *(int64_t *)((char *)exc->payload + sizeof(uint64_t)) = (int64_t)status;
        }
        ps_raise_exc(exc);
    }
    return out;
}

/* urlopen(url): GET. */
PsHttpResp *ps_http_open(int64_t url_len, const char *url_ptr) {
    return ps_http_request(url_len, url_ptr, 3, "GET", 0, NULL, 0, NULL, 0.0);
}

/* Request(url, method=..., data=..., timeout=...): the HttpRequest record.
   The headers stay on the compiler side (a dict display rendered at the
   call); the record carries what the wire needs. */
PsHttpReq *ps_http_request_new(
    int64_t url_len,
    const char *url_ptr,
    int64_t method_len,
    const char *method_ptr,
    int64_t body_len,
    const char *body_ptr,
    int64_t headers_len,
    const char *headers_ptr,
    double timeout
) {
    PsHttpReq *out = ps_alloc((int64_t)sizeof(PsHttpReq));
    /* The record fields escape as program values when the response surface
       reads them back, so the copies are backing-shaped from birth. */
    ps_buf_copy(&out->url, url_ptr, url_len);
    ps_buf_copy(&out->method, method_ptr, method_len);
    out->body.len = body_len;
    if (body_len > 0) {
        ps_buf_copy(&out->body, body_ptr, body_len);
    } else {
        out->body.data = (char *)&ps_empty_byte;
    }
    out->headers.len = headers_len;
    if (headers_len > 0) {
        ps_buf_copy(&out->headers, headers_ptr, headers_len);
    } else {
        out->headers.data = (char *)&ps_empty_byte;
    }
    out->timeout = timeout;
    return out;
}

/* The response shims: getcode() reads the status, info() reads the header
   block, read() reads the body. They take the record pointer. */
int64_t ps_http_getcode(PsHttpResp *resp) { return resp->status; }

void ps_http_info(PsHttpResp *resp, PsBuf *out) { ps_buf_copy(out, resp->headers.data, resp->headers.len); }

/* read() drains everything remaining — consuming, the way CPython's
   file-like response reads. The buffered fallback shape drains its
   finished stream the same way, so both transports share semantics. */
void ps_http_read(PsHttpResp *resp, PsBuf *out) {
    ps_httpstream_read_all((void *)resp->body.data, out);
}

/* readline(): the next `\n`-terminated line with the newline kept —
   empty only at EOF, exactly the file spelling. Incremental on the
   streaming transport: the caller sees lines as they arrive off the
   wire, which is what makes server-sent events a userland parse. */
void ps_http_readline(PsHttpResp *resp, PsBuf *out) {
    ps_httpstream_read_line((void *)resp->body.data, out);
}

/* close() aborts the transfer when one is still in flight and frees the
   stream state. */
void ps_http_close(PsHttpResp *resp) {
    if (resp->body.len == -1 && resp->body.data != NULL) {
        ps_httpstream_close((void *)resp->body.data);
        resp->body.data = NULL;
    }
}

#else /* __wasi__ || _WIN32 */

/* Unsupported-target stubs. urlopen needs BSD sockets, and two target
   families do not have them: WASI (wasi-libc ships no socket/connect and no
   SO_RCVTIMEO/SO_SNDTIMEO) and Windows (winsock needs a different header
   and call surface). The stubs keep unrelated programs building: the
   runtime links every runtime C file, so without them a hello world failed
   to link for these targets (issue #313). A program that actually calls
   urlopen raises URLError (OSError) at run time with a message that names
   the target family. Winsock and WASI sockets are not implemented yet. */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define PS_HTTP_PLATFORM "windows"
#else
#define PS_HTTP_PLATFORM "wasi"
#endif

static void ps_http_unsupported(void) __attribute__((noreturn));

static void ps_http_unsupported(void) {
    ps_raise_cstr(PS_OSERROR, "urlopen is not supported on the " PS_HTTP_PLATFORM
                              " target yet (no sockets there; https is also "
                              "pending, issue 235)");
}

typedef struct {
    uint64_t rc;
    int64_t status;
    PsBuf headers;
    PsBuf body;
} PsHttpResp;

typedef struct {
    uint64_t rc;
    PsBuf url;
    PsBuf method;
    PsBuf body;
    PsBuf headers;
    double timeout;
} PsHttpReq;

static char *ps_http_dup(int64_t n, const char *s) {
    char *text;
    if (n < 0) {
        ps_raise_code(PS_VALUE);
    }
    /* The transport copies are internal cstrings: request records copy
       separately at their program boundary, so this plain memory pairs
       with the transport's plain free. */
    text = malloc((size_t)n + 1);
    if (text == NULL) {
        abort();
    }
    if (n > 0) {
        memcpy(text, s, (size_t)n);
    }
    text[n] = '\0';
    return text;
}

PsHttpResp *ps_http_request(
    int64_t url_len,
    const char *url_ptr,
    int64_t method_len,
    const char *method_ptr,
    int64_t body_len,
    const char *body_ptr,
    int64_t headers_len,
    const char *headers_ptr,
    double timeout
) {
    (void)url_len;
    (void)url_ptr;
    (void)method_len;
    (void)method_ptr;
    (void)body_len;
    (void)body_ptr;
    (void)headers_len;
    (void)headers_ptr;
    (void)timeout;
    ps_http_unsupported();
}

PsHttpResp *ps_http_open(int64_t url_len, const char *url_ptr) {
    return ps_http_request(url_len, url_ptr, 3, "GET", 0, NULL, 0, NULL, 0.0);
}

PsHttpReq *ps_http_request_new(
    int64_t url_len,
    const char *url_ptr,
    int64_t method_len,
    const char *method_ptr,
    int64_t body_len,
    const char *body_ptr,
    int64_t headers_len,
    const char *headers_ptr,
    double timeout
) {
    PsHttpReq *out = ps_alloc((int64_t)sizeof(PsHttpReq));
    /* The record fields escape as program values when the response surface
       reads them back, so the copies are backing-shaped from birth. */
    ps_buf_copy(&out->url, url_ptr, url_len);
    ps_buf_copy(&out->method, method_ptr, method_len);
    out->body.len = body_len;
    if (body_len > 0) {
        ps_buf_copy(&out->body, body_ptr, body_len);
    } else {
        out->body.data = (char *)&ps_empty_byte;
    }
    out->headers.len = headers_len;
    if (headers_len > 0) {
        ps_buf_copy(&out->headers, headers_ptr, headers_len);
    } else {
        out->headers.data = (char *)&ps_empty_byte;
    }
    out->timeout = timeout;
    return out;
}

int64_t ps_http_getcode(PsHttpResp *resp) { return resp->status; }

void ps_http_info(PsHttpResp *resp, PsBuf *out) { ps_buf_copy(out, resp->headers.data, resp->headers.len); }

void ps_http_read(PsHttpResp *resp, PsBuf *out) { ps_buf_copy(out, resp->body.data, resp->body.len); }

#endif /* __wasi__ || _WIN32 */
