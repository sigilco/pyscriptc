/* Backtracking subset of re. Patterns that can loop without consuming
(for example "()*") stop with RuntimeError once the fuel is spent.
ps_re_findall is the one-group form. Two to four groups go through
ps_re_findall_groups, which returns pointers to rows of PsBuf. A dynamic
pattern that actually has two or more groups still raises ValueError here.

Regex flavor: a str is UTF-8 and the engine steps over code points, so
every offset it stores is a byte offset on a code point boundary. There
is no POSIX regcomp. Literal chars, '.',
classes with ranges and negation, alternation, groups (capturing and
'(?:)'), '*', '+', '?', '{m,n}' with a lazy suffix, anchors '^', '$',
'\b', '\B', absolute anchors '\A\Z\z', lookahead and fixed-width
lookbehind assertions, class escapes '\d\D\w\W\s\S',
'\n\t\r\b', hex escapes '\xNN', '\uNNNN' and '\UNNNNNNNN', octal
escapes, backreferences '\1'-'\9', and escaped punctuation. The class
escapes and I follow the Unicode tables the way CPython's str patterns
do; A narrows both to ASCII. M lets '^'/'$' see line bounds, S lets '.'
match '\n', X strips whitespace and '#' comments outside classes, and U
is the default. L, T, DEBUG, and unknown bits raise ValueError at the
call. */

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

typedef struct Range {
    uint32_t lo;
    uint32_t hi;
} Range;

/* The class escapes a set carries, tested by property at match time. */
enum {
    CAT_D = 1,
    CAT_ND = 2,
    CAT_W = 4,
    CAT_NW = 8,
    CAT_S = 16,
    CAT_NS = 32
};

/* One character set: the ranges at [first, first + count) of the
   program's range pool plus the class escapes. `ascii` is the finished
   answer for the code points below 0x80, negation and folding included,
   so ASCII text never reaches the tables. */
typedef struct Class {
    unsigned char ascii[16];
    int negate;
    int cats;
    int first;
    int count;
} Class;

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
    Class *classes;
    int nclasses;
    Range *ranges;
    int nranges;
    int caprange;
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
   class tables read-only across engines; a miss publishes the freshly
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
    Class *classes;
    Range *ranges;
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

/* Free a program this call owns; a cached one stays with the cache. */
static void comp_free_program(Comp *c) {
    if (!c->shared) {
        free(c->ops);
        free(c->classes);
        free(c->ranges);
    }
    c->ops = NULL;
    c->classes = NULL;
    c->ranges = NULL;
}

static int is_cont(char ch) { return ((unsigned char)ch & 0xC0) == 0x80; }

/* The code point at p[i] and its width in bytes. A str is valid UTF-8, so
   the only guard is the one that keeps a read inside the buffer. */
static uint32_t cp_at(const char *p, int64_t n, int64_t i, int *width) {
    unsigned char lead = (unsigned char)p[i];
    if (lead < 0x80) {
        *width = 1;
        return lead;
    }
    int w = ps_utf8_len(lead);
    if (w < 2 || i + w > n) {
        *width = 1;
        return lead;
    }
    uint32_t cp = lead & (0x7Fu >> w);
    for (int k = 1; k < w; k++) {
        cp = (cp << 6) | ((unsigned char)p[i + k] & 0x3Fu);
    }
    *width = w;
    return cp;
}

/* The byte offset of the code point that ends at i (i > 0). */
static int64_t cp_prev(const char *p, int64_t i) {
    i--;
    while (i > 0 && is_cont(p[i])) {
        i--;
    }
    return i;
}

/* The byte offset after the code point at i, for the scans that step past
   an empty match. */
static int64_t cp_next(const char *p, int64_t n, int64_t i) {
    i++;
    while (i < n && is_cont(p[i])) {
        i++;
    }
    return i;
}

static int is_digit(uint32_t cp, int64_t flags) {
    if (cp < 0x80) {
        return cp >= '0' && cp <= '9';
    }
    return !(flags & RE_A) && ps_unicode_in_decimal(cp);
}

/* str.isalnum() or the underscore, CPython's definition. */
static int is_word(uint32_t cp, int64_t flags) {
    if (cp < 0x80) {
        return (cp >= 'A' && cp <= 'Z') || (cp >= 'a' && cp <= 'z') || (cp >= '0' && cp <= '9') || cp == '_';
    }
    if (flags & RE_A) {
        return 0;
    }
    int group = ps_unicode_cat_packed(cp) >> 8;
    return group == 'L' || group == 'N';
}

/* str.isspace(), which counts the four ASCII separators 0x1C-0x1F; under
   re.A only the six C spaces. */
static int is_space(uint32_t cp, int64_t flags) {
    if (cp < 0x80) {
        return cp == ' ' || (cp >= '\t' && cp <= '\r') || (!(flags & RE_A) && cp >= 0x1C && cp <= 0x1F);
    }
    return !(flags & RE_A) && (cp == 0x85 || (ps_unicode_cat_packed(cp) >> 8) == 'Z');
}

/* The lower-case letters CPython's re treats as equal although neither is
   the other's lower(): re._casefix, keyed to the smallest of each set. */
static const Range re_same_case[] = {
    {0xB5, 0xB5},     {0x131, 0x69},    {0x17F, 0x73},    {0x345, 0x345},   {0x390, 0x390},   {0x3B0, 0x3B0},
    {0x3B2, 0x3B2},   {0x3B5, 0x3B5},   {0x3B8, 0x3B8},   {0x3B9, 0x345},   {0x3BA, 0x3BA},   {0x3BC, 0xB5},
    {0x3C0, 0x3C0},   {0x3C1, 0x3C1},   {0x3C2, 0x3C2},   {0x3C3, 0x3C2},   {0x3C6, 0x3C6},   {0x3D0, 0x3B2},
    {0x3D1, 0x3B8},   {0x3D5, 0x3C6},   {0x3D6, 0x3C0},   {0x3F0, 0x3BA},   {0x3F1, 0x3C1},   {0x3F5, 0x3B5},
    {0x432, 0x432},   {0x434, 0x434},   {0x43E, 0x43E},   {0x441, 0x441},   {0x442, 0x442},   {0x44A, 0x44A},
    {0x463, 0x463},   {0x1C80, 0x432},  {0x1C81, 0x434},  {0x1C82, 0x43E},  {0x1C83, 0x441},  {0x1C84, 0x442},
    {0x1C85, 0x442},  {0x1C86, 0x44A},  {0x1C87, 0x463},  {0x1C88, 0x1C88}, {0x1E61, 0x1E61}, {0x1E9B, 0x1E61},
    {0x1FBE, 0x345},  {0x1FD3, 0x390},  {0x1FE3, 0x3B0},  {0xA64B, 0x1C88}, {0xFB05, 0xFB05}, {0xFB06, 0xFB05},
};

#define RE_SAME_CASE_N ((int)(sizeof re_same_case / sizeof re_same_case[0]))

static uint32_t lower_cp(uint32_t cp, int64_t flags) {
    if (cp < 0x80) {
        return cp >= 'A' && cp <= 'Z' ? cp + ('a' - 'A') : cp;
    }
    return flags & RE_A ? cp : ps_str_lower_cp(cp);
}

/* The one code point that stands for every case variant of cp under I. */
static uint32_t fold(uint32_t cp, int64_t flags) {
    cp = lower_cp(cp, flags);
    if (cp < 0x80 || (flags & RE_A)) {
        return cp;
    }
    for (int k = 0; k < RE_SAME_CASE_N && re_same_case[k].lo <= cp; k++) {
        if (re_same_case[k].lo == cp) {
            return re_same_case[k].hi;
        }
    }
    return cp;
}

static int cats_have(int cats, uint32_t cp, int64_t flags) {
    if (cats == 0) {
        return 0;
    }
    return ((cats & (CAT_D | CAT_ND)) && (cats & (is_digit(cp, flags) ? CAT_D : CAT_ND))) ||
           ((cats & (CAT_W | CAT_NW)) && (cats & (is_word(cp, flags) ? CAT_W : CAT_NW))) ||
           ((cats & (CAT_S | CAT_NS)) && (cats & (is_space(cp, flags) ? CAT_S : CAT_NS)));
}

static int ranges_have(const Range *ranges, int count, uint32_t cp) {
    for (int k = 0; k < count; k++) {
        if (cp >= ranges[k].lo && cp <= ranges[k].hi) {
            return 1;
        }
    }
    return 0;
}

static int class_test(const Class *cls, const Range *ranges, uint32_t cp, int64_t flags) {
    uint32_t low = flags & RE_I ? lower_cp(cp, flags) : cp;
    uint32_t key = flags & RE_I ? fold(cp, flags) : cp;
    int has = ranges_have(ranges + cls->first, cls->count, key) || cats_have(cls->cats, low, flags);
    return cls->negate ? !has : has;
}

static int class_has(const Class *cls, const Range *ranges, uint32_t cp, int64_t flags) {
    if (cp < 0x80) {
        return (cls->ascii[cp >> 3] >> (cp & 7)) & 1;
    }
    return class_test(cls, ranges, cp, flags);
}

static void class_add(Comp *c, Class *cls, uint32_t lo, uint32_t hi) {
    if (cls->count > 0) {
        Range *last = &c->ranges[c->nranges - 1];
        if (lo == last->hi + 1) {
            last->hi = hi;
            return;
        }
    }
    if (c->nranges == c->caprange) {
        c->caprange = c->caprange == 0 ? 8 : c->caprange * 2;
        c->ranges = realloc(c->ranges, (size_t)c->caprange * sizeof(Range));
        if (c->ranges == NULL) {
            abort();
        }
    }
    c->ranges[c->nranges++] = (Range){lo, hi};
    cls->count++;
}

/* Under I the text side is folded before the range test, so the set also
   needs the folded form of every member. */
static void class_fold(Comp *c, Class *cls) {
    int spelled = cls->count;
    for (int k = 0; k < spelled; k++) {
        Range range = c->ranges[cls->first + k];
        int64_t cp = range.lo;
        while ((cp = ps_str_next_lower_move((uint32_t)cp)) >= 0 && cp <= (int64_t)range.hi) {
            if (!(c->flags & RE_A) || cp < 0x80) {
                uint32_t to = fold((uint32_t)cp, c->flags);
                if (!ranges_have(c->ranges + cls->first, cls->count, to)) {
                    class_add(c, cls, to, to);
                }
            }
            cp++;
        }
        if (c->flags & RE_A) {
            continue;
        }
        for (int j = 0; j < RE_SAME_CASE_N; j++) {
            if (re_same_case[j].lo >= range.lo && re_same_case[j].lo <= range.hi &&
                !ranges_have(c->ranges + cls->first, cls->count, re_same_case[j].hi)) {
                class_add(c, cls, re_same_case[j].hi, re_same_case[j].hi);
            }
        }
    }
}

static void class_begin(Comp *c, Class *cls) {
    memset(cls, 0, sizeof *cls);
    cls->first = c->nranges;
}

/* Fold, fill the ASCII answers and emit the set as one OP_CLASS. */
static void class_emit(Comp *c, Class *cls) {
    if (c->flags & RE_I) {
        class_fold(c, cls);
    }
    for (uint32_t cp = 0; cp < 0x80; cp++) {
        if (class_test(cls, c->ranges, cp, c->flags)) {
            cls->ascii[cp >> 3] |= (unsigned char)(1u << (cp & 7));
        }
    }
    c->classes = realloc(c->classes, (size_t)(c->nclasses + 1) * sizeof(Class));
    if (c->classes == NULL) {
        abort();
    }
    c->classes[c->nclasses] = *cls;
    emit(c, (Op){OP_CLASS, c->nclasses, 0, 0});
    c->nclasses++;
}

static void emit_char(Comp *c, uint32_t cp) {
    emit(c, (Op){OP_CHAR, 0, 0, (int)(c->flags & RE_I ? fold(cp, c->flags) : cp)});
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
static int decode_hex_escape(Comp *c, char e, uint32_t *out) {
    int digits = e == 'x' ? 2 : e == 'u' ? 4 : e == 'U' ? 8 : 0;
    if (digits == 0) {
        return 0;
    }
    uint32_t value = 0;
    for (int k = 0; k < digits; k++) {
        int digit = c->i < c->n ? hex_value(c->p[c->i]) : -1;
        if (digit < 0) {
            re_err(c, "bad escape");
            return -1;
        }
        value = value * 16 + (uint32_t)digit;
        c->i++;
    }
    if (value > 0x10FFFF) {
        re_err(c, "bad escape");
        return -1;
    }
    *out = value;
    return 1;
}

static int decode_octal_escape(Comp *c, char e, uint32_t *out) {
    uint32_t value;
    if (e == '0') {
        value = 0;
    } else if (e >= '1' && e <= '7' && c->i + 1 < c->n && is_oct_digit(c->p[c->i]) &&
               is_oct_digit(c->p[c->i + 1])) {
        value = (uint32_t)(e - '0');
    } else {
        return 0;
    }
    int digits = 1;
    while (digits < 3 && c->i < c->n && is_oct_digit(c->p[c->i])) {
        value = value * 8 + (uint32_t)(c->p[c->i] - '0');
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

static int decode_single_escape(Comp *c, char e, uint32_t *out) {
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
    int width;
    *out = cp_at(c->p, c->n, c->i - 1, &width);
    c->i += width - 1;
    return 1;
}

static int read_class_char(Comp *c, uint32_t *out) {
    if (c->i >= c->n) {
        re_err(c, "unterminated character set");
        return 0;
    }
    if (c->p[c->i] != '\\') {
        int width;
        *out = cp_at(c->p, c->n, c->i, &width);
        c->i += width;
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

static int class_escape(char e) {
    switch (e) {
    case 'd':
        return CAT_D;
    case 'D':
        return CAT_ND;
    case 'w':
        return CAT_W;
    case 'W':
        return CAT_NW;
    case 's':
        return CAT_S;
    case 'S':
        return CAT_NS;
    default:
        return 0;
    }
}

static void compile_class(Comp *c) {
    c->i++;
    Class cls;
    class_begin(c, &cls);
    if (c->i < c->n && c->p[c->i] == '^') {
        cls.negate = 1;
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
            int cat = class_escape(c->p[c->i + 1]);
            if (cat != 0) {
                c->i += 2;
                cls.cats |= cat;
                continue;
            }
        }
        uint32_t ch;
        if (!read_class_char(c, &ch)) {
            return;
        }
        if (c->i + 1 < c->n && c->p[c->i] == '-' && c->p[c->i + 1] != ']') {
            c->i++;
            if (c->p[c->i] == '\\' && c->i + 1 < c->n && class_escape(c->p[c->i + 1]) != 0) {
                re_err(c, "unsupported class range");
                return;
            }
            uint32_t end;
            if (!read_class_char(c, &end)) {
                return;
            }
            if (end < ch) {
                re_err(c, "bad character range");
                return;
            }
            class_add(c, &cls, ch, end);
        } else {
            class_add(c, &cls, ch, ch);
        }
    }
    if (c->i >= c->n || c->p[c->i] != ']') {
        re_err(c, "unterminated character set");
        return;
    }
    c->i++;
    class_emit(c, &cls);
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
        uint32_t ch;
        int rc = decode_octal_escape(c, e, &ch);
        if (rc < 0) {
            return;
        }
        if (rc > 0) {
            emit_char(c, ch);
            return;
        }
        if (e >= '1' && e <= '9') {
            int g = e - '0';
            Op op = {OP_BACK, g, 0, 0};
            emit(c, op);
            return;
        }
    }
    int cat = class_escape(e);
    if (cat != 0) {
        Class cls;
        class_begin(c, &cls);
        cls.cats = cat;
        class_emit(c, &cls);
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
    uint32_t ch;
    if (!decode_single_escape(c, e, &ch)) {
        return;
    }
    emit_char(c, ch);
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
    int width;
    uint32_t cp = cp_at(c->p, c->n, c->i, &width);
    c->i += width;
    emit_char(c, cp);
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
        comp_free_program(e->pool);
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
    int width;
    return is_word(cp_at(e->text, e->tlen, sp, &width), e->flags);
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
    int64_t from = sp;
    int left = width;
    while (left > 0 && from > 0) {
        from = cp_prev(e->text, from);
        left--;
    }
    if (left == 0) {
        hit = look_submatch(e, pc, from, &end, cs, ce) && end == sp;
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
        case OP_ANY:
        case OP_CLASS: {
            int ok = 0;
            int width = 1;
            if (sp < e->tlen) {
                uint32_t cp = cp_at(e->text, e->tlen, sp, &width);
                if (op.op == OP_CHAR) {
                    ok = cp == (uint32_t)op.c || ((e->flags & RE_I) && fold(cp, e->flags) == (uint32_t)op.c);
                } else if (op.op == OP_ANY) {
                    ok = cp != '\n' || (e->flags & RE_S);
                } else {
                    ok = class_has(&e->classes[op.a], e->ranges, cp, e->flags);
                }
            }
            if (ok) {
                pc++;
                sp += width;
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
            int bound = word_at(e, sp > 0 ? cp_prev(e->text, sp) : -1) != word_at(e, sp);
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
            if (e->flags & RE_I) {
                /* Case variants differ in width, so both sides step. */
                int64_t from = e->cs[g];
                int64_t at = sp;
                same = 1;
                while (same && from < e->ce[g]) {
                    int fw = 1;
                    int aw = 1;
                    same = at < e->tlen && lower_cp(cp_at(e->text, e->tlen, from, &fw), e->flags) ==
                                               lower_cp(cp_at(e->text, e->tlen, at, &aw), e->flags);
                    from += fw;
                    at += aw;
                }
                n = at - sp;
            } else if (sp + n <= e->tlen) {
                same = n == 0 || memcmp(e->text + sp, e->text + e->cs[g], (size_t)n) == 0;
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
    for (int64_t i = pos; i <= e->tlen; i = cp_next(e->text, e->tlen, i)) {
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
        comp_free_program(c);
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
    e->classes = c->classes;
    e->ranges = c->ranges;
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
    comp_free_program(e->pool);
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

/* A byte offset and the code point offset it stands for. */
typedef struct Mark {
    int64_t byte;
    int64_t cp;
} Mark;

static int64_t mark_cp(const char *text, const Mark *mark, int64_t byte) {
    int64_t cp = mark->cp;
    for (int64_t i = mark->byte; i < byte; i++) {
        cp += !is_cont(text[i]);
    }
    for (int64_t i = byte; i < mark->byte; i++) {
        cp -= !is_cont(text[i]);
    }
    return cp;
}

/* The captures as a flat i64 PsSeq, -1 for a group that did not take part:
the (start, end) byte offsets of every group, which slice the text, then
the same pairs in code points, which start(), end() and span() answer. The
mark moves to the end of the match, so a scan counts each byte once. */
static PsSeq *span_seq(Eng *eng, int groups, Mark *mark) {
    PsSeq *seq = ps_seq_new(8, 0);
    for (int g = 0; g <= groups; g++) {
        ps_seq_push(seq, &eng->cs[g]);
        ps_seq_push(seq, &eng->ce[g]);
    }
    *mark = (Mark){eng->cs[0], mark_cp(eng->text, mark, eng->cs[0])};
    for (int g = 0; g <= groups; g++) {
        int64_t start = eng->cs[g] < 0 ? -1 : mark_cp(eng->text, mark, eng->cs[g]);
        int64_t end = eng->ce[g] < 0 ? -1 : mark_cp(eng->text, mark, eng->ce[g]);
        ps_seq_push(seq, &start);
        ps_seq_push(seq, &end);
    }
    *mark = (Mark){eng->ce[0], mark_cp(eng->text, mark, eng->ce[0])};
    return seq;
}

/* Re-runs the match after *_hit reported one. Layout matches %cls.Match: a
%ps.str text and a spans pointer. */
static void re_make(int64_t pn, char *pat, int64_t tn, char *text, int64_t flags, int anchor,
                    PsMatch *out) {
    Comp comp;
    comp_open(&comp, pn, pat, flags);
    compile_or_raise(&comp);
    Eng eng;
    PsSeq *seq;
    if (re_once(&comp, &eng, text, tn, anchor)) {
        /* A match object keeps its subject alive in CPython. The text field
           is a view, so the record acquires the backing it points into. */
        ps_rt_str_retain(text);
        ps_buf_view(&out->text, text, tn);
        Mark mark = {0, 0};
        seq = span_seq(&eng, comp.groups, &mark);
    } else {
        seq = ps_seq_new(8, 0);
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

static int64_t match_groups(PsMatch *m) { return m->spans == NULL ? 0 : m->spans->len / 4; }

/* The byte pair of group g; the code point pair sits match_groups() pairs
further on. */
static int64_t *match_span(PsMatch *m, int64_t g) {
    if (g < 0 || g >= match_groups(m)) {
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

int64_t ps_match_start(PsMatch *m, int64_t g) { return match_span(m, g)[2 * match_groups(m)]; }

int64_t ps_match_end(PsMatch *m, int64_t g) { return match_span(m, g)[2 * match_groups(m) + 1]; }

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
    Mark mark = {0, 0};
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
        m->spans = span_seq(&eng, comp.groups, &mark);
        ps_seq_push(out, &m);
        if (b > a) {
            pos = b;
        } else if (b == tn) {
            break;
        } else {
            pos = cp_next(text, tn, b);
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
        comp_free_program(&comp);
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
            pos = cp_next(text, tn, b);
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
        comp_free_program(&comp);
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
            pos = cp_next(text, tn, b);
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
            pos = cp_next(text, tn, b);
            ps_grow_add(&g, text + b, pos - b);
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
            pos = cp_next(text, tn, b);
        }
    }
    eng_free(&eng);
    comp_close(&comp);
    return seq;
}

/* CPython escapes the pattern metacharacters and whitespace, nothing else. */
void ps_re_escape(int64_t n, char *p, PsBuf *out) {
    static const char special[] = "()[]{}?*+-|^$\\.&~# \t\n\r\v\f";
    PsGrow g;
    ps_grow_init(&g);
    for (int64_t i = 0; i < n; i++) {
        if (memchr(special, p[i], sizeof special - 1) != NULL) {
            ps_grow_byte(&g, '\\');
        }
        ps_grow_byte(&g, (unsigned char)p[i]);
    }
    ps_grow_finish_str(&g, out);
}
