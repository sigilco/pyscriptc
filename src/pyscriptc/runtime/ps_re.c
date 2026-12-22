/* Backtracking subset of re. Patterns that can loop without consuming
(for example "()*") stop with RuntimeError once the fuel is spent.
ps_re_findall is the one-group form. Two to four groups go through
ps_re_findall_groups, which returns pointers to rows of PsBuf. A dynamic
pattern that actually has two or more groups still raises ValueError here.

Regex flavor: byte-oriented, no POSIX regcomp. Literal chars, '.',
classes with ranges and negation, alternation, groups (capturing and
'(?:)'), '*', '+', '?', '{m,n}' with a lazy suffix, anchors '^', '$',
'\b', '\B', absolute anchors '\A\Z\z', lookahead and fixed-width
lookbehind assertions, class escapes '\d\D\w\W\s\S',
'\n\t\r\b', hex escapes '\xNN', octal escapes, backreferences '\1'-'\9',
and escaped punctuation. CPython flag ints are honored the
way a byte engine can: I folds ASCII case, M lets '^'/'$' see line
bounds, S lets '.' match '\n', X strips whitespace and '#' comments
outside classes, and A/U are no-ops on the ASCII alphabet. L, T,
DEBUG, and unknown bits raise ValueError at the call. */

#include "ps_rt.h"
#include "ps_rc.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    OP_CHAR = 1,
    OP_ANY,
    OP_CLASS,
    OP_BOL,
    OP_EOL,
    OP_ABS_BOL,
    OP_ABS_EOL,
    OP_WB,
    OP_NWB,
    OP_BACK,
    OP_SPLIT,
    OP_JUMP,
    OP_SAVE,
    OP_LOOK,
    OP_LOOK_END,
    OP_MATCH
};

typedef struct Op {
    int op;
    int a;
    int b;
    int c;
} Op;

typedef struct Bits {
    unsigned char b[32];
    int negate;
} Bits;

enum {
    RE_T = 1,
    RE_I = 2,
    RE_L = 4,
    RE_M = 8,
    RE_S = 16,
    RE_U = 32,
    RE_X = 64,
    RE_DEBUG = 128,
    RE_A = 256,
    RE_KNOWN = RE_T | RE_I | RE_L | RE_M | RE_S | RE_U | RE_X | RE_DEBUG | RE_A
};

typedef struct Comp {
    const char *p;
    int64_t n;
    int64_t i;
    int64_t flags;
    char *owned;
    Op *ops;
    int64_t len;
    int64_t cap;
    Bits *bits;
    int nbits;
    int groups;
    const char *err;
    int shared;
    const char *keypat;
    int64_t keypn;
    int64_t keyflags;
} Comp;

/* The compiled-program cache (issue #1666, the pattern-constraint
   follow-up). Strings are immutable and the cache retains every pattern
   it keys, so a pattern pointer identifies one byte sequence for the life
   of the program and pointer equality is a sound key. A hit shares the ops and
   bit tables read-only across engines; a miss publishes the freshly
   compiled program and never frees it, matching the runtime's arena
   discipline. Thirty-two entries cover the constant patterns a program
   spells; past that the compile simply runs uncached. */
#define RE_CACHE_SIZE 32

typedef struct {
    const char *pat;
    int64_t pn;
    int64_t flags;
    Comp comp;
} ReCacheEnt;

static ReCacheEnt re_cache[RE_CACHE_SIZE];
static int re_cache_n;
static pthread_mutex_t re_cache_mu = PTHREAD_MUTEX_INITIALIZER;

typedef struct Frame {
    int pc;
    int64_t sp;
    int64_t cs[32];
    int64_t ce[32];
} Frame;

typedef struct Eng {
    const char *text;
    int64_t tlen;
    Op *ops;
    Bits *bits;
    int64_t flags;
    int64_t fuel;
    int64_t cs[32];
    int64_t ce[32];
    int64_t end;
    Frame *stack;
    int64_t top;
    int64_t scap;
    Comp *pool;
} Eng;

static void re_err(Comp *c, const char *msg) {
    if (c->err == NULL) {
        c->err = msg;
    }
}

static int emit(Comp *c, Op op) {
    if (c->err) {
        return 0;
    }
    if (c->len == c->cap) {
        int64_t cap = c->cap == 0 ? 32 : c->cap * 2;
        Op *ops = realloc(c->ops, (size_t)cap * sizeof(Op));
        if (ops == NULL) {
            abort();
        }
        c->ops = ops;
        c->cap = cap;
    }
    c->ops[c->len] = op;
    return (int)c->len++;
}

static void bit_set(Bits *bits, int ch) { bits->b[ch >> 3] |= (unsigned char)(1u << (ch & 7)); }

static int bit_has(const Bits *bits, int ch) { return (bits->b[ch >> 3] >> (ch & 7)) & 1; }

static int is_word(int ch) {
    return (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || ch == '_';
}

static int fold(int ch) {
    if (ch >= 'A' && ch <= 'Z') {
        return ch + ('a' - 'A');
    }
    return ch;
}

static int starts_atom(Comp *c) {
    if (c->i >= c->n) {
        return 0;
    }
    char ch = c->p[c->i];
    if (ch == '|' || ch == ')') {
        return 0;
    }
    if (ch == '*' || ch == '+' || ch == '?') {
        re_err(c, "nothing to repeat");
        return 0;
    }
    return 1;
}

static void compile_alt(Comp *c);

static int skip_class(const char *p, int64_t n, int64_t i) {
    if (i < n && p[i] == '^') {
        i++;
    }
    if (i < n && p[i] == ']') {
        i++;
    }
    while (i < n && p[i] != ']') {
        if (p[i] == '\\' && i + 1 < n) {
            i += 2;
            continue;
        }
        i++;
    }
    if (i < n && p[i] == ']') {
        i++;
    }
    return (int)i;
}

static int has_top_alt(Comp *c) {
    int64_t i = c->i;
    int depth = 0;
    while (i < c->n) {
        char ch = c->p[i];
        if (ch == '\\') {
            i += 2;
            continue;
        }
        if (ch == '[') {
            i = skip_class(c->p, c->n, i + 1);
            continue;
        }
        if (ch == '(') {
            depth++;
        } else if (ch == ')') {
            if (depth == 0) {
                break;
            }
            depth--;
        } else if (ch == '|' && depth == 0) {
            return 1;
        }
        i++;
    }
    return 0;
}

static int is_oct_digit(char ch) { return ch >= '0' && ch <= '7'; }

static int hex_value(char ch) {
    if (ch >= '0' && ch <= '9') {
        return ch - '0';
    }
    if (ch >= 'a' && ch <= 'f') {
        return ch - 'a' + 10;
    }
    if (ch >= 'A' && ch <= 'F') {
        return ch - 'A' + 10;
    }
    return -1;
}

/* c->i is just after the escape letter. Return 1 for a decoded escape,
0 when the letter does not start this escape form, and -1 after an error. */
static int decode_hex_escape(Comp *c, char e, int *out) {
    if (e != 'x') {
        return 0;
    }
    if (c->i + 1 >= c->n) {
        re_err(c, "bad escape");
        return -1;
    }
    int hi = hex_value(c->p[c->i]);
    int lo = hex_value(c->p[c->i + 1]);
    if (hi < 0 || lo < 0) {
        re_err(c, "bad escape");
        return -1;
    }
    *out = hi * 16 + lo;
    c->i += 2;
    return 1;
}

static int decode_octal_escape(Comp *c, char e, int *out) {
    int value;
    if (e == '0') {
        value = 0;
    } else if (e >= '1' && e <= '7' && c->i + 1 < c->n && is_oct_digit(c->p[c->i]) &&
               is_oct_digit(c->p[c->i + 1])) {
        value = e - '0';
    } else {
        return 0;
    }
    int digits = 1;
    while (digits < 3 && c->i < c->n && is_oct_digit(c->p[c->i])) {
        value = value * 8 + (c->p[c->i] - '0');
        c->i++;
        digits++;
    }
    if (value > 255) {
        re_err(c, "bad escape");
        return -1;
    }
    *out = value;
    return 1;
}

static int decode_single_escape(Comp *c, char e, int *out) {
    int rc = decode_hex_escape(c, e, out);
    if (rc != 0) {
        return rc > 0;
    }
    rc = decode_octal_escape(c, e, out);
    if (rc != 0) {
        return rc > 0;
    }
    if (e == 'n') {
        *out = '\n';
        return 1;
    }
    if (e == 't') {
        *out = '\t';
        return 1;
    }
    if (e == 'r') {
        *out = '\r';
        return 1;
    }
    if (e == 'b') {
        *out = '\b';
        return 1;
    }
    if ((e >= 'A' && e <= 'Z') || (e >= 'a' && e <= 'z') || (e >= '0' && e <= '9')) {
        re_err(c, "bad escape");
        return 0;
    }
    *out = (unsigned char)e;
    return 1;
}

static int read_class_char(Comp *c, int *out) {
    if (c->i >= c->n) {
        re_err(c, "unterminated character set");
        return 0;
    }
    if (c->p[c->i] != '\\') {
        *out = (unsigned char)c->p[c->i++];
        return 1;
    }
    if (c->i + 1 >= c->n) {
        re_err(c, "bad escape");
        return 0;
    }
    char e = c->p[c->i + 1];
    c->i += 2;
    return decode_single_escape(c, e, out);
}

static void add_class_escape(Bits *bits, char e) {
    if (e == 'd') {
        for (int ch = '0'; ch <= '9'; ch++) {
            bit_set(bits, ch);
        }
        return;
    }
    if (e == 'D') {
        for (int ch = 0; ch < 256; ch++) {
            if (ch < '0' || ch > '9') {
                bit_set(bits, ch);
            }
        }
        return;
    }
    if (e == 'w') {
        for (int ch = 0; ch < 256; ch++) {
            if (is_word(ch)) {
                bit_set(bits, ch);
            }
        }
        return;
    }
    if (e == 'W') {
        for (int ch = 0; ch < 256; ch++) {
            if (!is_word(ch)) {
                bit_set(bits, ch);
            }
        }
        return;
    }
    if (e == 's') {
        bit_set(bits, ' ');
        bit_set(bits, '\t');
        bit_set(bits, '\n');
        bit_set(bits, '\r');
        bit_set(bits, '\f');
        bit_set(bits, '\v');
        return;
    }
    for (int ch = 0; ch < 256; ch++) {
        if (ch != ' ' && ch != '\t' && ch != '\n' && ch != '\r' && ch != '\f' && ch != '\v') {
            bit_set(bits, ch);
        }
    }
}

static void compile_class(Comp *c) {
    c->i++;
    Bits bits;
    memset(&bits, 0, sizeof bits);
    if (c->i < c->n && c->p[c->i] == '^') {
        bits.negate = 1;
        c->i++;
    }
    int first = 1;
    if (c->i >= c->n) {
        re_err(c, "unterminated character set");
        return;
    }
    while (c->i < c->n && !(c->p[c->i] == ']' && !first)) {
        first = 0;
        if (c->p[c->i] == '\\' && c->i + 1 < c->n) {
            char e = c->p[c->i + 1];
            if (e == 'd' || e == 'D' || e == 'w' || e == 'W' || e == 's' || e == 'S') {
                c->i += 2;
                add_class_escape(&bits, e);
                if (c->err) {
                    return;
                }
                continue;
            }
        }
        int ch;
        if (!read_class_char(c, &ch)) {
            return;
        }
        if (c->i + 1 < c->n && c->p[c->i] == '-' && c->p[c->i + 1] != ']') {
            c->i++;
            if (c->p[c->i] == '\\' && c->i + 1 < c->n) {
                char e = c->p[c->i + 1];
                if (e == 'd' || e == 'D' || e == 'w' || e == 'W' || e == 's' || e == 'S') {
                    re_err(c, "unsupported class range");
                    return;
                }
            }
            int end;
            if (!read_class_char(c, &end)) {
                return;
            }
            if (end < ch) {
                re_err(c, "bad character range");
                return;
            }
            for (int k = ch; k <= end; k++) {
                bit_set(&bits, k);
            }
        } else {
            bit_set(&bits, ch);
        }
    }
    if (c->i >= c->n || c->p[c->i] != ']') {
        re_err(c, "unterminated character set");
        return;
    }
    c->i++;
    if (c->flags & RE_I) {
        for (int ch = 'a'; ch <= 'z'; ch++) {
            int up = ch + 'A' - 'a';
            if (bit_has(&bits, ch) || bit_has(&bits, up)) {
                bit_set(&bits, ch);
                bit_set(&bits, up);
            }
        }
    }
    if (c->nbits == 0) {
        c->bits = NULL;
    }
    c->bits = realloc(c->bits, (size_t)(c->nbits + 1) * sizeof(Bits));
    if (c->bits == NULL) {
        abort();
    }
    c->bits[c->nbits] = bits;
    Op op = {OP_CLASS, c->nbits, 0, 0};
    c->nbits++;
    emit(c, op);
}

static void compile_escape(Comp *c) {
    if (c->i + 1 >= c->n) {
        re_err(c, "bad escape");
        return;
    }
    char e = c->p[++c->i];
    c->i++;
    if (e == 'A') {
        Op op = {OP_ABS_BOL, 0, 0, 0};
        emit(c, op);
        return;
    }
    if (e == 'Z' || e == 'z') {
        Op op = {OP_ABS_EOL, 0, 0, 0};
        emit(c, op);
        return;
    }
    if (e == '0' || (e >= '1' && e <= '9')) {
        int ch;
        int rc = decode_octal_escape(c, e, &ch);
        if (rc < 0) {
            return;
        }
        if (rc > 0) {
            Op op = {OP_CHAR, 0, 0, ch};
            emit(c, op);
            return;
        }
        if (e >= '1' && e <= '9') {
            int g = e - '0';
            Op op = {OP_BACK, g, 0, 0};
            emit(c, op);
            return;
        }
    }
    if (e == 'd' || e == 'D' || e == 'w' || e == 'W' || e == 's' || e == 'S') {
        Bits bits;
        memset(&bits, 0, sizeof bits);
        add_class_escape(&bits, e);
        c->bits = realloc(c->bits, (size_t)(c->nbits + 1) * sizeof(Bits));
        if (c->bits == NULL) {
            abort();
        }
        c->bits[c->nbits] = bits;
        Op op = {OP_CLASS, c->nbits, 0, 0};
        c->nbits++;
        emit(c, op);
        return;
    }
    if (e == 'b') {
        Op op = {OP_WB, 0, 0, 0};
        emit(c, op);
        return;
    }
    if (e == 'B') {
        Op op = {OP_NWB, 0, 0, 0};
        emit(c, op);
        return;
    }
    int ch;
    if (!decode_single_escape(c, e, &ch)) {
        return;
    }
    Op op = {OP_CHAR, 0, 0, ch};
    emit(c, op);
}

static int look_width_range(Op *ops, int endpc, int pc, unsigned char *state, int *mins, int *maxs, int *lo, int *hi) {
    if (pc == endpc) {
        *lo = 0;
        *hi = 0;
        return 1;
    }
    if (pc > endpc || state[pc] == 1) {
        return 0;
    }
    if (state[pc] == 2) {
        *lo = mins[pc];
        *hi = maxs[pc];
        return mins[pc] >= 0;
    }
    state[pc] = 1;
    Op op = ops[pc];
    int valid = 0;
    int alo = 0;
    int ahi = 0;
    if (op.op == OP_SPLIT) {
        int blo = 0;
        int bhi = 0;
        valid = look_width_range(ops, endpc, op.a, state, mins, maxs, &alo, &ahi) &&
                look_width_range(ops, endpc, op.b, state, mins, maxs, &blo, &bhi);
        *lo = alo < blo ? alo : blo;
        *hi = ahi > bhi ? ahi : bhi;
    } else if (op.op == OP_JUMP) {
        valid = look_width_range(ops, endpc, op.a, state, mins, maxs, lo, hi);
    } else if (op.op == OP_CHAR || op.op == OP_ANY || op.op == OP_CLASS) {
        valid = look_width_range(ops, endpc, pc + 1, state, mins, maxs, lo, hi);
        *lo += 1;
        *hi += 1;
    } else if (op.op == OP_SAVE || op.op == OP_BOL || op.op == OP_EOL || op.op == OP_ABS_BOL || op.op == OP_ABS_EOL ||
               op.op == OP_WB || op.op == OP_NWB) {
        valid = look_width_range(ops, endpc, pc + 1, state, mins, maxs, lo, hi);
    } else if (op.op == OP_LOOK) {
        valid = look_width_range(ops, endpc, op.b + 1, state, mins, maxs, lo, hi);
    }
    if (valid) {
        mins[pc] = *lo;
        maxs[pc] = *hi;
    }
    state[pc] = valid ? 2 : 0;
    return valid;
}

static int lookbehind_fixed_width(Comp *c, int start, int end, int *width) {
    int64_t n = c->len;
    unsigned char *state = calloc((size_t)n, 1);
    int *mins = malloc((size_t)n * sizeof(int));
    int *maxs = malloc((size_t)n * sizeof(int));
    if (state == NULL || mins == NULL || maxs == NULL) {
        abort();
    }
    for (int64_t i = 0; i < n; i++) {
        mins[i] = -1;
        maxs[i] = -1;
    }
    int lo = 0;
    int hi = 0;
    int valid = look_width_range(c->ops, end, start, state, mins, maxs, &lo, &hi);
    free(state);
    free(mins);
    free(maxs);
    if (valid && lo == hi) {
        *width = lo;
        return 1;
    }
    return 0;
}

static void compile_atom(Comp *c) {
    if (c->i >= c->n) {
        re_err(c, "unexpected end of pattern");
        return;
    }
    char ch = c->p[c->i];
    if (ch == '(') {
        c->i++;
        int cap = 1;
        int look_ahead = 0;
        int look_positive = 0;
        if (c->i + 1 < c->n && c->p[c->i] == '?' && c->p[c->i + 1] == ':') {
            cap = 0;
            c->i += 2;
        } else if (c->i + 1 < c->n && c->p[c->i] == '?' && (c->p[c->i + 1] == '=' || c->p[c->i + 1] == '!')) {
            cap = 0;
            look_ahead = 1;
            look_positive = c->p[c->i + 1] == '=';
            c->i += 2;
        } else if (c->i + 2 < c->n && c->p[c->i] == '?' && c->p[c->i + 1] == '<' &&
                   (c->p[c->i + 2] == '=' || c->p[c->i + 2] == '!')) {
            cap = 0;
            look_ahead = 0;
            look_positive = c->p[c->i + 2] == '=';
            c->i += 3;
            int look = emit(c, (Op){OP_LOOK, look_positive, 0, 0});
            compile_alt(c);
            if (c->i >= c->n || c->p[c->i] != ')') {
                re_err(c, "missing )");
                return;
            }
            c->i++;
            int end = emit(c, (Op){OP_LOOK_END, 0, 0, 0});
            c->ops[look].b = end;
            int width = 0;
            if (!lookbehind_fixed_width(c, look + 1, end, &width)) {
                re_err(c, "look-behind requires fixed-width pattern");
                return;
            }
            c->ops[look].a = look_positive | (width << 1);
            return;
        } else if (c->i + 1 < c->n && c->p[c->i] == '?') {
            /* The inline flag group emits nothing: scan_inline_flags already
               joined the letters into the compile flags. */
            int64_t j = c->i + 1;
            int any = 0;
            while (j < c->n) {
                char f = c->p[j];
                if (f == 'i' || f == 'm' || f == 's' || f == 'x' || f == 'a' || f == 'u' || f == 'L') {
                    any = 1;
                    j++;
                } else {
                    break;
                }
            }
            if (any && j < c->n && c->p[j] == ')') {
                c->i = j + 1;
                return;
            }
            re_err(c, "unsupported regular expression");
            return;
        }
        if (look_ahead) {
            int look = emit(c, (Op){OP_LOOK, look_positive, 0, 1});
            compile_alt(c);
            if (c->i >= c->n || c->p[c->i] != ')') {
                re_err(c, "missing )");
                return;
            }
            c->i++;
            int end = emit(c, (Op){OP_LOOK_END, 0, 0, 0});
            c->ops[look].b = end;
            return;
        }
        int g = 0;
        if (cap) {
            c->groups++;
            if (c->groups >= 32) {
                re_err(c, "too many capturing groups");
                return;
            }
            g = c->groups;
            Op save = {OP_SAVE, g, 0, 0};
            emit(c, save);
        }
        compile_alt(c);
        if (c->i >= c->n || c->p[c->i] != ')') {
            re_err(c, "missing )");
            return;
        }
        c->i++;
        if (cap) {
            Op save = {OP_SAVE, g, 1, 0};
            emit(c, save);
        }
        return;
    }
    if (ch == '[') {
        compile_class(c);
        return;
    }
    if (ch == '^') {
        c->i++;
        Op op = {OP_BOL, 0, 0, 0};
        emit(c, op);
        return;
    }
    if (ch == '$') {
        c->i++;
        Op op = {OP_EOL, 0, 0, 0};
        emit(c, op);
        return;
    }
    if (ch == '.') {
        c->i++;
        Op op = {OP_ANY, 0, 0, 0};
        emit(c, op);
        return;
    }
    if (ch == '\\') {
        compile_escape(c);
        return;
    }
    c->i++;
    Op op = {OP_CHAR, 0, 0, (unsigned char)ch};
    emit(c, op);
}

static void relocate(Op *ops, int count, int delta) {
    for (int i = 0; i < count; i++) {
        if (ops[i].op == OP_SPLIT || ops[i].op == OP_JUMP) {
            ops[i].a += delta;
            if (ops[i].op == OP_SPLIT) {
                ops[i].b += delta;
            }
        } else if (ops[i].op == OP_LOOK) {
            ops[i].b += delta;
        }
    }
}

static void append_ops(Comp *c, Op *ops, int count, int base_was) {
    int delta = (int)c->len - base_was;
    for (int i = 0; i < count; i++) {
        Op op = ops[i];
        if (op.op == OP_SPLIT || op.op == OP_JUMP) {
            op.a += delta;
            if (op.op == OP_SPLIT) {
                op.b += delta;
            }
        } else if (op.op == OP_LOOK) {
            op.b += delta;
        }
        emit(c, op);
    }
}

static int parse_quant(Comp *c, int *min, int *max, int *greedy) {
    if (c->i >= c->n) {
        return 0;
    }
    char ch = c->p[c->i];
    if (ch == '*') {
        *min = 0;
        *max = -1;
        c->i++;
    } else if (ch == '+') {
        *min = 1;
        *max = -1;
        c->i++;
    } else if (ch == '?') {
        *min = 0;
        *max = 1;
        c->i++;
    } else if (ch == '{') {
        int64_t save = c->i;
        c->i++;
        int saw_num = 0;
        int lo = 0;
        while (c->i < c->n && c->p[c->i] >= '0' && c->p[c->i] <= '9') {
            saw_num = 1;
            lo = lo * 10 + (c->p[c->i] - '0');
            if (lo > 100000) {
                re_err(c, "repeat is too large");
                return 0;
            }
            c->i++;
        }
        int hi = lo;
        int unbounded = 0;
        if (c->i < c->n && c->p[c->i] == ',') {
            c->i++;
            if (c->i < c->n && c->p[c->i] >= '0' && c->p[c->i] <= '9') {
                hi = 0;
                while (c->i < c->n && c->p[c->i] >= '0' && c->p[c->i] <= '9') {
                    hi = hi * 10 + (c->p[c->i] - '0');
                    if (hi > 100000) {
                        re_err(c, "repeat is too large");
                        return 0;
                    }
                    c->i++;
                }
            } else {
                unbounded = 1;
                hi = -1;
            }
        } else if (!saw_num) {
            c->i = save;
            return 0;
        }
        if (c->i >= c->n || c->p[c->i] != '}') {
            c->i = save;
            return 0;
        }
        c->i++;
        if (!unbounded && hi < lo) {
            re_err(c, "min repeat greater than max");
            return 0;
        }
        *min = saw_num ? lo : 0;
        *max = unbounded ? -1 : hi;
    } else {
        return 0;
    }
    *greedy = 1;
    if (c->i < c->n && c->p[c->i] == '?') {
        *greedy = 0;
        c->i++;
    }
    return 1;
}

static void emit_copy(Comp *c, Op *atom, int count) {
    append_ops(c, atom, count, 0);
}

static void emit_star(Comp *c, Op *atom, int count, int greedy) {
    int split = emit(c, (Op){OP_SPLIT, 0, 0, 0});
    int take = (int)c->len;
    emit_copy(c, atom, count);
    emit(c, (Op){OP_JUMP, split, 0, 0});
    int done = (int)c->len;
    if (greedy) {
        c->ops[split].a = take;
        c->ops[split].b = done;
    } else {
        c->ops[split].a = done;
        c->ops[split].b = take;
    }
}

static void emit_opt(Comp *c, Op *atom, int count, int greedy) {
    int split = emit(c, (Op){OP_SPLIT, 0, 0, 0});
    int take = (int)c->len;
    emit_copy(c, atom, count);
    int done = (int)c->len;
    if (greedy) {
        c->ops[split].a = take;
        c->ops[split].b = done;
    } else {
        c->ops[split].a = done;
        c->ops[split].b = take;
    }
}

static void compile_repeat(Comp *c) {
    int op_at = (int)c->len;
    compile_atom(c);
    if (c->err) {
        return;
    }
    int count = (int)c->len - op_at;
    int min = 0;
    int max = 0;
    int greedy = 1;
    if (!parse_quant(c, &min, &max, &greedy)) {
        return;
    }
    if (min > 64 || (max >= 0 && max - min > 64)) {
        re_err(c, "repeat is too large");
        return;
    }
    Op *atom = malloc((size_t)count * sizeof(Op));
    if (atom == NULL) {
        abort();
    }
    memcpy(atom, c->ops + op_at, (size_t)count * sizeof(Op));
    relocate(atom, count, -op_at);
    c->len = op_at;
    for (int k = 0; k < min; k++) {
        emit_copy(c, atom, count);
    }
    if (max < 0) {
        emit_star(c, atom, count, greedy);
    } else {
        for (int k = min; k < max; k++) {
            emit_opt(c, atom, count, greedy);
        }
    }
    free(atom);
}

static void compile_concat(Comp *c) {
    while (starts_atom(c) && c->err == NULL) {
        compile_repeat(c);
    }
}

static void compile_alt(Comp *c) {
    if (!has_top_alt(c)) {
        compile_concat(c);
        return;
    }
    int split = emit(c, (Op){OP_SPLIT, 0, 0, 0});
    compile_concat(c);
    int jump = emit(c, (Op){OP_JUMP, 0, 0, 0});
    if (c->i >= c->n || c->p[c->i] != '|') {
        re_err(c, "expected alternation");
        return;
    }
    c->i++;
    int right = (int)c->len;
    compile_alt(c);
    int end = (int)c->len;
    c->ops[split].a = split + 1;
    c->ops[split].b = right;
    c->ops[jump].a = end;
}

static void compile_pattern(Comp *c) {
    compile_alt(c);
    if (c->err) {
        return;
    }
    if (c->i != c->n) {
        re_err(c, "unbalanced pattern");
        return;
    }
    emit(c, (Op){OP_MATCH, 0, 0, 0});
}

static void eng_fail(Eng *e, int code, const char *msg) {
    free(e->stack);
    e->stack = NULL;
    if (e->pool) {
        free(e->pool->ops);
        free(e->pool->bits);
        e->pool->ops = NULL;
        e->pool->bits = NULL;
    }
    ps_raise_cstr(code, msg);
}

static void eng_push(Eng *e, int pc, int64_t sp) {
    if (e->top == e->scap) {
        int64_t cap = e->scap == 0 ? 64 : e->scap * 2;
        if (cap > 1000000) {
            eng_fail(e, PS_RUNTIME, "regular expression fuel exhausted");
        }
        Frame *stack = realloc(e->stack, (size_t)cap * sizeof(Frame));
        if (stack == NULL) {
            abort();
        }
        e->stack = stack;
        e->scap = cap;
    }
    Frame *fr = &e->stack[e->top++];
    fr->pc = pc;
    fr->sp = sp;
    memcpy(fr->cs, e->cs, sizeof fr->cs);
    memcpy(fr->ce, e->ce, sizeof fr->ce);
}

static int eng_pop(Eng *e, int *pc, int64_t *sp) {
    if (e->top == 0) {
        return 0;
    }
    Frame *fr = &e->stack[--e->top];
    *pc = fr->pc;
    *sp = fr->sp;
    memcpy(e->cs, fr->cs, sizeof e->cs);
    memcpy(e->ce, fr->ce, sizeof e->ce);
    return 1;
}

static int word_at(Eng *e, int64_t sp) {
    if (sp < 0 || sp >= e->tlen) {
        return 0;
    }
    return is_word((unsigned char)e->text[sp]);
}

static int eng_run(Eng *e, int pc, int64_t sp);

static int look_submatch(Eng *e, int pc, int64_t sp, int64_t *end, int64_t cs[32], int64_t ce[32]) {
    Eng sub = *e;
    sub.stack = NULL;
    sub.top = 0;
    sub.scap = 0;
    sub.pool = NULL;
    sub.end = -1;
    int hit = eng_run(&sub, pc, sp);
    e->fuel = sub.fuel;
    if (hit) {
        *end = sub.end;
        memcpy(cs, sub.cs, sizeof sub.cs);
        memcpy(ce, sub.ce, sizeof sub.ce);
    }
    free(sub.stack);
    return hit;
}

static int look_test(Eng *e, int pc, int64_t sp, int positive, int ahead, int width) {
    int64_t end = -1;
    int64_t cs[32];
    int64_t ce[32];
    if (ahead) {
        int hit = look_submatch(e, pc, sp, &end, cs, ce);
        if (positive && hit) {
            memcpy(e->cs, cs, sizeof e->cs);
            memcpy(e->ce, ce, sizeof e->ce);
        }
        return positive ? hit : !hit;
    }
    int hit = 0;
    if (sp >= width) {
        hit = look_submatch(e, pc, sp - width, &end, cs, ce) && end == sp;
    }
    if (positive && hit) {
        memcpy(e->cs, cs, sizeof e->cs);
        memcpy(e->ce, ce, sizeof e->ce);
    }
    return positive ? hit : !hit;
}

static int eng_run(Eng *e, int pc, int64_t sp) {
    while (1) {
        if (--e->fuel < 0) {
            eng_fail(e, PS_RUNTIME, "regular expression fuel exhausted");
        }
        Op op = e->ops[pc];
        switch (op.op) {
        case OP_CHAR:
            if (sp < e->tlen &&
                ((unsigned char)e->text[sp] == (unsigned char)op.c ||
                 ((e->flags & RE_I) && fold((unsigned char)e->text[sp]) == fold((unsigned char)op.c)))) {
                pc++;
                sp++;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        case OP_ANY:
            if (sp < e->tlen && ((e->flags & RE_S) || e->text[sp] != '\n')) {
                pc++;
                sp++;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        case OP_CLASS: {
            int ok = 0;
            if (sp < e->tlen) {
                int has = bit_has(&e->bits[op.a], (unsigned char)e->text[sp]);
                ok = e->bits[op.a].negate ? !has : has;
            }
            if (ok) {
                pc++;
                sp++;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        }
        case OP_BOL:
            if (sp == 0 || ((e->flags & RE_M) && e->text[sp - 1] == '\n')) {
                pc++;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        case OP_EOL:
            if (sp == e->tlen || (e->text[sp] == '\n' && ((e->flags & RE_M) || sp == e->tlen - 1))) {
                pc++;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        case OP_ABS_BOL:
            if (sp == 0) {
                pc++;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        case OP_ABS_EOL:
            if (sp == e->tlen) {
                pc++;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        case OP_WB:
        case OP_NWB: {
            int bound = word_at(e, sp - 1) != word_at(e, sp);
            int ok = op.op == OP_WB ? bound : !bound;
            if (ok) {
                pc++;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        }
        case OP_BACK: {
            int g = op.a;
            if (e->cs[g] < 0 || e->ce[g] < e->cs[g]) {
                if (!eng_pop(e, &pc, &sp)) {
                    return 0;
                }
                break;
            }
            int64_t n = e->ce[g] - e->cs[g];
            int same = 0;
            if (sp + n <= e->tlen) {
                if (e->flags & RE_I) {
                    same = 1;
                    for (int64_t k = 0; k < n; k++) {
                        if (fold((unsigned char)e->text[sp + k]) !=
                            fold((unsigned char)e->text[e->cs[g] + k])) {
                            same = 0;
                            break;
                        }
                    }
                } else {
                    same = n == 0 || memcmp(e->text + sp, e->text + e->cs[g], (size_t)n) == 0;
                }
            }
            if (same) {
                sp += n;
                pc++;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        }
        case OP_SPLIT:
            eng_push(e, op.b, sp);
            pc = op.a;
            break;
        case OP_JUMP:
            pc = op.a;
            break;
        case OP_SAVE:
            if (op.b == 0) {
                e->cs[op.a] = sp;
            } else {
                e->ce[op.a] = sp;
            }
            pc++;
            break;
        case OP_LOOK:
            if (look_test(e, pc + 1, sp, op.c ? op.a : op.a & 1, op.c, op.c ? 0 : op.a >> 1)) {
                pc = op.b + 1;
                break;
            }
            if (!eng_pop(e, &pc, &sp)) {
                return 0;
            }
            break;
        case OP_LOOK_END:
            e->end = sp;
            return 1;
        case OP_MATCH:
            e->end = sp;
            return 1;
        default:
            eng_fail(e, PS_VALUE, "bad regular expression program");
        }
    }
}

static void eng_clear(Eng *e) {
    for (int i = 0; i < 32; i++) {
        e->cs[i] = -1;
        e->ce[i] = -1;
    }
    e->top = 0;
}

static int eng_search(Eng *e, int64_t pos, int64_t *start, int64_t *end) {
    for (int64_t i = pos; i <= e->tlen; i++) {
        eng_clear(e);
        if (eng_run(e, 0, i)) {
            *start = i;
            *end = e->end;
            e->cs[0] = i;
            e->ce[0] = e->end;
            return 1;
        }
    }
    return 0;
}

static void compile_or_raise(Comp *c) {
    if (c->shared) {
        return;
    }
    compile_pattern(c);
    if (c->err) {
        const char *msg = c->err;
        free(c->ops);
        free(c->bits);
        c->ops = NULL;
        c->bits = NULL;
        ps_raise_cstr(PS_VALUE, msg);
    }
    pthread_mutex_lock(&re_cache_mu);
    if (re_cache_n < RE_CACHE_SIZE) {
        ReCacheEnt *ent = &re_cache[re_cache_n];
        /* The key is the pattern pointer by design, so the cache owns a
           reference: ARC may otherwise free the backing and hand the same
           address to a different pattern, which would collide here. */
        ps_rt_str_retain(c->keypat);
        ent->pat = c->keypat;
        ent->pn = c->keypn;
        ent->flags = c->keyflags;
        ent->comp = *c;
        re_cache_n++;
        c->shared = 1;
    }
    pthread_mutex_unlock(&re_cache_mu);
}

static void eng_init(Eng *e, Comp *c, const char *text, int64_t tlen) {
    memset(e, 0, sizeof *e);
    e->text = text;
    e->tlen = tlen;
    e->ops = c->ops;
    e->bits = c->bits;
    e->flags = c->flags;
    /* The budget scales with the scan: every position costs a few steps
       per pattern op even when the match fails at once, so a fixed
       budget exhausted on megabyte-scale texts whose matches CPython
       finds without trouble (issue #1591). The linear term keeps the
       guard for the exponential-backtracking patterns it exists for:
       those explode at small sizes, long before the linear allowance
       matters. */
    e->fuel = 2000000 + tlen * (c->len + 16);
    e->pool = c;
    eng_clear(e);
}

static void eng_free(Eng *e) {
    free(e->stack);
    if (!e->pool->shared) {
        free(e->pool->ops);
        free(e->pool->bits);
    }
}

static PsBuf slice_of(const char *text, int64_t a, int64_t b) {
    PsBuf out;
    if (a < 0 || b < a) {
        ps_buf_copy(&out, "", 0);
        return out;
    }
    ps_buf_copy(&out, text + a, b - a);
    return out;
}

static void push_piece(PsSeq *seq, const char *text, int64_t a, int64_t b) {
    PsBuf piece = slice_of(text, a, b);
    ps_seq_push(seq, &piece);
}

/* re.X: whitespace and '#' comments outside classes and escapes are
part of the spelling, not the pattern. The stripped copy is owned. */
static void strip_verbose(Comp *c) {
    char *out = malloc((size_t)c->n + 1);
    if (out == NULL) {
        abort();
    }
    int64_t w = 0;
    int in_class = 0;
    for (int64_t i = 0; i < c->n; i++) {
        char ch = c->p[i];
        if (ch == '\\' && i + 1 < c->n) {
            out[w++] = ch;
            out[w++] = c->p[++i];
            continue;
        }
        if (in_class) {
            out[w++] = ch;
            if (ch == ']') {
                in_class = 0;
            }
            continue;
        }
        if (ch == '[') {
            in_class = 1;
            out[w++] = ch;
            continue;
        }
        if (ch == '#') {
            while (i < c->n && c->p[i] != '\n') {
                i++;
            }
            continue;
        }
        if (ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r' || ch == '\f' || ch == '\v') {
            continue;
        }
        out[w++] = ch;
    }
    c->owned = out;
    c->p = out;
    c->n = w;
}

/* CPython's inline flag group `(?aiLmsux)`: wherever the group appears the
   letters join the compile flags of the whole pattern, which is why CPython
   deprecated the group outside the pattern start. Scan before compiling so
   the flags shape the parse itself; a `\` escape or a `[...]` class hides
   the parentheses, and a scoped `(?i:...)` group is not the global spelling. */
static void scan_inline_flags(Comp *c) {
    int in_class = 0;
    int leading = 1;
    for (int64_t i = 0; i + 2 < c->n; i++) {
        char ch = c->p[i];
        if (ch == '\\') {
            leading = 0;
            i++;
            continue;
        }
        if (in_class) {
            if (ch == ']') {
                in_class = 0;
            }
            continue;
        }
        if (ch == '[') {
            leading = 0;
            in_class = 1;
            continue;
        }
        if (ch != '(' || c->p[i + 1] != '?') {
            leading = 0;
            continue;
        }
        int64_t j = i + 2;
        int64_t bits = 0;
        while (j < c->n) {
            char f = c->p[j];
            if (f == 'i') {
                bits |= RE_I;
            } else if (f == 'm') {
                bits |= RE_M;
            } else if (f == 's') {
                bits |= RE_S;
            } else if (f == 'x') {
                bits |= RE_X;
            } else if (f == 'a') {
                bits |= RE_A;
            } else if (f == 'u') {
                bits |= RE_U;
            } else if (f == 'L') {
                bits |= RE_L;
            } else {
                break;
            }
            j++;
        }
        if (j > i + 2 && j < c->n && c->p[j] == ')') {
            /* CPython takes the group only in the leading run of flag
               groups; anywhere later it is a compile error. */
            if (!leading) {
                static char msg[96];
                snprintf(msg, sizeof msg, "global flags not at the start of the expression at position %lld", (long long)i);
                re_err(c, msg);
                return;
            }
            c->flags |= bits;
            continue;
        }
        leading = 0;
    }
}

static void comp_open(Comp *c, int64_t pn, char *pat, int64_t flags) {
    memset(c, 0, sizeof *c);
    if (flags & ~RE_KNOWN) {
        ps_raise_cstr(PS_VALUE, "unsupported regular expression flags");
    }
    if (flags & RE_L) {
        ps_raise_cstr(PS_VALUE, "re.L is not supported");
    }
    if (flags & RE_T) {
        ps_raise_cstr(PS_VALUE, "re.T is not supported");
    }
    if (flags & RE_DEBUG) {
        ps_raise_cstr(PS_VALUE, "re.DEBUG is not supported");
    }
    pthread_mutex_lock(&re_cache_mu);
    for (int k = 0; k < re_cache_n; k++) {
        if (re_cache[k].pat == pat && re_cache[k].pn == pn && re_cache[k].flags == flags) {
            *c = re_cache[k].comp;
            c->shared = 1;
            pthread_mutex_unlock(&re_cache_mu);
            return;
        }
    }
    pthread_mutex_unlock(&re_cache_mu);
    c->keypat = pat;
    c->keypn = pn;
    c->keyflags = flags;
    c->flags = flags;
    c->p = pat;
    c->n = pn;
    scan_inline_flags(c);
    if (c->flags & RE_X) {
        strip_verbose(c);
    }
}

static void comp_close(Comp *c) {
    if (!c->shared) {
        free(c->owned);
    }
}

/* One engine run. anchor 0 scans like re.search, 1 runs only position 0
(re.match), and 2 also requires the end (re.fullmatch). On a hit the
capture array stays live in eng for the caller to read. */
static int re_once(Comp *comp, Eng *eng, const char *text, int64_t tn, int anchor) {
    eng_init(eng, comp, text, tn);
    if (anchor == 0) {
        int64_t a = 0;
        int64_t b = 0;
        return eng_search(eng, 0, &a, &b);
    }
    eng_clear(eng);
    if (!eng_run(eng, 0, 0)) {
        return 0;
    }
    if (anchor == 2 && eng->end != tn) {
        return 0;
    }
    eng->cs[0] = 0;
    eng->ce[0] = eng->end;
    return 1;
}

static int32_t re_probe(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags, int anchor) {
    Comp comp;
    comp_open(&comp, pn, pat, flags);
    compile_or_raise(&comp);
    Eng eng;
    int32_t ok = re_once(&comp, &eng, text, tn, anchor);
    eng_free(&eng);
    comp_close(&comp);
    return ok;
}

int32_t ps_re_search_hit(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags) {
    return re_probe(pn, pat, tn, text, flags, 0);
}

int32_t ps_re_match_hit(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags) {
    return re_probe(pn, pat, tn, text, flags, 1);
}

int32_t ps_re_fullmatch_hit(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags) {
    return re_probe(pn, pat, tn, text, flags, 2);
}

typedef struct PsMatch {
    uint64_t rc;
    PsBuf text;
    PsSeq *spans;
} PsMatch;

typedef struct PsSubN {
    uint64_t rc;
    PsBuf s;
    int64_t n;
} PsSubN;

/* Re-runs the match after *_hit reported one and copies the capture
offsets into a flat i64 PsSeq, -1 for a group that did not take part.
Layout matches %cls.Match: a %ps.str text and a spans pointer. */
static void re_make(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags, int anchor,
                    PsMatch *out) {
    Comp comp;
    comp_open(&comp, pn, pat, flags);
    compile_or_raise(&comp);
    Eng eng;
    PsSeq *seq = ps_seq_new(8, 0);
    if (re_once(&comp, &eng, text, tn, anchor)) {
        /* A match object keeps its subject alive in CPython. The text field
           is a view, so the record acquires the backing it points into. */
        ps_rt_str_retain(text);
        ps_buf_view(&out->text, text, tn);
        for (int g = 0; g <= comp.groups; g++) {
            ps_seq_push(seq, &eng.cs[g]);
            ps_seq_push(seq, &eng.ce[g]);
        }
    } else {
        ps_buf_copy(&out->text, "", 0);
    }
    out->spans = seq;
    eng_free(&eng);
    comp_close(&comp);
}

void ps_re_search_make(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags, PsMatch *out) {
    re_make(pn, pat, tn, text, flags, 0, out);
}

void ps_re_match_make(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags, PsMatch *out) {
    re_make(pn, pat, tn, text, flags, 1, out);
}

void ps_re_fullmatch_make(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags, PsMatch *out) {
    re_make(pn, pat, tn, text, flags, 2, out);
}

static int64_t *match_span(PsMatch *m, int64_t g) {
    if (m->spans == NULL || g < 0 || 2 * g + 1 >= m->spans->len) {
        ps_raise_cstr(PS_INDEX, "no such group");
    }
    return (int64_t *)m->spans->data + 2 * g;
}

int32_t ps_match_group_hit(PsMatch *m, int64_t g) { return match_span(m, g)[0] >= 0; }

void ps_match_group(PsMatch *m, int64_t g, PsBuf *out) {
    int64_t *sp = match_span(m, g);
    if (sp[0] < 0) {
        ps_buf_copy(out, "", 0);
        return;
    }
    ps_buf_copy(out, m->text.data + sp[0], sp[1] - sp[0]);
}

int64_t ps_match_start(PsMatch *m, int64_t g) { return match_span(m, g)[0]; }

int64_t ps_match_end(PsMatch *m, int64_t g) { return match_span(m, g)[1]; }

/* finditer materializes every match the scan finds, one PsMatch cell per
   hit, in the order the positions advance. The laziness of CPython's
   iterator is not observable over a finite string, so the eager list is
   the same sequence; the scan shares one engine and its fuel budget the
   way findall does. */
PsSeq *ps_re_finditer(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags) {
    Comp comp;
    comp_open(&comp, pn, pat, flags);
    compile_or_raise(&comp);
    Eng eng;
    eng_init(&eng, &comp, text, tn);
    PsSeq *out = ps_seq_new(8, 0);
    int64_t pos = 0;
    while (pos <= tn) {
        int64_t a = 0;
        int64_t b = 0;
        if (!eng_search(&eng, pos, &a, &b)) {
            break;
        }
        PsMatch *m = ps_alloc((int64_t)sizeof(PsMatch));
        ps_rt_str_retain(text);
        ps_buf_view(&m->text, text, tn);
        PsSeq *seq = ps_seq_new(8, 0);
        for (int g = 0; g <= comp.groups; g++) {
            ps_seq_push(seq, &eng.cs[g]);
            ps_seq_push(seq, &eng.ce[g]);
        }
        m->spans = seq;
        ps_seq_push(out, &m);
        if (b > a) {
            pos = b;
        } else if (b == tn) {
            break;
        } else {
            pos = b + 1;
        }
    }
    eng_free(&eng);
    comp_close(&comp);
    return out;
}

PsSeq *ps_re_findall(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags) {
    Comp comp;
    comp_open(&comp, pn, pat, flags);
    compile_or_raise(&comp);
    if (comp.groups >= 2) {
        free(comp.ops);
        free(comp.bits);
        ps_raise_cstr(PS_VALUE, "re.findall with multiple capturing groups returns tuples");
    }
    Eng eng;
    eng_init(&eng, &comp, text, tn);
    PsSeq *seq = ps_seq_new(16, 0);
    int64_t pos = 0;
    while (pos <= tn) {
        int64_t a = 0;
        int64_t b = 0;
        if (!eng_search(&eng, pos, &a, &b)) {
            break;
        }
        if (comp.groups == 0) {
            push_piece(seq, text, a, b);
        } else if (eng.cs[1] < 0) {
            push_piece(seq, text, 0, 0);
        } else {
            push_piece(seq, text, eng.cs[1], eng.ce[1]);
        }
        if (b > a) {
            pos = b;
        } else if (b == tn) {
            break;
        } else {
            pos = b + 1;
        }
    }
    eng_free(&eng);
    comp_close(&comp);
    return seq;
}

PsSeq *ps_re_findall_groups(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags, int64_t csize, int64_t foff, int64_t rcword) {
    Comp comp;
    int g;
    comp_open(&comp, pn, pat, flags);
    compile_or_raise(&comp);
    if (comp.groups < 2 || comp.groups > 4) {
        free(comp.ops);
        free(comp.bits);
        ps_raise_cstr(PS_VALUE, "re.findall group count is not 2 to 4");
    }
    Eng eng;
    eng_init(&eng, &comp, text, tn);
    PsSeq *seq = ps_seq_new((int64_t)sizeof(void *), 0);
    int64_t pos = 0;
    while (pos <= tn) {
        int64_t a = 0;
        int64_t b = 0;
        PsBuf *row;
        if (!eng_search(&eng, pos, &a, &b)) {
            break;
        }
        /* The rows are counted records of the synthetic tuple class now
           (slice (d)): born with the class's rc word at offset zero, the
           group bufs packed at the class layout the emitter passes - the
           first field at foff, the rest contiguous PsBufs past it. */
        row = malloc((size_t)csize);
        if (row == NULL) {
            abort();
        }
        memset(row, 0, (size_t)csize);
        *(uint64_t *)row = (uint64_t)rcword;
        for (g = 0; g < comp.groups; g++) {
            PsBuf *field = (PsBuf *)((char *)row + foff + (int64_t)(g * (int)sizeof(PsBuf)));
            if (eng.cs[g + 1] < 0) {
                ps_buf_copy(field, "", 0);
            } else {
                *field = slice_of(text, eng.cs[g + 1], eng.ce[g + 1]);
            }
        }
        ps_seq_push(seq, &row);
        if (b > a) {
            pos = b;
        } else if (b == tn) {
            break;
        } else {
            pos = b + 1;
        }
    }
    eng_free(&eng);
    return seq;
}

static int repl_expand(Eng *e, const char *repl, int64_t rn, int groups, PsGrow *g) {
    for (int64_t i = 0; i < rn; i++) {
        char ch = repl[i];
        if (ch != '\\') {
            ps_grow_byte(g, (unsigned char)ch);
            continue;
        }
        if (i + 1 >= rn) {
            return 0;
        }
        char ech = repl[++i];
        if (ech == '\\') {
            ps_grow_byte(g, '\\');
            continue;
        }
        if (ech == '0' && (i + 1 >= rn || repl[i + 1] < '0' || repl[i + 1] > '9')) {
            ps_grow_byte(g, 0);
            continue;
        }
        if (ech >= '1' && ech <= '9') {
            int val = ech - '0';
            while (i + 1 < rn && repl[i + 1] >= '0' && repl[i + 1] <= '9') {
                val = val * 10 + (repl[i + 1] - '0');
                i++;
            }
            if (val < 1 || val > groups) {
                return 0;
            }
            if (e->cs[val] >= 0) {
                ps_grow_add(g, e->text + e->cs[val], e->ce[val] - e->cs[val]);
            }
            continue;
        }
        return 0;
    }
    return 1;
}

static void sub_core(int64_t pn, char *pat, int64_t rn, char *repl, int64_t tn, char *text,
                     int64_t count, int64_t flags, int64_t *subs, PsBuf *out) {
    Comp comp;
    comp_open(&comp, pn, pat, flags);
    compile_or_raise(&comp);
    Eng eng;
    eng_init(&eng, &comp, text, tn);
    PsGrow g;
    ps_grow_init(&g);
    int64_t pos = 0;
    int64_t did = 0;
    while (pos <= tn) {
        int64_t a = 0;
        int64_t b = 0;
        if ((count > 0 && did == count) || !eng_search(&eng, pos, &a, &b)) {
            ps_grow_add(&g, text + pos, tn - pos);
            break;
        }
        did++;
        ps_grow_add(&g, text + pos, a - pos);
        if (!repl_expand(&eng, repl, rn, comp.groups, &g)) {
            free(g.data);
            eng_free(&eng);
            comp_close(&comp);
            ps_raise_cstr(PS_VALUE, "bad escape in replacement");
        }
        if (b > a) {
            pos = b;
        } else if (b == tn) {
            break;
        } else {
            ps_grow_add(&g, text + b, 1);
            pos = b + 1;
        }
    }
    eng_free(&eng);
    comp_close(&comp);
    *subs = did;
    ps_grow_finish_str(&g, out);
}

void ps_re_sub(int64_t pn, char *pat, int64_t rn, char *repl, int64_t tn, char *text, int64_t count,
               int64_t flags, PsBuf *out) {
    int64_t did = 0;
    sub_core(pn, pat, rn, repl, tn, text, count, flags, &did, out);
}

void ps_re_subn(int64_t pn, char *pat, int64_t rn, char *repl, int64_t tn, char *text, int64_t count,
                int64_t flags, PsSubN *out) {
    sub_core(pn, pat, rn, repl, tn, text, count, flags, &out->n, &out->s);
}

PsSeq *ps_re_split(int64_t pn, char *pat, int64_t tn, char *text, int64_t maxsplit, int64_t flags) {
    Comp comp;
    comp_open(&comp, pn, pat, flags);
    compile_or_raise(&comp);
    Eng eng;
    eng_init(&eng, &comp, text, tn);
    PsSeq *seq = ps_seq_new(16, 0);
    int64_t last = 0;
    int64_t pos = 0;
    int64_t did = 0;
    while (pos <= tn) {
        int64_t a = 0;
        int64_t b = 0;
        if ((maxsplit > 0 && did == maxsplit) || !eng_search(&eng, pos, &a, &b)) {
            push_piece(seq, text, last, tn);
            break;
        }
        did++;
        push_piece(seq, text, last, a);
        for (int g = 1; g <= comp.groups; g++) {
            if (eng.cs[g] < 0) {
                push_piece(seq, text, 0, 0);
            } else {
                push_piece(seq, text, eng.cs[g], eng.ce[g]);
            }
        }
        if (b > a) {
            last = b;
            pos = b;
        } else if (b == tn) {
            push_piece(seq, text, last, tn);
            break;
        } else {
            last = b;
            pos = b + 1;
        }
    }
    eng_free(&eng);
    comp_close(&comp);
    return seq;
}

void ps_re_escape(int64_t n, char *p, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        int plain = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_';
        if (!plain) {
            ps_grow_byte(&g, '\\');
        }
        ps_grow_byte(&g, c);
    }
    ps_grow_finish_str(&g, out);
}
