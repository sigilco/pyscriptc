/* Compile-time permission policy, runtime-enforced (issue #1686 layer 1).

A `pyscriptc build --allow-read=... --allow-write=... --allow-net=...` compile
bakes a policy manifest into the artifact; the runtime checks it at the IO
intrinsics and raises PermissionError outside policy. The enforcement is a
genuine chokepoint for everything the compiled program itself does because
the lowered subset is closed: there is no ctypes, no eval, no dlopen and no
way to express a raw syscall the compiler did not generate, so the only IO
the process can perform flows through these intrinsics. The residual bypass
is subprocess spawning, which `--deny-exec` gates the same way.

What this is not: a hostile-code boundary. The policy is embedded by the
author, so it is self-attested - it protects the invoker against accidents
and overreach in compiled-in dependencies, and it makes the artifact's
intended capability surface inspectable, but an author who means harm simply
compiles without the flags. Isolating an artifact you do not trust is the
kernel sandbox's job (landlock/seatbelt or the WASI capability model, where
these same flags map onto the runtime's own deny-by-default enforcement).
The docs say this plainly; nothing here may blur it.

The manifest reaches the runtime through the link, not the IR: when the
policy is non-empty the driver compiles a generated unit defining a strong
`ps_perm_manifest_blob`, which the link picks over the weak default below -
the same shape as the TLS backend override in ps_http.c, so nothing rides on
behavior this tree does not already depend on. With no flags the generated
unit is absent, the weak default answers NULL, and the artifact is
byte-identical to a compile without the feature.

Manifest spelling, one rule per line:
    read=<path>        allow open-for-read under this root
    write=<path>       allow open-for-write under this root
    net=<host>         allow connects to host, any port
    net=<host>:<port>  allow connects to host:port only
    exec=deny          refuse every subprocess spawn
A dimension with no rule stays open: enforcement is per-dimension opt-in,
so a compile that only names --deny-exec constrains nothing else. */

#include "ps_rt.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>

#ifdef _WIN32
#define ps_strncasecmp(a, b, n) _strnicmp((a), (b), (n))
#else
#include <strings.h>
#include <unistd.h>
#define ps_strncasecmp(a, b, n) strncasecmp((a), (b), (n))
#endif

/* wasi-libc realpath resolves against the preopen table only and is not in
   every sysroot the wasm lanes compile against; the wasm artifact's policy
   check stays textual, which the preopen sandbox supersedes anyway. */
#ifdef __wasi__
#define ps_perm_realpath(path, resolved) (NULL)
#else
#define ps_perm_realpath(path, resolved) ps_realpath((path), (resolved))
#endif

#ifndef PATH_MAX
#define PATH_MAX 4096
#endif

/* The weak default: no policy. The driver's generated unit defines the
   strong spelling when the compile carries permission flags. */
__attribute__((weak)) const char *ps_perm_manifest_blob(int64_t *out_len) {
    (void)out_len;
    return NULL;
}

typedef struct {
    char **items;
    int count;
    int cap;
} PermList;

static PermList perm_read;
static PermList perm_write;
static PermList perm_net;
static int perm_exec_deny;
static int perm_parsed;

static void perm_list_add(PermList *list, const char *item, size_t n) {
    char *copy;
    if (list->count == list->cap) {
        int cap = list->cap == 0 ? 4 : list->cap * 2;
        char **items = realloc(list->items, sizeof(char *) * (size_t)cap);
        if (items == NULL) {
            abort();
        }
        list->items = items;
        list->cap = cap;
    }
    copy = malloc(n + 1);
    if (copy == NULL) {
        abort();
    }
    memcpy(copy, item, n);
    copy[n] = '\0';
    list->items[list->count++] = copy;
}

/* The candidate and the roots canonicalize the same way: ps_realpath when
   the path resolves (symlinks folded), else the textual spelling. The
   not-yet-created write target cannot resolve, so its check is textual -
   the symlink gap that remains is documented with the feature. */
static void perm_canon(const char *path, char *out, size_t out_size) {
    if (ps_perm_realpath(path, out) != NULL) {
        return;
    }
    if (path[0] == '/' || (isalpha((unsigned char)path[0]) && path[1] == ':')) {
        snprintf(out, out_size, "%s", path);
        return;
    }
    {
        char cwd[PATH_MAX];
        if (getcwd(cwd, sizeof cwd) == NULL) {
            snprintf(out, out_size, "%s", path);
            return;
        }
        snprintf(out, out_size, "%s/%s", cwd, path);
    }
}

static int perm_under(const char *root, const char *path) {
    size_t n = strlen(root);
    if (strcmp(root, "/") == 0) {
        return 1;
    }
    if (strncmp(root, path, n) != 0) {
        return 0;
    }
    return path[n] == '\0' || path[n] == '/';
}

static void perm_parse(void) {
    int64_t len = 0;
    const char *blob;
    int64_t at;
    if (perm_parsed) {
        return;
    }
    perm_parsed = 1;
    blob = ps_perm_manifest_blob(&len);
    if (blob == NULL) {
        return;
    }
    at = 0;
    while (at < len) {
        int64_t end = at;
        const char *line;
        size_t line_len;
        while (end < len && blob[end] != '\n') {
            end++;
        }
        line = blob + at;
        line_len = (size_t)(end - at);
        at = end + 1;
        if (line_len > 5 && memcmp(line, "read=", 5) == 0) {
            char raw[PATH_MAX];
            char canon[PATH_MAX];
            if (line_len - 5 < sizeof raw) {
                memcpy(raw, line + 5, line_len - 5);
                raw[line_len - 5] = '\0';
                perm_canon(raw, canon, sizeof canon);
                perm_list_add(&perm_read, canon, strlen(canon));
            }
        } else if (line_len > 6 && memcmp(line, "write=", 6) == 0) {
            char raw[PATH_MAX];
            char canon[PATH_MAX];
            if (line_len - 6 < sizeof raw) {
                memcpy(raw, line + 6, line_len - 6);
                raw[line_len - 6] = '\0';
                perm_canon(raw, canon, sizeof canon);
                perm_list_add(&perm_write, canon, strlen(canon));
            }
        } else if (line_len > 4 && memcmp(line, "net=", 4) == 0) {
            perm_list_add(&perm_net, line + 4, line_len - 4);
        } else if (line_len == 9 && memcmp(line, "exec=deny", 9) == 0) {
            perm_exec_deny = 1;
        }
    }
}

static void perm_deny_path(const char *what, const char *path) {
    char msg[PATH_MAX + 64];
    snprintf(msg, sizeof msg, "permission denied: %s outside the artifact's allow policy: %s", what, path);
    ps_raise_cstr(PS_PERMISSIONERROR, msg);
}

void ps_perm_check_read(int64_t n, const char *path) {
    char text[PATH_MAX];
    char canon[PATH_MAX];
    int i;
    perm_parse();
    if (perm_read.count == 0) {
        return;
    }
    if ((size_t)n >= sizeof text) {
        perm_deny_path("read", "<path too long>");
    }
    memcpy(text, path, (size_t)n);
    text[n] = '\0';
    perm_canon(text, canon, sizeof canon);
    for (i = 0; i < perm_read.count; i++) {
        if (perm_under(perm_read.items[i], canon)) {
            return;
        }
    }
    perm_deny_path("read", canon);
}

void ps_perm_check_write(int64_t n, const char *path) {
    char text[PATH_MAX];
    char canon[PATH_MAX];
    int i;
    perm_parse();
    if (perm_write.count == 0) {
        return;
    }
    if ((size_t)n >= sizeof text) {
        perm_deny_path("write", "<path too long>");
    }
    memcpy(text, path, (size_t)n);
    text[n] = '\0';
    perm_canon(text, canon, sizeof canon);
    for (i = 0; i < perm_write.count; i++) {
        if (perm_under(perm_write.items[i], canon)) {
            return;
        }
    }
    perm_deny_path("write", canon);
}

void ps_perm_check_net(int64_t n, const char *host, int64_t port) {
    char text[512];
    int i;
    perm_parse();
    if (perm_net.count == 0) {
        return;
    }
    if ((size_t)n >= sizeof text) {
        ps_raise_cstr(PS_PERMISSIONERROR, "permission denied: connect outside the artifact's allow policy");
    }
    memcpy(text, host, (size_t)n);
    text[n] = '\0';
    for (i = 0; i < (int)strlen(text); i++) {
        text[i] = (char)tolower((unsigned char)text[i]);
    }
    for (i = 0; i < perm_net.count; i++) {
        const char *rule = perm_net.items[i];
        const char *colon = strrchr(rule, ':');
        size_t host_len = colon != NULL ? (size_t)(colon - rule) : strlen(rule);
        if (strlen(text) == host_len && ps_strncasecmp(text, rule, host_len) == 0) {
            if (colon == NULL) {
                return;
            }
            if (atoi(colon + 1) == (int)port) {
                return;
            }
        }
    }
    ps_raise_cstr(PS_PERMISSIONERROR, "permission denied: connect outside the artifact's allow policy");
}

void ps_perm_check_exec(void) {
    perm_parse();
    if (perm_exec_deny) {
        ps_raise_cstr(PS_PERMISSIONERROR, "permission denied: subprocess spawn disabled by the artifact's policy");
    }
}

/* The manifest stays inspectable without running the binary's own code:
   the audit surface (and `strings`) finds the rules in the artifact. */
int64_t ps_perm_manifest_present(void) {
    perm_parse();
    return perm_read.count + perm_write.count + perm_net.count + perm_exec_deny > 0 ? 1 : 0;
}
