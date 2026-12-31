/* R16: `%` interpolation and `str.format` — one runtime engine.

   The format text is parsed at runtime so non-literal receivers work
   (`logging.BASIC_FORMAT % row`, `fmt.format(...)`). Arguments arrive as a
   packed PsArg array; for `str.format` the first `nkw` entries hold the
   keyword names (str kind), the next `npos = an - 2*nkw` entries the
   positional arguments and the last `nkw` the keyword values. `style`
   selects the grammar: 0 is percent, 1 is str.format, 2 is percent with a
   mapping operand — `'%(key)s' % d`, where args[0] is the PsMap and stays
   addressable as positional argument 0 as well. */

#include "ps_rt.h"
#include "ps_rc.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    PS_ARG_INT = 1,
    PS_ARG_FLOAT = 2,
    PS_ARG_STR = 3,
    PS_ARG_BOOL = 4,
    PS_ARG_BYTES = 6,
    PS_ARG_MAP = 7,
    PS_ARG_SEQ = 8
};

typedef struct {
    char fill;     /* 0 = unset */
    char align;    /* '<' '>' '=' '^' ; 0 = unset */
    char sign;     /* '+' '-' ' ' ; 0 = unset */
    int alt;       /* '#' */
    int zero;      /* '0' */
    char group;    /* ',' '_' ; 0 = none */
    int64_t width; /* -1 = absent */
    int64_t prec;  /* -1 = absent */
    char type;     /* conversion char; 0 = default */
} Spec;

typedef struct {
    const PsArg *args;
    int64_t an;
    int64_t nkw;
    int64_t npos;
    int64_t at;
    int auto_at;
    int used_auto;
    int used_named;
    int style;
} Ctx;

static void grow_text(PsGrow *g, const char *p) { ps_grow_add(g, p, (int64_t)strlen(p)); }

static void grow_fill(PsGrow *g, char c, int64_t n) {
    while (n-- > 0) {
        ps_grow_byte(g, (unsigned char)c);
    }
}

static void grow_i64(PsGrow *g, int64_t v) {
    char tmp[32];
    int wrote = snprintf(tmp, sizeof tmp, "%lld", (long long)v);
    ps_grow_add(g, tmp, wrote);
}

static void grow_f64(PsGrow *g, double v) {
    PsBuf t;
    ps_f64_str(v, &t);
    ps_grow_add(g, t.data, t.len);
    ps_str_release(t.data);
}

static void grow_bytes_repr(PsGrow *g, const PsBuf *b) {
    PsBuf t;
    ps_repr_bytes(b->len, b->data, &t);
    ps_grow_add(g, t.data, t.len);
}

/* The str repr goes through the shared escape engine (ps_unicode.c), the
   same one repr() and the exception messages use, so all three agree.
   ascii_only is the old `!a` flag: an ASCII-only repr escapes every code
   point above 0x7F, which the shared engine does not track, so the !a
   conversion walks the buffer itself and hands the engine runs below the
   first wide code point. */
static void repr_str_into(PsGrow *g, int64_t n, const char *p, int ascii_only) {
    if (!ascii_only) {
        PsBuf t;
        ps_repr_str(n, p, &t);
        ps_grow_add(g, t.data, t.len);
        ps_str_release(t.data);
        return;
    }
    int64_t start = 0;
    ps_grow_byte(g, '\'');
    for (int64_t i = 0; i < n;) {
        unsigned char c = (unsigned char)p[i];
        if (c < 0x80) {
            i++;
            continue;
        }
        if (i > start) {
            PsBuf piece;
            ps_repr_str(i - start, p + start, &piece);
            ps_grow_add(g, piece.data + 1, piece.len - 2);
            ps_str_release(piece.data);
        }
        int width = ps_utf8_len(c);
        uint32_t cp = c & (uint32_t)(0xFF >> (width + 1));
        for (int k = 1; k < width && i + k < n; k++) {
            cp = (cp << 6) | ((unsigned char)p[i + k] & 0x3F);
        }
        char esc[12];
        int wn = cp < 0x100 ? snprintf(esc, sizeof esc, "\\x%02x", cp)
                            : cp < 0x10000 ? snprintf(esc, sizeof esc, "\\u%04x", cp)
                                           : snprintf(esc, sizeof esc, "\\U%08x", cp);
        ps_grow_add(g, esc, wn);
        i += width;
        start = i;
    }
    if (n > start) {
        PsBuf piece;
        ps_repr_str(n - start, p + start, &piece);
        ps_grow_add(g, piece.data + 1, piece.len - 2);
        ps_str_release(piece.data);
    }
    ps_grow_byte(g, '\'');
}

/* A map PsArg's int slot carries the value kind in the low byte; the
   `ordered` and `defaultdict` type marks ride the two bits above it so a
   whole-map spelling writes `OrderedDict({...})` /
   `defaultdict(<class 'int'>, {...})`. The `%(key)s` value reads mask the
   marks back off. */
#define PS_MAP_ARG_ORDERED 0x100
#define PS_MAP_ARG_DEFAULTDICT 0x200

/* `'%s' % d` prints the mapping repr; keys render by the map's key_kind,
   values by the vkind stashed in the PsArg's int slot. Deleted keys keep
   their dense row (marked dead in the index), so the row of iteration
   position i comes from the order cache, not the raw arrays. */
static void repr_map_braces(PsGrow *g, PsMap *m, int64_t vkind, int ascii_only) {
    char *key = malloc((size_t)m->key_size);
    char *val = malloc((size_t)m->val_size);
    if (key == NULL || val == NULL) {
        abort();
    }
    ps_grow_byte(g, '{');
    for (int64_t i = 0; i < m->len; i++) {
        if (i > 0) {
            grow_text(g, ", ");
        }
        ps_map_key_at(m, i, key);
        ps_map_val_at(m, i, val);
        if (m->key_kind == 1) {
            int64_t k;
            memcpy(&k, key, 8);
            grow_i64(g, k);
        } else {
            PsBuf k;
            memcpy(&k, key, sizeof k);
            repr_str_into(g, k.len, k.data, ascii_only);
        }
        grow_text(g, ": ");
        if (vkind == 1) {
            int64_t v;
            memcpy(&v, val, 8);
            grow_i64(g, v);
        } else if (vkind == 2) {
            double v;
            memcpy(&v, val, 8);
            grow_f64(g, v);
        } else {
            PsBuf v;
            memcpy(&v, val, sizeof v);
            if (vkind == 6) {
                grow_bytes_repr(g, &v);
            } else {
                repr_str_into(g, v.len, v.data, ascii_only);
            }
        }
    }
    ps_grow_byte(g, '}');
    free(key);
    free(val);
}

/* A seq PsArg's int slot carries the element kind like the map's value
   kind. Elements render by kind; a nested container element is a pointer
   the lowering never tags here, so the element kinds stay scalar. */
static void repr_seq_into(PsGrow *g, PsSeq *s, int64_t ekind, int ascii_only) {
    /* The 0x100 bit above the element kind marks the variable-length
       homogeneous tuple (a `.parts` result): the spelling is CPython's
       tuple parens with the one-element trailing comma. */
    int vartuple = (ekind & 0x100) != 0;
    ekind &= 0xff;
    ps_grow_byte(g, vartuple ? '(' : '[');
    for (int64_t i = 0; i < s->len; i++) {
        if (i > 0) {
            grow_text(g, ", ");
        }
        if (ekind == 1) {
            int64_t v;
            ps_seq_get(s, i, &v);
            grow_i64(g, v);
        } else if (ekind == 2) {
            double v;
            ps_seq_get(s, i, &v);
            grow_f64(g, v);
        } else if (ekind == 4) {
            int64_t v = 0;
            ps_seq_get(s, i, &v);
            grow_text(g, v ? "True" : "False");
        } else {
            PsBuf v;
            ps_seq_get(s, i, &v);
            if (ekind == 6) {
                grow_bytes_repr(g, &v);
            } else {
                repr_str_into(g, v.len, v.data, ascii_only);
            }
        }
    }
    if (vartuple && s->len == 1) {
        grow_text(g, ",");
    }
    ps_grow_byte(g, vartuple ? ')' : ']');
}

static void repr_map_into(PsGrow *g, const PsArg *a, int ascii_only) {
    PsMap *m = (PsMap *)a->b.data;
    int64_t vkind = a->i & 0xFF;
    if (a->i & PS_MAP_ARG_ORDERED) {
        if (m->len == 0) {
            grow_text(g, "OrderedDict()");
            return;
        }
        grow_text(g, "OrderedDict(");
        repr_map_braces(g, m, vkind, ascii_only);
        ps_grow_byte(g, ')');
        return;
    }
    if (a->i & PS_MAP_ARG_DEFAULTDICT) {
        const char *name;
        switch (vkind) {
            case 1:
                name = "int";
                break;
            case 2:
                name = "float";
                break;
            case 3:
                name = "str";
                break;
            default:
                ps_raise_cstr(PS_VALUE, "container repr spec is not lowered");
                return;
        }
        grow_text(g, "defaultdict(<class '");
        grow_text(g, name);
        grow_text(g, "'>, ");
        repr_map_braces(g, m, vkind, ascii_only);
        ps_grow_byte(g, ')');
        return;
    }
    repr_map_braces(g, m, vkind, ascii_only);
}

static void arg_as_str(PsGrow *g, const PsArg *a) {
    switch (a->kind) {
        case PS_ARG_INT:
            grow_i64(g, a->i);
            return;
        case PS_ARG_FLOAT:
            grow_f64(g, a->f);
            return;
        case PS_ARG_BOOL:
            grow_text(g, a->i ? "True" : "False");
            return;
        case PS_ARG_STR:
            ps_grow_add(g, a->b.data, a->b.len);
            return;
        case PS_ARG_BYTES:
            grow_bytes_repr(g, &a->b);
            return;
        case PS_ARG_MAP:
            repr_map_into(g, a, 0);
            return;
        case PS_ARG_SEQ:
            repr_seq_into(g, (PsSeq *)a->b.data, a->i, 0);
            return;
        default:
            ps_raise_cstr(PS_VALUE, "format argument kind is not lowered");
    }
}

static void arg_as_repr(PsGrow *g, const PsArg *a, int ascii_only) {
    if (a->kind == PS_ARG_STR) {
        repr_str_into(g, a->b.len, a->b.data, ascii_only);
        return;
    }
    if (a->kind == PS_ARG_MAP) {
        repr_map_into(g, a, ascii_only);
        return;
    }
    if (a->kind == PS_ARG_SEQ) {
        repr_seq_into(g, (PsSeq *)a->b.data, a->i, ascii_only);
        return;
    }
    arg_as_str(g, a);
}

/* Emit body padded per spec. head is the count of leading bytes that stay
   ahead of '=' padding (sign plus base prefix); numeric picks the
   numeric default alignment and '0' semantics. The width is a code-point
   count (S3): the body's own byte length n measures text, so callers that
   pad text pass the code-point count of the body in chars; numeric bodies
   are ASCII and pass n. */
static void emit_padded(PsGrow *g, const char *body, int64_t n, int64_t chars, int64_t head, const Spec *s, int numeric) {
    char fill = s->fill ? s->fill : ' ';
    char align = s->align ? s->align : (numeric ? '>' : '<');
    if (s->zero) {
        fill = '0';
        if (numeric && !s->align) {
            align = '=';
        }
    }
    if (s->width <= chars) {
        ps_grow_add(g, body, n);
        return;
    }
    int64_t pad = s->width - chars;
    if (align == '<') {
        ps_grow_add(g, body, n);
        grow_fill(g, fill, pad);
        return;
    }
    if (align == '^') {
        int64_t left = pad / 2;
        grow_fill(g, fill, left);
        ps_grow_add(g, body, n);
        grow_fill(g, fill, pad - left);
        return;
    }
    if (align == '=') {
        ps_grow_add(g, body, head);
        grow_fill(g, fill, pad);
        ps_grow_add(g, body + head, n - head);
        return;
    }
    grow_fill(g, fill, pad);
    ps_grow_add(g, body, n);
}

static void emit_grouped(PsGrow *g, const char *digits, int64_t n, char sep, int64_t step) {
    for (int64_t i = 0; i < n; i++) {
        if (i > 0 && (n - i) % step == 0) {
            ps_grow_byte(g, (unsigned char)sep);
        }
        ps_grow_byte(g, (unsigned char)digits[i]);
    }
}

static int numeric_zero_equals(const Spec *s) {
    return (s->zero && (s->align == 0 || s->align == '=')) || (s->fill == '0' && s->align == '=');
}

static int64_t zero_padded_digit_count(int64_t digits, int64_t plain_len, int64_t width, int64_t step) {
    /* CPython zero-pads a grouped number before inserting separators. If
       no digit count lands exactly on the width, the first count whose
       grouped spelling reaches the width wins, so the grouped result may
       be one or two bytes wider than the field. */
    int64_t n = digits;
    while (n < width) {
        int64_t separators = n > 0 ? (n - 1) / step : 0;
        if (plain_len + n + separators >= width) {
            break;
        }
        n++;
    }
    return n;
}

/* Render an integer with sign-magnitude semantics (CPython's %-formats show
   the sign for x/o/b too). digits and base come from s->type. */
static void emit_int(PsGrow *g, int64_t v, const Spec *s, int percent) {
    if (!percent && s->prec >= 0) {
        ps_raise_cstr(PS_VALUE, "Precision not allowed in integer format specifier");
    }
    char conv = s->type;
    int base = 10;
    int upper = 0;
    const char *prefix = "";
    if (conv == 'x' || conv == 'X') {
        base = 16;
        upper = conv == 'X';
        prefix = conv == 'X' ? "0X" : "0x";
    } else if (conv == 'o') {
        base = 8;
        prefix = "0o";
    } else if (conv == 'b') {
        base = 2;
        prefix = "0b";
    }
    char raw[96];
    int64_t dn = 0;
    uint64_t mag = v < 0 ? (uint64_t)(-(v + 1)) + 1 : (uint64_t)v;
    static const char lo[] = "0123456789abcdef";
    static const char hi[] = "0123456789ABCDEF";
    const char *digits = upper ? hi : lo;
    do {
        raw[dn++] = digits[mag % (uint64_t)base];
        mag /= (uint64_t)base;
    } while (mag > 0);
    while (percent && s->prec > dn) {
        raw[dn++] = '0';
    }
    for (int64_t i = 0; i < dn / 2; i++) {
        char c = raw[i];
        raw[i] = raw[dn - 1 - i];
        raw[dn - 1 - i] = c;
    }
    PsGrow body;
    ps_grow_init(&body);
    if (v < 0) {
        ps_grow_byte(&body, '-');
    } else if (s->sign == '+' || s->sign == ' ') {
        ps_grow_byte(&body, (unsigned char)s->sign);
    }
    if (s->alt && *prefix) {
        grow_text(&body, prefix);
    }
    int64_t head = body.len;
    if (s->group && !percent) {
        int64_t step = s->group == ',' ? 3 : (base == 10 ? 3 : 4);
        int64_t digit_count = dn;
        char *group_digits = raw;
        if (numeric_zero_equals(s)) {
            digit_count = zero_padded_digit_count(dn, head, s->width, step);
            if (digit_count != dn) {
                group_digits = malloc((size_t)digit_count + 1);
                if (group_digits == NULL) {
                    abort();
                }
                memset(group_digits, '0', (size_t)(digit_count - dn));
                memcpy(group_digits + digit_count - dn, raw, (size_t)dn);
                group_digits[digit_count] = '\0';
            }
        }
        emit_grouped(&body, group_digits, digit_count, s->group, step);
        if (group_digits != raw) {
            free(group_digits);
        }
    } else {
        ps_grow_add(&body, raw, dn);
    }
    emit_padded(g, body.data ? body.data : "", body.len, body.len, head, s, 1);
    free(body.data);
}

/* snprintf renders the number; we add sign/default fill and grouping. */
static void emit_f64(PsGrow *g, double v, const Spec *s, int percent, int fixup) {
    char conv = s->type ? s->type : 'g';
    int is_pct = 0;
    if (conv == '%') {
        conv = 'f';
        v *= 100.0;
        is_pct = 1;
    } else if (conv == 'n') {
        conv = 'g';
        fixup = 0;
    }
    int64_t prec = s->prec;
    int strip_default_sci = 0;
    if (s->type == 0 && prec >= 0 && isfinite(v)) {
        /* CPython's missing float presentation type is repr-like, not
           exactly `%g`: with an explicit precision it switches positive
           exponents to scientific one digit earlier, and precision zero
           behaves as one significant digit. Round once through `%e` to
           learn the exponent after decimal carry, then choose the final
           spelling. */
        int64_t significant = prec == 0 ? 1 : prec;
        int64_t eprec = significant - 1;
        char efmt[32];
        snprintf(efmt, sizeof efmt, "%%.%de", (int)eprec);
        int eneed = snprintf(NULL, 0, efmt, v);
        if (eneed >= 0) {
            char *ebuf = malloc((size_t)eneed + 1);
            if (ebuf == NULL) {
                abort();
            }
            snprintf(ebuf, (size_t)eneed + 1, efmt, v);
            char *epos = strchr(ebuf, 'e');
            if (epos != NULL) {
                long exponent = strtol(epos + 1, NULL, 10);
                if (exponent >= significant - 1 || exponent < -4) {
                    conv = 'e';
                    prec = eprec;
                    strip_default_sci = !s->alt;
                } else {
                    prec = significant;
                }
            }
            free(ebuf);
        }
    }
    char *buf = NULL;
    int need = 0;
    if (s->type == 0 && s->prec < 0) {
        /* No presentation type and no precision is the float's shortest
           round-trip spelling, not `%g` with its fixed six-digit default.
           Width, sign, zero padding and grouping still come from the
           shared padding path below. */
        PsBuf repr;
        ps_f64_str(v, &repr);
        int signed_head = repr.len > 0 && repr.data[0] == '-';
        int extra_sign = !signed_head && (s->sign == '+' || s->sign == ' ');
        need = repr.len + extra_sign;
        buf = malloc((size_t)need + 2);
        if (buf == NULL) {
            abort();
        }
        char *outp = buf;
        if (extra_sign) {
            *outp++ = (char)s->sign;
        }
        memcpy(outp, repr.data, (size_t)repr.len);
        ps_str_release(repr.data);
        buf[need] = '\0';
        if (s->alt && isfinite(v) && strchr(buf, '.') == NULL) {
            /* Alternate form keeps a decimal point even when the shortest
               scientific spelling would omit it (`1e+20` -> `1.e+20`). */
            char *epos = strchr(buf, 'e');
            if (epos != NULL) {
                memmove(epos + 1, epos, strlen(epos) + 1);
                *epos = '.';
                need++;
            }
        }
    } else {
        char fmt[32];
        char *w = fmt;
        *w++ = '%';
        if (s->sign == '+' || s->sign == ' ') {
            *w++ = s->sign;
        }
        if (s->alt) {
            *w++ = '#';
        }
        if (prec >= 0) {
            w += sprintf(w, ".%lld", (long long)prec);
        }
        *w++ = conv;
        *w = '\0';
        need = snprintf(NULL, 0, fmt, v);
        if (need < 0) {
            ps_raise_cstr(PS_VALUE, "float formatting failed");
        }
        buf = malloc((size_t)(need) + 1);
        if (buf == NULL) {
            abort();
        }
        snprintf(buf, (size_t)need + 1, fmt, v);
    }
    if (strip_default_sci) {
        /* The forced scientific spelling still follows general-format
           trailing-zero rules: `1.00e+02` is `1e+02` unless `#` asks for
           the zeros. */
        char *epos = strchr(buf, 'e');
        if (epos != NULL) {
            char *end = epos;
            char *dot = strchr(buf, '.');
            if (dot != NULL && dot < epos) {
                while (end > dot + 1 && end[-1] == '0') {
                    end--;
                }
                if (end == dot + 1) {
                    end = dot;
                }
            }
            if (end < epos) {
                memmove(end, epos, strlen(epos) + 1);
                need = (int64_t)strlen(buf);
            }
        }
    }
    if (fixup && !strchr(buf, '.') && !strchr(buf, 'e') && !strchr(buf, 'E') && !strchr(buf, 'n') &&
        !strchr(buf, 'i')) {
        buf[need++] = '.';
        buf[need++] = '0';
        buf[need] = '\0';
    }
    if (s->group && !percent && numeric_zero_equals(s)) {
        int64_t start = (buf[0] == '-' || buf[0] == '+' || buf[0] == ' ') ? 1 : 0;
        int64_t end = start;
        while (buf[end] >= '0' && buf[end] <= '9') {
            end++;
        }
        int64_t digits = end - start;
        /* Non-finite values have no digit run at all: their zero padding
           is ordinary fill, not a numeric prefix that grouping can split. */
        int64_t digit_count = 0;
        if (digits != 0) {
            digit_count = zero_padded_digit_count(digits, need - digits, s->width, 3);
        }
        if (digit_count != digits) {
            int64_t zeros = digit_count - digits;
            char *padded = malloc((size_t)need + (size_t)zeros + 1);
            if (padded == NULL) {
                abort();
            }
            memcpy(padded, buf, (size_t)start);
            memset(padded + start, '0', (size_t)zeros);
            memcpy(padded + start + zeros, buf + start, (size_t)(need - start));
            padded[need + zeros] = '\0';
            free(buf);
            buf = padded;
            need += zeros;
        }
    }
    PsGrow body;
    ps_grow_init(&body);
    if (s->group && !percent) {
        int64_t start = (buf[0] == '-' || buf[0] == '+' || buf[0] == ' ') ? 1 : 0;
        int64_t end = start;
        while (buf[end] >= '0' && buf[end] <= '9') {
            end++;
        }
        ps_grow_add(&body, buf, start);
        emit_grouped(&body, buf + start, end - start, s->group, 3);
        grow_text(&body, buf + end);
    } else {
        grow_text(&body, buf);
    }
    if (is_pct) {
        ps_grow_byte(&body, '%');
    }
    int64_t head = (body.len > 0 && (body.data[0] == '-' || body.data[0] == '+' || body.data[0] == ' ')) ? 1 : 0;
    emit_padded(g, body.data ? body.data : "", body.len, body.len, head, s, 1);
    free(body.data);
    free(buf);
}

/* str (and bytes through its repr) formatting. The precision cuts code
   points and the width counts code points (S3). */
static void emit_text(PsGrow *g, const char *p, int64_t n, const Spec *s) {
    if (s->prec >= 0 && s->prec < ps_str_nchars_raw(n, p)) {
        n = ps_str_offset_raw(n, p, s->prec);
    }
    emit_padded(g, p, n, ps_str_nchars_raw(n, p), 0, s, 0);
}

static void bad_spec(const char *msg) { ps_raise_cstr(PS_VALUE, msg); }

static void bad_type(char t, const char *what) {
    static char msg[96];
    snprintf(msg, sizeof msg, "Unknown format code '%c' for object of type '%s'", t, what);
    ps_raise_cstr(PS_VALUE, msg);
}

/* ---- `%` grammar --------------------------------------------------- */

static const PsArg *next_pos(Ctx *c) {
    if (c->at >= c->npos) {
        if (c->style == 1) {
            ps_raise_cstr(PS_INDEX, "Replacement index out of range for positional args tuple");
        }
        ps_raise_cstr(PS_VALUE, "not enough arguments for format string");
    }
    const PsArg *a = &c->args[c->nkw + c->at];
    c->at++;
    return a;
}

static int64_t arg_int(const PsArg *a) {
    if (a->kind == PS_ARG_INT || a->kind == PS_ARG_BOOL) {
        return a->i;
    }
    ps_raise_cstr(PS_VALUE, "a real number is required");
}

static double arg_f64(const PsArg *a) {
    if (a->kind == PS_ARG_FLOAT) {
        return a->f;
    }
    if (a->kind == PS_ARG_INT || a->kind == PS_ARG_BOOL) {
        return (double)a->i;
    }
    ps_raise_cstr(PS_VALUE, "a real number is required");
}

static int64_t percent_int(Ctx *c, const char *what) {
    const PsArg *a = next_pos(c);
    if (a->kind != PS_ARG_INT && a->kind != PS_ARG_BOOL) {
        static char msg[80];
        snprintf(msg, sizeof msg, "%%%s wants int", what);
        ps_raise_cstr(PS_VALUE, msg);
    }
    return a->i;
}

static void percent_spec(PsGrow *g, const PsArg *arg, Spec *s, char t, int ascii_repr) {
    if (t == 'd' || t == 'i' || t == 'u' || t == 'x' || t == 'X' || t == 'o') {
        int64_t v;
        if (arg->kind == PS_ARG_FLOAT) {
            if (t == 'x' || t == 'X' || t == 'o') {
                ps_raise_cstr(PS_VALUE, "an integer is required, not float");
            }
            v = (int64_t)arg->f;
        } else {
            v = arg_int(arg);
        }
        emit_int(g, v, s, 1);
        return;
    }
    if (t == 'e' || t == 'E' || t == 'f' || t == 'F' || t == 'g' || t == 'G') {
        emit_f64(g, arg_f64(arg), s, 1, 0);
        return;
    }
    if (t == 'c') {
        int64_t ch = -1;
        const char *text = NULL;
        if (arg->kind == PS_ARG_INT || arg->kind == PS_ARG_BOOL) {
            ch = arg->i;
            /* CPython 3 str semantics: %c takes any scalar code point; the
               0..255 range belonged to the bytes model. */
            if (ch < 0 || ch > 0x10FFFF || (ch >= 0xD800 && ch <= 0xDFFF)) {
                ps_raise_cstr(PS_VALUE, "%c arg not in range(0x110000)");
            }
        } else if ((arg->kind == PS_ARG_STR || arg->kind == PS_ARG_BYTES) &&
                   ps_str_nchars_raw(arg->b.len, arg->b.data) == 1) {
            text = arg->b.data;
        } else {
            ps_raise_cstr(PS_VALUE, "%c requires int or char");
        }
        s->zero = 0;
        if (text != NULL) {
            emit_padded(g, text, arg->b.len, 1, 0, s, 1);
            return;
        }
        if (ch < 0x80) {
            char byte = (char)ch;
            emit_padded(g, &byte, 1, 1, 0, s, 1);
            return;
        }
        PsGrow enc;
        ps_grow_init(&enc);
        int width = ch < 0x800 ? 2 : ch < 0x10000 ? 3 : 4;
        static const unsigned char heads[3] = {0xC0, 0xE0, 0xF0};
        ps_grow_byte(&enc, (unsigned char)(heads[width - 2] | (ch >> (6 * (width - 1)))));
        for (int i = width - 2; i >= 0; i--) {
            ps_grow_byte(&enc, (unsigned char)(0x80 | ((ch >> (6 * i)) & 0x3F)));
        }
        emit_padded(g, enc.data ? enc.data : "", enc.len, 1, 0, s, 1);
        free(enc.data);
        return;
    }
    PsGrow body;
    ps_grow_init(&body);
    if (t == 's') {
        arg_as_str(&body, arg);
    } else if (t == 'r' || t == 'a') {
        arg_as_repr(&body, arg, t == 'a' || ascii_repr);
    } else {
        static char msg[80];
        snprintf(msg, sizeof msg, "unsupported format character '%c'", t);
        ps_raise_cstr(PS_VALUE, msg);
    }
    s->zero = 0;
    int64_t n = body.len;
    /* %s with a precision cuts the text's code points; %r of a str goes
       through the repr path above, whose escapes are ASCII, so the cut
       splits code points for the former and bytes for the latter. */
    if (t == 's' && s->prec >= 0 && s->prec < ps_str_nchars_raw(n, body.data)) {
        n = ps_str_offset_raw(n, body.data, s->prec);
    } else if (t != 's' && s->prec >= 0 && s->prec < n) {
        n = s->prec;
    }
    emit_padded(g, body.data ? body.data : "", n, ps_str_nchars_raw(n, body.data), 0, s, 1);
    free(body.data);
}

/* ---- `str.format` grammar ------------------------------------------ */

static int64_t parse_field_index(const char *name, int64_t nn, int *is_num) {
    if (nn == 0) {
        return 0;
    }
    int64_t v = 0;
    int64_t i = 0;
    while (i < nn && name[i] >= '0' && name[i] <= '9') {
        v = v * 10 + (name[i] - '0');
        i++;
    }
    *is_num = i == nn;
    return v;
}

/* Resolve `digits` | `ident` | that + `[key]` against args. `out` receives
   the PsArg for a plain field; for an item field we render it into the
   caller-provided PsArg `item`. Returns the PsArg to format. */
static const PsArg *resolve_field(Ctx *c, const char *field, int64_t fn, PsArg *item) {
    const char *bracket = memchr(field, '[', (size_t)fn);
    const char *dot = memchr(field, '.', (size_t)fn);
    int64_t nn = fn;
    if (bracket != NULL) {
        nn = bracket - field;
    } else if (dot != NULL) {
        nn = dot - field;
    }
    const PsArg *arg;
    int is_num;
    if (nn == 0) {
        if (c->used_named) {
            ps_raise_cstr(PS_VALUE,
                          "cannot switch from manual field specification to automatic field numbering");
        }
        c->used_auto = 1;
        if (c->auto_at >= c->npos) {
            ps_raise_cstr(PS_INDEX, "Replacement index out of range for positional args tuple");
        }
        arg = &c->args[c->nkw + c->auto_at];
        c->auto_at++;
    } else {
        int64_t idx = parse_field_index(field, nn, &is_num);
        if (is_num) {
            if (c->used_auto) {
                ps_raise_cstr(
                    PS_VALUE,
                    "cannot switch from automatic field numbering to manual field specification");
            }
            c->used_named = 1;
            if (idx >= c->npos) {
                ps_raise_cstr(PS_INDEX, "Replacement index out of range for positional args tuple");
            }
            arg = &c->args[c->nkw + idx];
        } else {
            int64_t i;
            for (i = 0; i < c->nkw; i++) {
                const PsBuf *nm = &c->args[i].b;
                if (nm->len == nn && memcmp(nm->data, field, (size_t)nn) == 0) {
                    break;
                }
            }
            if (i >= c->nkw) {
                ps_raise_cstr(PS_KEY, "keyword argument not found");
            }
            arg = &c->args[c->nkw + c->npos + i];
        }
    }
    if (dot != NULL && (bracket == NULL || dot < bracket)) {
        ps_raise_cstr(PS_VALUE, "format attribute access is not lowered");
    }
    if (bracket != NULL) {
        const char *close = memchr(bracket, ']', (size_t)(field + fn - bracket));
        if (close == NULL || close + 1 != field + fn) {
            ps_raise_cstr(PS_VALUE, "bad format field syntax");
        }
        const char *key = bracket + 1;
        int64_t kn = close - key;
        int key_num;
        int64_t kidx = parse_field_index(key, kn, &key_num);
        item->kind = PS_ARG_STR;
        item->i = 0;
        item->f = 0.0;
        item->b.len = 0;
        item->b.data = &ps_empty_byte;
        if (arg->kind == PS_ARG_STR || arg->kind == PS_ARG_BYTES) {
            if (!key_num || kidx < 0 || kidx >= arg->b.len) {
                ps_raise_cstr(PS_INDEX, "format index out of range");
            }
            item->kind = arg->kind;
            item->b.len = 1;
            item->b.data = arg->b.data + kidx;
        } else if (arg->kind == PS_ARG_MAP) {
            PsMap *m = (PsMap *)arg->b.data;
            if (key_num) {
                if (m->key_kind != 1) {
                    ps_raise_cstr(PS_KEY, "format key not found");
                }
                int64_t kv = kidx;
                int64_t vkind = arg->i & 0xFF;
                if (vkind == 1) {
                    int64_t val;
                    ps_map_get(m, &kv, &val);
                    item->kind = PS_ARG_INT;
                    item->i = val;
                } else if (vkind == 2) {
                    double val;
                    ps_map_get(m, &kv, &val);
                    item->kind = PS_ARG_FLOAT;
                    item->f = val;
                } else {
                    PsBuf val;
                    ps_map_get(m, &kv, &val);
                    item->kind = vkind == 6 ? PS_ARG_BYTES : PS_ARG_STR;
                    item->b = val;
                }
            } else {
                if (m->key_kind != 2) {
                    ps_raise_cstr(PS_KEY, "format key not found");
                }
                PsBuf kv = {kn, (char *)key};
                int64_t vkind = arg->i & 0xFF;
                if (vkind == 1) {
                    int64_t val;
                    ps_map_get(m, &kv, &val);
                    item->kind = PS_ARG_INT;
                    item->i = val;
                } else if (vkind == 2) {
                    double val;
                    ps_map_get(m, &kv, &val);
                    item->kind = PS_ARG_FLOAT;
                    item->f = val;
                } else {
                    PsBuf val;
                    ps_map_get(m, &kv, &val);
                    item->kind = vkind == 6 ? PS_ARG_BYTES : PS_ARG_STR;
                    item->b = val;
                }
            }
        } else {
            ps_raise_cstr(PS_VALUE, "format item access is not lowered for this type");
        }
        return item;
    }
    return arg;
}

/* Nested `{name}` inside a spec: splice the argument's str form in place. */
static void resolve_spec(Ctx *c, const char *spec, int64_t sn, PsGrow *out) {
    for (int64_t i = 0; i < sn; i++) {
        if (spec[i] == '{') {
            const char *close = memchr(spec + i, '}', (size_t)(sn - i));
            if (close == NULL) {
                ps_raise_cstr(PS_VALUE, "expected '}' before end of string");
            }
            int64_t nn = close - spec - i - 1;
            const char *inner = spec + i + 1;
            if (memchr(inner, '{', (size_t)nn) || memchr(inner, ':', (size_t)nn) ||
                memchr(inner, '!', (size_t)nn)) {
                ps_raise_cstr(PS_VALUE, "Max string recursion exceeded");
            }
            PsArg item;
            const PsArg *arg = resolve_field(c, inner, nn, &item);
            arg_as_str(out, arg);
            i += nn + 1;
        } else if (spec[i] == '}') {
            ps_raise_cstr(PS_VALUE, "Single '}' encountered in format string");
        } else {
            ps_grow_byte(out, (unsigned char)spec[i]);
        }
    }
}

static void parse_dot_spec(const char *spec, int64_t sn, Spec *s) {
    int64_t i = 0;
    s->fill = 0;
    s->align = 0;
    s->sign = 0;
    s->alt = 0;
    s->zero = 0;
    s->group = 0;
    s->width = -1;
    s->prec = -1;
    s->type = 0;
    if (sn >= 2 && strchr("<>=^", spec[1]) != NULL) {
        if (spec[0] == '{' || spec[0] == '}') {
            bad_spec("Invalid format specifier");
        }
        s->fill = spec[0];
        s->align = spec[1];
        i = 2;
    } else if (sn >= 1 && strchr("<>=^", spec[0]) != NULL) {
        s->align = spec[0];
        i = 1;
    }
    if (i < sn && (spec[i] == '+' || spec[i] == '-' || spec[i] == ' ')) {
        s->sign = spec[i++];
    }
    if (i < sn && spec[i] == '#') {
        s->alt = 1;
        i++;
    }
    if (i < sn && spec[i] == '0') {
        s->zero = 1;
        i++;
    }
    while (i < sn && spec[i] >= '0' && spec[i] <= '9') {
        if (s->width < 0) {
            s->width = 0;
        }
        s->width = s->width * 10 + (spec[i] - '0');
        i++;
    }
    if (i < sn && (spec[i] == ',' || spec[i] == '_')) {
        s->group = spec[i++];
    }
    if (i < sn && spec[i] == '.') {
        i++;
        if (i >= sn || spec[i] < '0' || spec[i] > '9') {
            bad_spec("Format specifier missing precision");
        }
        s->prec = 0;
        while (i < sn && spec[i] >= '0' && spec[i] <= '9') {
            s->prec = s->prec * 10 + (spec[i] - '0');
            i++;
        }
    }
    if (i < sn) {
        if (i + 1 < sn) {
            bad_spec("Invalid format specifier");
        }
        s->type = spec[i];
    }
}

static void apply_dot(PsGrow *g, const PsArg *arg, const Spec *s) {
    int kind = arg->kind;
    char t = s->type;
    if (kind == PS_ARG_STR || kind == PS_ARG_BYTES) {
        if (kind == PS_ARG_BYTES) {
            if (t || s->align || s->fill || s->sign || s->width >= 0 || s->prec >= 0 || s->group ||
                s->alt || s->zero) {
                ps_raise_cstr(PS_VALUE, "unsupported format string passed to bytes.__format__");
            }
            PsGrow body;
            ps_grow_init(&body);
            grow_bytes_repr(&body, &arg->b);
            ps_grow_add(g, body.data, body.len);
            free(body.data);
            return;
        }
        if (t && t != 's') {
            bad_type(t, "str");
        }
        if (s->align == '=') {
            bad_spec("'=' alignment not allowed in string format specifier");
        }
        if (s->sign == ' ') {
            bad_spec("Space not allowed in string format specifier");
        }
        if (s->sign) {
            bad_spec("Sign not allowed in string format specifier");
        }
        if (s->alt) {
            bad_spec("Alternate form (#) not allowed in string format specifier");
        }
        if (s->group == ',') {
            bad_spec("Cannot specify ',' with 's'.");
        }
        if (s->group == '_') {
            bad_spec("Cannot specify '_' with 's'.");
        }
        emit_text(g, arg->b.data, arg->b.len, s);
        return;
    }
    if (kind == PS_ARG_MAP) {
        if (t || s->align || s->fill || s->sign || s->width >= 0 || s->prec >= 0 || s->group || s->alt ||
            s->zero) {
            ps_raise_cstr(PS_VALUE, "unsupported format string passed to dict.__format__");
        }
        repr_map_into(g, arg, 0);
        return;
    }
    if (kind == PS_ARG_BOOL && t == 0 && s->width < 0 && s->prec < 0 && s->align == 0 && s->fill == 0 &&
        !s->sign && !s->alt && !s->group && !s->zero) {
        grow_text(g, arg->i ? "True" : "False");
        return;
    }
    if (kind == PS_ARG_INT || kind == PS_ARG_BOOL) {
        if (t == 's') {
            bad_type(t, "int");
        }
        if (t && !strchr("bcdoxXneEfFgG%", (int)t)) {
            bad_type(t, "int");
        }
        if (s->prec >= 0 && strchr("eEfFgG%", (int)t) == NULL) {
            bad_spec("Precision not allowed in integer format specifier");
        }
        if (s->group == ',' && t && strchr("xXob", (int)t) != NULL) {
            bad_spec("Cannot specify ',' with 'x'.");
        }
        if (t == 'c') {
            int64_t ch = arg->i;
            /* CPython 3 str semantics: %c takes any scalar code point; the
               0..255 range belonged to the bytes model. */
            if (ch < 0 || ch > 0x10FFFF || (ch >= 0xD800 && ch <= 0xDFFF)) {
                ps_raise_cstr(PS_VALUE, "%c arg not in range(0x110000)");
            }
            if (ch < 0x80) {
                char byte = (char)ch;
                emit_padded(g, &byte, 1, 1, 0, s, 1);
                return;
            }
            PsGrow enc;
            ps_grow_init(&enc);
            int width = ch < 0x800 ? 2 : ch < 0x10000 ? 3 : 4;
            static const unsigned char heads[3] = {0xC0, 0xE0, 0xF0};
            ps_grow_byte(&enc, (unsigned char)(heads[width - 2] | (ch >> (6 * (width - 1)))));
            for (int i = width - 2; i >= 0; i--) {
                ps_grow_byte(&enc, (unsigned char)(0x80 | ((ch >> (6 * i)) & 0x3F)));
            }
            emit_padded(g, enc.data ? enc.data : "", enc.len, 1, 0, s, 1);
            free(enc.data);
            return;
        }
        if (t && strchr("eEfFgG%", (int)t) != NULL) {
            emit_f64(g, (double)arg->i, s, 0, 0);
            return;
        }
        emit_int(g, arg->i, s, 0);
        return;
    }
    if (kind == PS_ARG_FLOAT) {
        if (t == 's') {
            bad_type(t, "float");
        }
        if (t && !strchr("eEfFgG%n", (int)t)) {
            bad_type(t, "float");
        }
        emit_f64(g, arg->f, s, 0, t == 0);
        return;
    }
    ps_raise_cstr(PS_VALUE, "format argument kind is not lowered");
}

static void emit_dot_field(PsGrow *g, Ctx *c, const char *field, int64_t fn) {
    int64_t cut = fn;
    for (int64_t i = 0; i < fn; i++) {
        if (field[i] == '!' || field[i] == ':') {
            cut = i;
            break;
        }
    }
    PsArg item;
    const PsArg *arg = resolve_field(c, field, cut, &item);
    char conv = 0;
    int64_t i = cut;
    if (i < fn && field[i] == '!') {
        if (i + 1 >= fn || strchr("sra", field[i + 1]) == NULL) {
            ps_raise_cstr(PS_VALUE, "Unknown conversion specifier");
        }
        conv = field[i + 1];
        i += 2;
    }
    const char *spec = NULL;
    int64_t sn = 0;
    if (i < fn && field[i] == ':') {
        spec = field + i + 1;
        sn = fn - i - 1;
    } else if (i < fn) {
        ps_raise_cstr(PS_VALUE, "bad format field syntax");
    }
    PsGrow resolved;
    ps_grow_init(&resolved);
    if (spec != NULL) {
        resolve_spec(c, spec, sn, &resolved);
        spec = resolved.data;
        sn = resolved.len;
    }
    Spec s;
    parse_dot_spec(spec ? spec : "", sn, &s);
    free(resolved.data);
    if (conv) {
        PsGrow body;
        ps_grow_init(&body);
        if (conv == 's') {
            arg_as_str(&body, arg);
        } else {
            arg_as_repr(&body, arg, conv == 'a');
        }
        PsArg tmp = *arg;
        tmp.kind = PS_ARG_STR;
        tmp.b.len = body.len;
        tmp.b.data = body.data ? body.data : &ps_empty_byte;
        apply_dot(g, &tmp, &s);
        free(body.data);
        return;
    }
    apply_dot(g, arg, &s);
}

/* ---- container repr (print of a list, set or dict) -------------------

   `ps_seq_repr`/`ps_map_repr` back the lowered `print(container)` calls.
   The element type rides as a recursive spec string
   (`pyscriptc.reprspec.type_spec`): a PsSeq cell is only a byte size, so
   the spelling is the only place the shape is known. Scalars are `i`
   int, `f` float, `s` str, `b` bool, `y` bytes; `l`/`t` prefix a
   list/set element spec, `d` + key char + value spec a dict element
   spec. A malformed spec raises rather than reading past its length. */

static void repr_spec_cell(PsGrow *g, const char *cell, const char *sp, int64_t sn);
static void repr_map_spec(PsGrow *g, PsMap *m, const char *sp, int64_t sn);

/* A dict cell spec: `d` + key char + value spec, optionally wrapped as
   `o` (OrderedDict) or `D` + factory char (defaultdict). The wrappers
   spell CPython 3.14's reprs: `OrderedDict()` / `OrderedDict({...})`
   and `defaultdict(<class 'list'>, {...})`. */
static void repr_dict_cell(PsGrow *g, PsMap *m, const char *sp, int64_t sn) {
    if (sn >= 1 && sp[0] == 'o') {
        if (m->len == 0) {
            grow_text(g, "OrderedDict()");
            return;
        }
        grow_text(g, "OrderedDict(");
        repr_dict_cell(g, m, sp + 1, sn - 1);
        ps_grow_byte(g, ')');
        return;
    }
    if (sn >= 2 && sp[0] == 'D') {
        const char *name;
        switch (sp[1]) {
            case 'l':
                name = "list";
                break;
            case 't':
                name = "set";
                break;
            case 'd':
                name = "dict";
                break;
            case 'i':
                name = "int";
                break;
            case 'f':
                name = "float";
                break;
            case 's':
                name = "str";
                break;
            default:
                ps_raise_cstr(PS_VALUE, "container repr spec is not lowered");
                return;
        }
        grow_text(g, "defaultdict(<class '");
        grow_text(g, name);
        grow_text(g, "'>, ");
        repr_dict_cell(g, m, sp + 2, sn - 2);
        ps_grow_byte(g, ')');
        return;
    }
    if (sn < 3 || sp[0] != 'd' || (sp[1] != 'i' && sp[1] != 's')) {
        ps_raise_cstr(PS_VALUE, "container repr spec is not lowered");
    }
    repr_map_spec(g, m, sp + 2, sn - 2);
}

static void repr_seq_spec(PsGrow *g, PsSeq *s, const char *sp, int64_t sn, int64_t is_set) {
    char open;
    char close;
    if (is_set == 1 && s->len == 0) {
        /* CPython spells the empty set `set()`, never `{}` (that is a dict). */
        grow_text(g, "set()");
        return;
    }
    /* is_set 2 spells the variable-length homogeneous tuple (a `.parts`
       result): parens like CPython's tuple, and the one-element shape
       carries the trailing comma. */
    open = is_set == 2 ? '(' : (is_set != 0 ? '{' : '[');
    close = is_set == 2 ? ')' : (is_set != 0 ? '}' : ']');
    ps_grow_byte(g, open);
    for (int64_t i = 0; i < s->len; i++) {
        char *cell;
        if (i > 0) {
            grow_text(g, ", ");
        }
        cell = (char *)s->data + (size_t)i * (size_t)s->elem;
        repr_spec_cell(g, cell, sp, sn);
    }
    if (is_set == 2 && s->len == 1) {
        grow_text(g, ",");
    }
    ps_grow_byte(g, close);
}

static void repr_map_spec(PsGrow *g, PsMap *m, const char *sp, int64_t sn) {
    char *key = malloc((size_t)m->key_size);
    char *val = malloc((size_t)m->val_size);
    if (key == NULL || val == NULL) {
        abort();
    }
    ps_grow_byte(g, '{');
    for (int64_t i = 0; i < m->len; i++) {
        if (i > 0) {
            grow_text(g, ", ");
        }
        ps_map_key_at(m, i, key);
        ps_map_val_at(m, i, val);
        if (m->key_kind == 1) {
            int64_t k;
            memcpy(&k, key, 8);
            grow_i64(g, k);
        } else {
            PsBuf k;
            memcpy(&k, key, sizeof k);
            repr_str_into(g, k.len, k.data, 0);
        }
        grow_text(g, ": ");
        repr_spec_cell(g, val, sp, sn);
    }
    ps_grow_byte(g, '}');
    free(key);
    free(val);
}

static void repr_spec_cell(PsGrow *g, const char *cell, const char *sp, int64_t sn) {
    char c;
    if (sn <= 0) {
        ps_raise_cstr(PS_VALUE, "container repr spec is not lowered");
    }
    c = sp[0];
    switch (c) {
        case 'i': {
            int64_t v;
            memcpy(&v, cell, 8);
            grow_i64(g, v);
            return;
        }
        case 'f': {
            double v;
            memcpy(&v, cell, 8);
            grow_f64(g, v);
            return;
        }
        case 's': {
            PsBuf b;
            memcpy(&b, cell, sizeof b);
            repr_str_into(g, b.len, b.data, 0);
            return;
        }
        case 'b':
            grow_text(g, *(const char *)cell ? "True" : "False");
            return;
        case 'y': {
            PsBuf b;
            memcpy(&b, cell, sizeof b);
            grow_bytes_repr(g, &b);
            return;
        }
        case 'l':
        case 't':
        case 'p': {
            PsSeq *sub;
            memcpy(&sub, cell, sizeof sub);
            repr_seq_spec(g, sub, sp + 1, sn - 1, c == 't' ? 1 : (c == 'p' ? 2 : 0));
            return;
        }
        case 'd':
        case 'o':
        case 'D': {
            PsMap *sub;
            memcpy(&sub, cell, sizeof sub);
            repr_dict_cell(g, sub, sp, sn);
            return;
        }
        case 'u': {
            /* 'u' + count byte + per-field (len byte + spec): a synthetic
               tuple_N class cell, a pointer to the %cls struct. Each
               field sits at the offset LLVM's struct layout gives it:
               fields pack in order at their ABI alignment, so the spec
               kinds alone determine size and align (i64/double/ptr 8,
               %ps.buf 16, i1 1). */
            int64_t nf;
            int64_t off;
            int64_t i;
            const char *fp;
            int64_t rem;
            int64_t *offs;
            const char **fsps;
            int64_t *fsns;
            char *base;
            if (sn < 2) {
                ps_raise_cstr(PS_VALUE, "container repr spec is not lowered");
            }
            nf = (unsigned char)sp[1];
            offs = malloc((size_t)nf * sizeof(int64_t));
            fsps = malloc((size_t)nf * sizeof(const char *));
            fsns = malloc((size_t)nf * sizeof(int64_t));
            if (offs == NULL || fsps == NULL || fsns == NULL) {
                abort();
            }
            fp = sp + 2;
            rem = sn - 2;
            /* The rc word heads every class record (slice (a) of the
               step-3 layout program): fields pack from offset 8, and 8 is
               aligned to every field alignment the spec kinds carry, so
               the rest of the layout arithmetic is unchanged. */
            off = 8;
            for (i = 0; i < nf; i++) {
                int64_t flen;
                int64_t size;
                int64_t align;
                if (rem < 1) {
                    free(offs);
                    free(fsps);
                    free(fsns);
                    ps_raise_cstr(PS_VALUE, "container repr spec is not lowered");
                }
                flen = (unsigned char)*fp;
                fp++;
                rem--;
                if (flen < 1 || flen > rem) {
                    free(offs);
                    free(fsps);
                    free(fsns);
                    ps_raise_cstr(PS_VALUE, "container repr spec is not lowered");
                }
                switch (fp[0]) {
                    case 'i':
                    case 'f':
                    case 'l':
                    case 't':
                    case 'p':
                    case 'd':
                    case 'o':
                    case 'D':
                    case 'u':
                        size = 8;
                        align = 8;
                        break;
                    case 's':
                    case 'y':
                        size = 16;
                        align = 8;
                        break;
                    case 'b':
                        size = 1;
                        align = 1;
                        break;
                    default:
                        free(offs);
                        free(fsps);
                        free(fsns);
                        ps_raise_cstr(PS_VALUE, "container repr spec is not lowered");
                }
                off = (off + align - 1) / align * align;
                offs[i] = off;
                fsps[i] = fp;
                fsns[i] = flen;
                off += size;
                fp += flen;
                rem -= flen;
            }
            memcpy(&base, cell, sizeof base);
            ps_grow_byte(g, '(');
            for (i = 0; i < nf; i++) {
                if (i > 0) {
                    grow_text(g, ", ");
                }
                repr_spec_cell(g, base + offs[i], fsps[i], fsns[i]);
            }
            if (nf == 1) {
                grow_text(g, ",");
            }
            ps_grow_byte(g, ')');
            free(offs);
            free(fsps);
            free(fsns);
            return;
        }
        default:
            ps_raise_cstr(PS_VALUE, "container repr spec is not lowered");
    }
}

void ps_seq_repr(PsSeq *s, int64_t sn, const char *sp, int64_t is_set, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    repr_seq_spec(&g, s, sp, sn, is_set);
    ps_grow_finish_str(&g, out);
}

void ps_map_repr(PsMap *m, int64_t sn, const char *sp, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    repr_dict_cell(&g, m, sp, sn);
    ps_grow_finish_str(&g, out);
}

/* ---- entry point ---------------------------------------------------- */

void ps_str_format(int64_t fn, const char *f, const PsArg *args, int64_t an, int64_t nkw, int64_t style,
                   PsBuf *out) {
    Ctx c = {args, an, nkw, an - 2 * nkw, 0, 0, 0, 0, (int)style};
    PsGrow g;
    ps_grow_init(&g);
    int64_t i = 0;
    if (style == 1) {
        while (i < fn) {
            char ch = f[i];
            if (ch == '{') {
                if (i + 1 < fn && f[i + 1] == '{') {
                    ps_grow_byte(&g, '{');
                    i += 2;
                    continue;
                }
                int64_t j = i + 1;
                int depth = 1;
                while (j < fn) {
                    if (f[j] == '{') {
                        depth++;
                    } else if (f[j] == '}') {
                        depth--;
                        if (depth == 0) {
                            break;
                        }
                    }
                    j++;
                }
                if (depth > 0) {
                    ps_raise_cstr(PS_VALUE, "expected '}' before end of string");
                }
                emit_dot_field(&g, &c, f + i + 1, j - i - 1);
                i = j + 1;
            } else if (ch == '}') {
                if (i + 1 < fn && f[i + 1] == '}') {
                    ps_grow_byte(&g, '}');
                    i += 2;
                } else {
                    ps_raise_cstr(PS_VALUE, "Single '}' encountered in format string");
                }
            } else {
                ps_grow_byte(&g, (unsigned char)ch);
                i++;
            }
        }
        ps_grow_finish_str(&g, out);
        return;
    }
    while (i < fn) {
        if (f[i] != '%') {
            ps_grow_byte(&g, (unsigned char)f[i]);
            i++;
            continue;
        }
        i++;
        if (i >= fn) {
            ps_raise_cstr(PS_VALUE, "incomplete format");
        }
        if (f[i] == '%') {
            ps_grow_byte(&g, '%');
            i++;
            continue;
        }
        const char *key = NULL;
        int64_t kn = 0;
        if (f[i] == '(') {
            const char *close = memchr(f + i, ')', (size_t)(fn - i));
            if (close == NULL) {
                ps_raise_cstr(PS_VALUE, "incomplete format key");
            }
            key = f + i + 1;
            kn = close - key;
            i = (close - f) + 1;
        }
        Spec s;
        s.fill = 0;
        s.align = 0;
        s.sign = 0;
        s.alt = 0;
        s.zero = 0;
        s.group = 0;
        s.width = -1;
        s.prec = -1;
        s.type = 0;
        while (i < fn && strchr("-+ #0", f[i]) != NULL) {
            if (f[i] == '-') {
                s.align = '<';
            } else if (f[i] == '+') {
                s.sign = '+';
            } else if (f[i] == ' ') {
                s.sign = ' ';
            } else if (f[i] == '#') {
                s.alt = 1;
            } else {
                s.zero = 1;
            }
            i++;
        }
        if (i < fn && f[i] == '*') {
            i++;
            int64_t w = percent_int(&c, "width");
            if (w < 0) {
                s.align = '<';
                w = -w;
            }
            s.width = w;
        } else {
            int64_t w = -1;
            while (i < fn && f[i] >= '0' && f[i] <= '9') {
                if (w < 0) {
                    w = 0;
                }
                w = w * 10 + (f[i] - '0');
                i++;
            }
            s.width = w;
        }
        if (i < fn && f[i] == '.') {
            i++;
            if (i < fn && f[i] == '*') {
                i++;
                int64_t p = percent_int(&c, "precision");
                s.prec = p < 0 ? -1 : p;
            } else {
                s.prec = 0;
                while (i < fn && f[i] >= '0' && f[i] <= '9') {
                    s.prec = s.prec * 10 + (f[i] - '0');
                    i++;
                }
            }
        }
        while (i < fn && (f[i] == 'h' || f[i] == 'l' || f[i] == 'L')) {
            i++;
        }
        if (i >= fn) {
            ps_raise_cstr(PS_VALUE, "incomplete format");
        }
        char t = f[i++];
        s.type = t;
        const PsArg *arg;
        PsArg val;
        if (key != NULL) {
            if (style != 2 || an < 1 || args[0].kind != PS_ARG_MAP) {
                ps_raise_cstr(PS_VALUE, "format requires a mapping");
            }
            PsMap *m = (PsMap *)args[0].b.data;
            if (m->key_kind != 2) {
                ps_raise_cstr(PS_KEY, "format key not found");
            }
            PsBuf kv = {kn, (char *)key};
            int64_t vkind = args[0].i & 0xFF;
            if (vkind == 1) {
                int64_t v;
                ps_map_get(m, &kv, &v);
                val.kind = PS_ARG_INT;
                val.i = v;
            } else if (vkind == 2) {
                double v;
                ps_map_get(m, &kv, &v);
                val.kind = PS_ARG_FLOAT;
                val.f = v;
            } else {
                PsBuf v;
                ps_map_get(m, &kv, &v);
                val.kind = vkind == 6 ? PS_ARG_BYTES : PS_ARG_STR;
                val.b = v;
            }
            arg = &val;
            /* `%(k)` also exhausts the bare dict as positional arg 0, so a
               following plain spec sees "not enough arguments". */
            if (c.at == 0) {
                c.at = 1;
            }
        } else {
            arg = next_pos(&c);
        }
        percent_spec(&g, arg, &s, t, 0);
    }
    if (c.at < c.npos && !(style == 2 && c.at == 0)) {
        ps_raise_cstr(PS_VALUE, "not all arguments converted during string formatting");
    }
    ps_grow_finish_str(&g, out);
}
