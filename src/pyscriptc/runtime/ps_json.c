/* json.loads / json.dumps for int, bool, str, float, Optional, list, and
dict[str, ...]. An Optional[T] value is a heap cell { i1 tag, pad, T val }
matching the opt_* class layout; `null` writes a zeroed cell (tag unset).
Object key order follows insertion. */

#include "ps_rt.h"
#include "ps_rc.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct PsJson {
    const char *p;
    int64_t n;
    int64_t i;
    const PsType *types;
} PsJson;

static void ps_json_fail(const char *msg) {
    /* JSONDecodeError semantics (issue #1246): the class the json module
       registered matches `except json.JSONDecodeError` through the
       ValueError chain; a script without the import still catches the same
       raise as ValueError. */
    int32_t code = ps_exc_code_by_name("JSONDecodeError");
    if (code == 0) {
        code = PS_VALUE;
    }
    ps_raise_cstr(code, msg);
}

/* CPython's decoder reports the failure as `message: line L column C
   (char P)` with the line, column and absolute position counted in code
   points, not bytes: a multibyte character before the failure moves the
   byte offset without moving the count. */
static void ps_json_fail_at(PsJson *j, const char *msg, int64_t pos) {
    int64_t line = 1;
    int64_t col = 1;
    int64_t chars = 0;
    int64_t i = 0;
    while (i < pos && i < j->n) {
        unsigned char c = (unsigned char)j->p[i];
        int64_t adv = 1;
        if (c >= 0xC0 && c < 0xE0) {
            adv = 2;
        } else if (c >= 0xE0 && c < 0xF0) {
            adv = 3;
        } else if (c >= 0xF0) {
            adv = 4;
        }
        if (c == '\n') {
            line++;
            col = 1;
        } else {
            col++;
        }
        chars++;
        i += adv;
    }
    char buf[192];
    snprintf(buf, sizeof buf, "%s: line %lld column %lld (char %lld)", msg, (long long)line, (long long)col, (long long)chars);
    ps_json_fail(buf);
}

static void ps_skip(PsJson *j) {
    while (j->i < j->n) {
        char c = j->p[j->i];
        if (c != ' ' && c != '\t' && c != '\n' && c != '\r') {
            break;
        }
        j->i++;
    }
}

static int ps_peek(PsJson *j) {
    ps_skip(j);
    if (j->i >= j->n) {
        return -1;
    }
    return (unsigned char)j->p[j->i];
}

static int ps_hex_digit(char c) {
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10;
    }
    return -1;
}

static void ps_parse_string(PsJson *j, PsBuf *out) {
    /* The cursor sits on the opening quote; CPython pins an unterminated
       string at that quote, an invalid escape at its backslash and a bad
       unicode escape one past it. */
    int64_t quote = j->i;
    j->i++;
    /* Fast path: scan ahead for the first quote, backslash or control byte.
       A closing quote with no escape or control byte before it copies the
       span in one memcpy instead of a grow-byte walk per character. */
    int64_t scan = j->i;
    while (scan < j->n) {
        unsigned char c = (unsigned char)j->p[scan];
        if (c == '"' || c == '\\' || c < 0x20) {
            break;
        }
        scan++;
    }
    if (scan < j->n && j->p[scan] == '"') {
        int64_t len = scan - j->i;
        /* The copy escapes as the parsed string value: backing-object
           memory, since the consumers release it through ps_str_release. */
        char *copy = ps_str_backing(len);
        if (len > 0) {
            memcpy(copy, j->p + j->i, (size_t)len);
        }
        out->len = len;
        out->data = copy;
        j->i = scan + 1;
        return;
    }
    PsGrow g;
    ps_grow_init(&g);
    while (j->i < j->n) {
        unsigned char c = (unsigned char)j->p[j->i++];
        if (c == '"') {
            ps_grow_finish_str(&g, out);
            return;
        }
        if (c == '\\') {
            int64_t bs = j->i - 1;
            if (j->i >= j->n) {
                free(g.data);
                ps_json_fail_at(j, "Unterminated string starting at", quote);
            }
            char e = j->p[j->i++];
            if (e == '"' || e == '\\' || e == '/') {
                ps_grow_byte(&g, (unsigned char)e);
            } else if (e == 'b') {
                ps_grow_byte(&g, '\b');
            } else if (e == 'f') {
                ps_grow_byte(&g, '\f');
            } else if (e == 'n') {
                ps_grow_byte(&g, '\n');
            } else if (e == 'r') {
                ps_grow_byte(&g, '\r');
            } else if (e == 't') {
                ps_grow_byte(&g, '\t');
            } else if (e == 'u') {
                int cp = 0;
                for (int k = 0; k < 4; k++) {
                    if (j->i >= j->n) {
                        free(g.data);
                        ps_json_fail_at(j, "Invalid \\uXXXX escape", bs + 1);
                    }
                    int d = ps_hex_digit(j->p[j->i++]);
                    if (d < 0) {
                        free(g.data);
                        ps_json_fail_at(j, "Invalid \\uXXXX escape", bs + 1);
                    }
                    cp = (cp << 4) | d;
                }
                /* A surrogate pair above the BMP assembles into one code
                   point (CPython reads both forms); a lone surrogate has
                   no UTF-8 form and raises. */
                if (cp >= 0xD800 && cp <= 0xDBFF && j->i + 1 < j->n && j->p[j->i] == '\\' && j->p[j->i + 1] == 'u') {
                    int64_t save = j->i;
                    j->i += 2;
                    int lo = 0;
                    for (int k = 0; k < 4; k++) {
                        if (j->i >= j->n) {
                            free(g.data);
                            ps_json_fail_at(j, "Invalid \\uXXXX escape", bs + 1);
                        }
                        int d = ps_hex_digit(j->p[j->i++]);
                        if (d < 0) {
                            free(g.data);
                            ps_json_fail_at(j, "Invalid \\uXXXX escape", bs + 1);
                        }
                        lo = (lo << 4) | d;
                    }
                    if (lo >= 0xDC00 && lo <= 0xDFFF) {
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                    } else {
                        free(g.data);
                        ps_json_fail("lone surrogate in JSON string");
                    }
                } else if (cp >= 0xD800 && cp <= 0xDFFF) {
                    free(g.data);
                    ps_json_fail("lone surrogate in JSON string");
                }
                /* The code point goes out as the UTF-8 the str model
                   stores; the ASCII case is the one byte it always was. */
                if (cp < 0x80) {
                    ps_grow_byte(&g, (unsigned char)cp);
                } else if (cp < 0x800) {
                    ps_grow_byte(&g, (unsigned char)(0xC0 | (cp >> 6)));
                    ps_grow_byte(&g, (unsigned char)(0x80 | (cp & 0x3F)));
                } else if (cp < 0x10000) {
                    ps_grow_byte(&g, (unsigned char)(0xE0 | (cp >> 12)));
                    ps_grow_byte(&g, (unsigned char)(0x80 | ((cp >> 6) & 0x3F)));
                    ps_grow_byte(&g, (unsigned char)(0x80 | (cp & 0x3F)));
                } else {
                    ps_grow_byte(&g, (unsigned char)(0xF0 | (cp >> 18)));
                    ps_grow_byte(&g, (unsigned char)(0x80 | ((cp >> 12) & 0x3F)));
                    ps_grow_byte(&g, (unsigned char)(0x80 | ((cp >> 6) & 0x3F)));
                    ps_grow_byte(&g, (unsigned char)(0x80 | (cp & 0x3F)));
                }
            } else {
                free(g.data);
                ps_json_fail_at(j, "Invalid \\escape", bs);
            }
            continue;
        }
        if (c < 0x20) {
            free(g.data);
            ps_json_fail_at(j, "Invalid control character at", j->i - 1);
        }
        /* Raw UTF-8 reads as the bytes it already is: the str model stores
           code points as UTF-8 (the lone-surrogate and overlong shapes a
           document cannot carry are refused by the same scan, because the
           lead byte and its continuations are checked when the string is
           re-read). */
        ps_grow_byte(&g, c);
    }
    free(g.data);
    ps_json_fail_at(j, "Unterminated string starting at", quote);
}

/* Scans the valid prefix of a JSON number the way CPython's scanner regex
   does and leaves the cursor past it: a leading zero ends the integer part
   (the next digit is the following token's problem, so `[01]` fails as a
   missing comma, not a number error), and a fraction or exponent without
   its digits simply does not form, so `[1e]` stops at the `e`. Returns the
   token start and whether it carried a fraction or exponent. */
static int64_t ps_scan_number(PsJson *j, int *is_float) {
    int64_t start = j->i;
    int64_t cur = j->i;
    if (cur < j->n && j->p[cur] == '-') {
        cur++;
    }
    if (cur >= j->n || j->p[cur] < '0' || j->p[cur] > '9') {
        ps_json_fail_at(j, "Expecting value", start);
    }
    if (j->p[cur] == '0') {
        cur++;
    } else {
        while (cur < j->n && j->p[cur] >= '0' && j->p[cur] <= '9') {
            cur++;
        }
    }
    *is_float = 0;
    if (cur < j->n && j->p[cur] == '.' && cur + 1 < j->n && j->p[cur + 1] >= '0' && j->p[cur + 1] <= '9') {
        *is_float = 1;
        cur += 2;
        while (cur < j->n && j->p[cur] >= '0' && j->p[cur] <= '9') {
            cur++;
        }
    }
    if (cur < j->n && (j->p[cur] == 'e' || j->p[cur] == 'E')) {
        int64_t probe = cur + 1;
        if (probe < j->n && (j->p[probe] == '+' || j->p[probe] == '-')) {
            probe++;
        }
        if (probe < j->n && j->p[probe] >= '0' && j->p[probe] <= '9') {
            *is_float = 1;
            cur = probe + 1;
            while (cur < j->n && j->p[cur] >= '0' && j->p[cur] <= '9') {
                cur++;
            }
        }
    }
    j->i = cur;
    return start;
}

static void ps_parse_int(PsJson *j, int64_t *out) {
    int is_float = 0;
    int64_t start = ps_scan_number(j, &is_float);
    if (is_float) {
        ps_json_fail("JSON value does not match the annotation");
    }
    int neg = 0;
    if (j->p[start] == '-') {
        neg = 1;
        start++;
    }
    uint64_t mag = 0;
    while (start < j->i) {
        int digit = j->p[start] - '0';
        if (mag > (UINT64_MAX - (uint64_t)digit) / 10) {
            ps_json_fail("JSON integer does not fit in i64");
        }
        mag = mag * 10 + (uint64_t)digit;
        start++;
    }
    if (!neg) {
        if (mag > (uint64_t)INT64_MAX) {
            ps_json_fail("JSON integer does not fit in i64");
        }
        *out = (int64_t)mag;
        return;
    }
    if (mag > (uint64_t)INT64_MAX + 1) {
        ps_json_fail("JSON integer does not fit in i64");
    }
    if (mag == (uint64_t)INT64_MAX + 1) {
        *out = INT64_MIN;
        return;
    }
    *out = -(int64_t)mag;
}

/* strtod needs a NUL-terminated copy of the literal. Numbers are short,
   so the copy lands on the stack up to 63 bytes and only a longer
   exponent-heavy literal pays the heap allocation every float used to. */
static double ps_json_strtod(const char *p, int64_t start, int64_t len) {
    char small[64];
    char *tmp = small;
    if (len >= (int64_t)sizeof small) {
        tmp = ps_alloc(len + 1);
    }
    memcpy(tmp, p + start, (size_t)len);
    tmp[len] = 0;
    return strtod(tmp, NULL);
}

static void ps_parse_float(PsJson *j, double *out) {
    int is_float = 0;
    int64_t start = ps_scan_number(j, &is_float);
    (void)is_float;
    *out = ps_json_strtod(j->p, start, j->i - start);
}

/* Byte offset of the `_val` field in an opt_* cell: { i64 rc, i1 tag, pad,
   T val } - the rc word heads every class record (slice (a) of the step-3
   layout program). A bool payload (i1) sits right behind the tag;
   everything wider aligns 8. */
static int64_t ps_opt_off(int kind) {
    if (kind == PS_JSON_BOOL) {
        return 9;
    }
    return 16;
}

static int64_t ps_slot(int kind) {
    if (kind == PS_JSON_INT) {
        return 8;
    }
    if (kind == PS_JSON_BOOL) {
        return 4;
    }
    if (kind == PS_JSON_STR) {
        return 16;
    }
    return 8;
}

static void ps_parse_value(PsJson *j, int32_t idx, void *out);

/* The dynamic arm (issue #1267): the parser builds the tagged cell and
   the slot carries its pointer, like the other heap kinds. */
static void ps_parse_dyn(PsJson *j, PsDyn **out);

static void ps_expect(PsJson *j, char c) {
    if (ps_peek(j) != c) {
        ps_json_fail("JSON value does not match the annotation");
    }
    j->i++;
}

static void ps_parse_value(PsJson *j, int32_t idx, void *out) {
    PsType typ = j->types[idx];
    int c = ps_peek(j);
    if (c < 0) {
        ps_json_fail_at(j, "Expecting value", j->i);
    }
    if (c == 'n' && j->i + 4 <= j->n && memcmp(j->p + j->i, "null", 4) == 0) {
        if (typ.kind == PS_JSON_DYN) {
            /* The dynamic arm (issue #1267): null is the None arm. */
            j->i += 4;
            PsDyn *v = ps_dyn_new_none();
            memcpy(out, &v, sizeof v);
            return;
        }
        if (typ.kind != PS_JSON_OPT) {
            ps_json_fail("JSON value does not match the annotation");
        }
        j->i += 4;
        void *cell = ps_alloc(ps_opt_off(j->types[typ.child].kind) + ps_slot(j->types[typ.child].kind));
        memcpy(out, &cell, 8);
        return;
    }
    if (typ.kind == PS_JSON_OPT) {
        PsType child = j->types[typ.child];
        int64_t off = ps_opt_off(child.kind);
        char *cell = ps_alloc(off + ps_slot(child.kind));
        ps_parse_value(j, typ.child, cell + off);
        cell[8] = 1;
        memcpy(out, &cell, 8);
        return;
    }
    if (typ.kind == PS_JSON_DYN) {
        /* The dynamic slot (issue #1267): the tagged cell is the value and
           the slot carries its pointer, the way the other heap kinds do. */
        PsDyn *v = NULL;
        ps_parse_dyn(j, &v);
        memcpy(out, &v, sizeof v);
        return;
    }
    if (typ.kind == PS_JSON_INT) {
        int64_t v = 0;
        ps_parse_int(j, &v);
        memcpy(out, &v, 8);
        return;
    }
    if (typ.kind == PS_JSON_BOOL) {
        if (j->i + 4 <= j->n && memcmp(j->p + j->i, "true", 4) == 0) {
            j->i += 4;
            int32_t v = 1;
            memcpy(out, &v, 4);
            return;
        }
        if (j->i + 5 <= j->n && memcmp(j->p + j->i, "false", 5) == 0) {
            j->i += 5;
            int32_t v = 0;
            memcpy(out, &v, 4);
            return;
        }
        ps_json_fail("JSON bool expected");
    }
    if (typ.kind == PS_JSON_FLOAT) {
        double v = 0.0;
        if (j->i + 3 <= j->n && memcmp(j->p + j->i, "NaN", 3) == 0) {
            j->i += 3;
            v = NAN;
        } else if (j->i + 9 <= j->n && memcmp(j->p + j->i, "-Infinity", 9) == 0) {
            j->i += 9;
            v = -INFINITY;
        } else if (j->i + 8 <= j->n && memcmp(j->p + j->i, "Infinity", 8) == 0) {
            j->i += 8;
            v = INFINITY;
        } else {
            ps_parse_float(j, &v);
        }
        memcpy(out, &v, 8);
        return;
    }
    if (typ.kind == PS_JSON_STR) {
        if (c != '"') {
            ps_json_fail("JSON value does not match the annotation");
        }
        ps_parse_string(j, out);
        return;
    }
    if (typ.kind == PS_JSON_LIST) {
        ps_expect(j, '[');
        PsType child = j->types[typ.child];
        PsSeq *seq = ps_seq_new(ps_slot(child.kind), 0);
        ps_skip(j);
        if (j->i < j->n && j->p[j->i] == ']') {
            j->i++;
            memcpy(out, &seq, 8);
            return;
        }
        for (;;) {
            unsigned char slot[16];
            memset(slot, 0, sizeof slot);
            ps_parse_value(j, typ.child, slot);
            ps_seq_push(seq, slot);
            ps_skip(j);
            if (j->i >= j->n || (j->p[j->i] != ',' && j->p[j->i] != ']')) {
                ps_json_fail_at(j, "Expecting ',' delimiter", j->i);
            }
            if (j->p[j->i] == ']') {
                j->i++;
                break;
            }
            int64_t comma = j->i;
            j->i++;
            ps_skip(j);
            if (j->i < j->n && j->p[j->i] == ']') {
                ps_json_fail_at(j, "Illegal trailing comma before end of array", comma);
            }
        }
        memcpy(out, &seq, 8);
        return;
    }
    if (typ.kind == PS_JSON_DICT) {
        ps_expect(j, '{');
        PsType child = j->types[typ.child];
        PsMap *map = ps_map_new(2, 16, ps_slot(child.kind), 0);
        ps_skip(j);
        if (j->i < j->n && j->p[j->i] == '}') {
            j->i++;
            memcpy(out, &map, 8);
            return;
        }
        for (;;) {
            ps_skip(j);
            if (j->i >= j->n || j->p[j->i] != '"') {
                ps_json_fail_at(j, "Expecting property name enclosed in double quotes", j->i);
            }
            PsBuf key;
            ps_parse_string(j, &key);
            ps_skip(j);
            if (j->i >= j->n || j->p[j->i] != ':') {
                ps_json_fail_at(j, "Expecting ':' delimiter", j->i);
            }
            j->i++;
            unsigned char slot[16];
            memset(slot, 0, sizeof slot);
            ps_parse_value(j, typ.child, slot);
            ps_map_put(map, &key, slot);
            ps_skip(j);
            if (j->i >= j->n || (j->p[j->i] != ',' && j->p[j->i] != '}')) {
                ps_json_fail_at(j, "Expecting ',' delimiter", j->i);
            }
            if (j->p[j->i] == '}') {
                j->i++;
                break;
            }
            int64_t comma = j->i;
            j->i++;
            ps_skip(j);
            if (j->i < j->n && j->p[j->i] == '}') {
                ps_json_fail_at(j, "Illegal trailing comma before end of object", comma);
            }
        }
        memcpy(out, &map, 8);
        return;
    }
    ps_json_fail("JSON type is not lowered");
}

/* Skip one value of any shape without building it (issue #1666): the
   typed-parse model walk meets keys the model does not declare, and the
   value still has to be consumed for the parse to stay in sync. Strings
   honor the escape so a quote inside one does not end the scan early;
   containers nest with a depth counter. */
static void ps_skip_json_value(PsJson *j) {
    ps_skip(j);
    if (j->i >= j->n) {
        ps_json_fail_at(j, "Expecting value", j->i);
    }
    char c = j->p[j->i];
    if (c == '"') {
        j->i++;
        for (;;) {
            if (j->i >= j->n) {
                ps_json_fail_at(j, "Unterminated string", j->i);
            }
            char ch = j->p[j->i];
            if (ch == '\\') {
                j->i += 2;
                continue;
            }
            j->i++;
            if (ch == '"') {
                return;
            }
        }
    }
    if (c == '{' || c == '[') {
        int64_t depth = 0;
        for (;;) {
            if (j->i >= j->n) {
                ps_json_fail_at(j, "Expecting value", j->i);
            }
            char ch = j->p[j->i];
            if (ch == '"') {
                j->i++;
                for (;;) {
                    if (j->i >= j->n) {
                        ps_json_fail_at(j, "Unterminated string", j->i);
                    }
                    char q = j->p[j->i];
                    if (q == '\\') {
                        j->i += 2;
                        continue;
                    }
                    j->i++;
                    if (q == '"') {
                        break;
                    }
                }
                continue;
            }
            if (ch == '{' || ch == '[') {
                depth++;
            } else if (ch == '}' || ch == ']') {
                depth--;
                if (depth == 0) {
                    j->i++;
                    return;
                }
            }
            j->i++;
        }
    }
    /* A scalar literal: run to the delimiter. */
    while (j->i < j->n) {
        char ch = j->p[j->i];
        if (ch == ',' || ch == '}' || ch == ']' || ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r') {
            return;
        }
        j->i++;
    }
}

/* The scalar value parse behind the model walk (issue #1666): one kind,
   one slot. Strings land in the 16-byte PsBuf shape the class field
   carries; bool writes the single byte the i1 field reads. */
static void ps_parse_scalar(PsJson *j, int kind, char *out) {
    if (kind == PS_JSON_INT) {
        int64_t v = 0;
        ps_parse_int(j, &v);
        memcpy(out, &v, 8);
        return;
    }
    if (kind == PS_JSON_BOOL) {
        if (j->i + 4 <= j->n && memcmp(j->p + j->i, "true", 4) == 0) {
            j->i += 4;
            out[0] = 1;
            return;
        }
        if (j->i + 5 <= j->n && memcmp(j->p + j->i, "false", 5) == 0) {
            j->i += 5;
            out[0] = 0;
            return;
        }
        ps_json_fail("JSON bool expected");
    }
    if (kind == PS_JSON_FLOAT) {
        double v = 0.0;
        ps_parse_float(j, &v);
        memcpy(out, &v, 8);
        return;
    }
    if (kind == PS_JSON_STR) {
        if (j->i >= j->n || j->p[j->i] != '"') {
            ps_json_fail("JSON value does not match the annotation");
        }
        ps_parse_string(j, (PsBuf *)out);
        return;
    }
    ps_json_fail("JSON type is not lowered");
}

/* The typed-parse model walk (issue #1666): the object parses directly
   into a fresh class struct. No dynval tree and no intermediate map is
   built; a key dispatches against the compile-time field table by length
   and memcmp and the value parses type-directed into the struct slot.
   Defaults are applied before the first key so an absent optional field
   keeps its default, and a missing required field fails the parse. */
static void ps_parse_model_obj(PsJson *jp, const PsJsonField *fields, int32_t nfields, char *obj);

/* The defaults pass of a fresh model struct (issue #1666): shared by the
   single-object parse and the list-of-models one — every element of a
   root array is its own document object, so every element applies its
   field defaults before the first key. */
static void ps_json_model_defaults(char *obj, const PsJsonField *fields, int32_t nfields) {
    for (int32_t f = 0; f < nfields; f++) {
        if (!fields[f].hasdef) {
            continue;
        }
        if (fields[f].hasdef == 3) {
            /* The empty-container default of a factory=list field. */
            int64_t elemkind = fields[f].kind & 0xF;
            PsSeq *seq = ps_seq_new(ps_slot(elemkind), 0);
            memcpy(obj + fields[f].off, &seq, 8);
            continue;
        }
        if (fields[f].hasdef == 4) {
            /* The str default: defbits is a constant PsBuf the slot copies;
               the text itself is immutable and shared. */
            memcpy(obj + fields[f].off, (const void *)(uintptr_t)fields[f].defbits, 16);
            continue;
        }
        if (fields[f].isopt) {
            /* The optional default: the slot always carries a cell
               pointer. A None default (hasdef 2) is the zeroed cell
               calloc hands back; a value default writes the payload
               behind the tag. */
            int64_t cellsize = ps_opt_off(fields[f].kind) + ps_slot(fields[f].kind);
            char *cell = ps_alloc(cellsize);
            if (fields[f].hasdef == 1) {
                memcpy(cell + ps_opt_off(fields[f].kind), &fields[f].defbits, fields[f].kind == PS_JSON_BOOL ? 4 : 8);
                cell[8] = 1;
            }
            memcpy(obj + fields[f].off, &cell, 8);
        } else {
            memcpy(obj + fields[f].off, &fields[f].defbits, fields[f].kind == PS_JSON_BOOL ? 1 : 8);
        }
    }
}

void ps_json_loads_model(int64_t n, char *p, const PsJsonField *fields, int32_t nfields, int64_t size, void *out) {
    PsJson j = {p, n, 0, NULL};
    PsJson *jp = &j;
    char *obj = ps_alloc(size);
    memset(obj, 0, (size_t)size);
    ps_json_model_defaults(obj, fields, nfields);
    ps_parse_model_obj(jp, fields, nfields, obj);
    ps_skip(jp);
    if (j.i != j.n) {
        ps_json_fail_at(jp, "Extra data", j.i);
    }
    memcpy(out, &obj, 8);
}

/* The object walk behind the model parse (issue #1666): split out so a
   nested model field recurses into the same walk for its own struct. */
static void ps_parse_model_obj(PsJson *jp, const PsJsonField *fields, int32_t nfields, char *obj) {
    ps_skip(jp);
    if (jp->i >= jp->n || jp->p[jp->i] != '{') {
        ps_json_fail_at(jp, "JSON value does not match the annotation", jp->i);
    }
    jp->i++;
    uint64_t seen[4] = {0, 0, 0, 0};
    ps_skip(jp);
    if (jp->i < jp->n && jp->p[jp->i] == '}') {
        jp->i++;
    } else {
        for (;;) {
            ps_skip(jp);
            if (jp->i >= jp->n || jp->p[jp->i] != '"') {
                ps_json_fail_at(jp, "Expecting property name enclosed in double quotes", jp->i);
            }
            PsBuf key;
            ps_parse_string(jp, &key);
            ps_skip(jp);
            if (jp->i >= jp->n || jp->p[jp->i] != ':') {
                ps_json_fail_at(jp, "Expecting ':' delimiter", jp->i);
            }
            jp->i++;
            ps_skip(jp);
            int32_t match = -1;
            for (int32_t f = 0; f < nfields; f++) {
                if (fields[f].len == key.len && memcmp(fields[f].name, key.data, (size_t)key.len) == 0) {
                    match = f;
                    break;
                }
            }
            if (match < 0) {
                ps_skip_json_value(jp);
            } else {
                const PsJsonField *field = &fields[match];
                char *slot = obj + field->off;
                if (field->kind & 0x80) {
                    /* The discriminated-union field (issue #1677 slice 2):
                       scan the object once for the discriminator key, pick
                       the arm whose literal matches its string value, and
                       parse the object with that arm's table into a fresh
                       struct. The union cell is the tagged pair the
                       compiler's synthetic union class lays out: the arm
                       index at the head, the payload pointer behind it. */
                    const PsJsonUnion *u = (const PsJsonUnion *)(uintptr_t)field->defbits;
                    int64_t start = jp->i;
                    PsJson sc = *jp;
                    const char *disc = NULL;
                    int64_t disclen = 0;
                    ps_skip(&sc);
                    if (sc.i < sc.n && sc.p[sc.i] == '{') {
                        sc.i++;
                        for (;;) {
                            ps_skip(&sc);
                            if (sc.i >= sc.n || sc.p[sc.i] == '}') {
                                break;
                            }
                            if (sc.p[sc.i] != '"') {
                                break;
                            }
                            PsBuf key;
                            ps_parse_string(&sc, &key);
                            ps_skip(&sc);
                            if (sc.i >= sc.n || sc.p[sc.i] != ':') {
                                break;
                            }
                            sc.i++;
                            ps_skip(&sc);
                            if (key.len == u->dkeylen && memcmp(key.data, u->dkey, (size_t)key.len) == 0 && sc.i < sc.n &&
                                sc.p[sc.i] == '"') {
                                PsBuf dv;
                                ps_parse_string(&sc, &dv);
                                disc = dv.data;
                                disclen = dv.len;
                                break;
                            }
                            ps_skip_json_value(&sc);
                            ps_skip(&sc);
                            if (sc.i < sc.n && sc.p[sc.i] == ',') {
                                sc.i++;
                                continue;
                            }
                            break;
                        }
                    }
                    int32_t arm = -1;
                    if (disc != NULL) {
                        for (int32_t a = 0; a < u->narms; a++) {
                            if (u->arms[a].litlen == disclen && memcmp(u->arms[a].lit, disc, (size_t)disclen) == 0) {
                                arm = a;
                                break;
                            }
                        }
                    }
                    if (arm < 0) {
                        ps_json_fail_at(jp, "JSON value does not match the annotation", start);
                    }
                    const PsJsonModel *umodel = u->arms[arm].model;
                    char *sub = ps_alloc(umodel->size);
                    memset(sub, 0, (size_t)umodel->size);
                    ps_json_model_defaults(sub, umodel->fields, umodel->nfields);
                    ps_parse_model_obj(jp, umodel->fields, umodel->nfields, sub);
                    /* The union cell is the synthetic class record: the rc
                       word heads it (slice (a) of the step-3 layout
                       program), the arm index behind it, the payload
                       pointer last. */
                    char *ucell = ps_alloc(24);
                    int64_t tag = arm;
                    memcpy(ucell + 8, &tag, 8);
                    memcpy(ucell + 16, &sub, 8);
                    memcpy(slot, &ucell, 8);
                } else if (field->kind & 0x20) {
                    /* The nested model field (issue #1666 slice 4): the
                       child object recurses into the same walk, straight
                       into its own freshly allocated struct. The optional
                       composition rides the opt cell: null leaves the tag
                       clear, a present object parses into a child struct
                       whose pointer is the payload. */
                    const PsJsonModel *child = (const PsJsonModel *)(uintptr_t)field->defbits;
                    if (field->isopt) {
                        char *cell = ps_alloc(16);
                        if (jp->i + 4 <= jp->n && memcmp(jp->p + jp->i, "null", 4) == 0) {
                            jp->i += 4;
                        } else {
                            char *sub = ps_alloc(child->size);
                            memset(sub, 0, (size_t)child->size);
                            ps_json_model_defaults(sub, child->fields, child->nfields);
                            ps_parse_model_obj(jp, child->fields, child->nfields, sub);
                            memcpy(cell + 16, &sub, 8);
                            cell[8] = 1;
                        }
                        memcpy(slot, &cell, 8);
                    } else {
                        char *sub = ps_alloc(child->size);
                        memset(sub, 0, (size_t)child->size);
                        ps_json_model_defaults(sub, child->fields, child->nfields);
                        ps_parse_model_obj(jp, child->fields, child->nfields, sub);
                        memcpy(slot, &sub, 8);
                    }
                } else if (field->kind & 0x10) {
                    /* The list field (issue #1666 slice 3, plus the
                       list-of-model arm): the array parses type-directed
                       straight into the seq; the dynamic tree never
                       exists. A model element (kind bit 0x40) recurses
                       into the child walk, one freshly allocated struct
                       per element, its pointer the seq entry. */
                    int64_t elemkind = field->kind & 0xF;
                    const PsJsonModel *lchild = (const PsJsonModel *)(uintptr_t)field->defbits;
                    int ismodel = (field->kind & 0x40) != 0;
                    PsSeq *seq = ps_seq_new(ismodel ? 8 : ps_slot(elemkind), 0);
                    ps_skip(jp);
                    if (jp->i >= jp->n || jp->p[jp->i] != '[') {
                        ps_json_fail("JSON value does not match the annotation");
                    }
                    jp->i++;
                    ps_skip(jp);
                    if (jp->i < jp->n && jp->p[jp->i] == ']') {
                        jp->i++;
                    } else {
                        for (;;) {
                            unsigned char eslot[16];
                            memset(eslot, 0, sizeof eslot);
                            if (ismodel) {
                                char *sub = ps_alloc(lchild->size);
                                memset(sub, 0, (size_t)lchild->size);
                                ps_json_model_defaults(sub, lchild->fields, lchild->nfields);
                                ps_parse_model_obj(jp, lchild->fields, lchild->nfields, sub);
                                memcpy(eslot, &sub, 8);
                            } else {
                                ps_parse_scalar(jp, elemkind, (char *)eslot);
                            }
                            ps_seq_push(seq, eslot);
                            ps_skip(jp);
                            if (jp->i >= jp->n || (jp->p[jp->i] != ',' && jp->p[jp->i] != ']')) {
                                ps_json_fail_at(jp, "Expecting ',' delimiter", jp->i);
                            }
                            if (jp->p[jp->i] == ']') {
                                jp->i++;
                                break;
                            }
                            int64_t ecomma = jp->i;
                            jp->i++;
                            ps_skip(jp);
                            if (jp->i < jp->n && jp->p[jp->i] == ']') {
                                ps_json_fail_at(jp, "Illegal trailing comma before end of array", ecomma);
                            }
                        }
                    }
                    memcpy(slot, &seq, 8);
                } else if (field->isopt) {
                    /* The optional scalar: null leaves the zeroed cell's
                       tag clear, a value parses behind the tag. The slot
                       always carries the cell pointer. */
                    int64_t cellsize = ps_opt_off(field->kind) + ps_slot(field->kind);
                    char *cell = ps_alloc(cellsize);
                    if (jp->i + 4 <= jp->n && memcmp(jp->p + jp->i, "null", 4) == 0) {
                        jp->i += 4;
                    } else {
                        ps_parse_scalar(jp, field->kind, cell + ps_opt_off(field->kind));
                        cell[8] = 1;
                    }
                    memcpy(slot, &cell, 8);
                } else {
                    ps_parse_scalar(jp, field->kind, slot);
                }
                seen[match >> 6] |= (uint64_t)1 << (match & 63);
            }
            ps_skip(jp);
            if (jp->i >= jp->n || (jp->p[jp->i] != ',' && jp->p[jp->i] != '}')) {
                ps_json_fail_at(jp, "Expecting ',' delimiter", jp->i);
            }
            if (jp->p[jp->i] == '}') {
                jp->i++;
                break;
            }
            int64_t comma = jp->i;
            jp->i++;
            ps_skip(jp);
            if (jp->i < jp->n && jp->p[jp->i] == '}') {
                ps_json_fail_at(jp, "Illegal trailing comma before end of object", comma);
            }
        }
    }
    for (int32_t f = 0; f < nfields; f++) {
        if (!fields[f].hasdef && !(seen[f >> 6] & ((uint64_t)1 << (f & 63)))) {
            ps_json_fail("JSON object is missing a required field");
        }
    }
}

void ps_json_loads_model_bytes(int64_t n, char *p, const PsJsonField *fields, int32_t nfields, int64_t size, void *out) {
    /* The bytes-input twin of the model parse (issue #1666): malformed
       UTF-8 raises the decode family before the scan, like the typed
       path. */
    PsBuf decoded;
    ps_utf8_decode(n, p, &decoded);
    ps_json_loads_model(n, p, fields, nfields, size, out);
}

/* The root list-of-models parse: `json.loads` under a `list[Model]`
   annotation. Every array element is its own document object — fresh
   struct, defaults applied, the object walk — and the seq entry is the
   struct pointer, the same layout the list-of-model field arm writes.
   The FastAPI `response_model=list[X]` shape round-trips through this
   entry and its dumps twin. */
void ps_json_loads_model_list(int64_t n, char *p, const PsJsonField *fields, int32_t nfields, int64_t size, void *out) {
    PsJson j = {p, n, 0, NULL};
    PsJson *jp = &j;
    PsSeq *seq = ps_seq_new(8, 0);
    ps_skip(jp);
    if (jp->i >= jp->n || jp->p[jp->i] != '[') {
        ps_json_fail_at(jp, "JSON value does not match the annotation", jp->i);
    }
    jp->i++;
    ps_skip(jp);
    if (jp->i < jp->n && jp->p[jp->i] == ']') {
        jp->i++;
    } else {
        for (;;) {
            char *sub = ps_alloc(size);
            memset(sub, 0, (size_t)size);
            ps_json_model_defaults(sub, fields, nfields);
            ps_parse_model_obj(jp, fields, nfields, sub);
            ps_seq_push(seq, &sub);
            ps_skip(jp);
            if (jp->i >= jp->n || (jp->p[jp->i] != ',' && jp->p[jp->i] != ']')) {
                ps_json_fail_at(jp, "Expecting ',' delimiter", jp->i);
            }
            if (jp->p[jp->i] == ']') {
                jp->i++;
                break;
            }
            int64_t ecomma = jp->i;
            jp->i++;
            ps_skip(jp);
            if (jp->i < jp->n && jp->p[jp->i] == ']') {
                ps_json_fail_at(jp, "Illegal trailing comma before end of array", ecomma);
            }
        }
    }
    ps_skip(jp);
    if (j.i != j.n) {
        ps_json_fail_at(jp, "Extra data", j.i);
    }
    memcpy(out, &seq, 8);
}

void ps_json_loads_model_list_bytes(int64_t n, char *p, const PsJsonField *fields, int32_t nfields, int64_t size,
                                    void *out) {
    PsBuf decoded;
    ps_utf8_decode(n, p, &decoded);
    ps_json_loads_model_list(n, p, fields, nfields, size, out);
}

void ps_json_loads(int64_t n, char *p, const PsType *types, int32_t root, void *out) {
    PsJson j = {p, n, 0, types};
    ps_parse_value(&j, root, out);
    ps_skip(&j);
    if (j.i != j.n) {
        ps_json_fail_at(&j, "Extra data", j.i);
    }
}

void ps_json_loads_bytes(int64_t n, char *p, const PsType *types, int32_t root, void *out) {
    /* json.loads over a bytes input (issue #495): CPython decodes the
       buffer as UTF-8 before scanning, so malformed sequences raise the
       UnicodeDecodeError family instead of a JSON scan error. The valid
       decode is the bytes themselves, so the check is the whole work; the
       parse then runs on the original buffer. */
    PsBuf decoded;
    ps_utf8_decode(n, p, &decoded);
    ps_json_loads(n, p, types, root, out);
}

static void ps_dump(const PsType *types, int32_t idx, const void *value, PsGrow *g);

/* The JSON string writer. `raw` is the `ensure_ascii=False` form: every
   non-ASCII byte stays as the UTF-8 it already is, where the default
   escapes each code point as the `\uXXXX` sequence CPython writes (a
   surrogate pair above the BMP). The ASCII case, the two-character
   escapes and the `\u00XX` control forms are identical on both sides. */
static void ps_dump_str_raw(PsBuf buf, PsGrow *g, int32_t raw) {
    ps_grow_byte(g, '"');
    for (int64_t i = 0; i < buf.len; i++) {
        unsigned char c = (unsigned char)buf.data[i];
        if (c == '"' || c == '\\') {
            ps_grow_byte(g, '\\');
            ps_grow_byte(g, c);
        } else if (c == '\b') {
            ps_grow_add(g, "\\b", 2);
        } else if (c == '\f') {
            ps_grow_add(g, "\\f", 2);
        } else if (c == '\n') {
            ps_grow_add(g, "\\n", 2);
        } else if (c == '\r') {
            ps_grow_add(g, "\\r", 2);
        } else if (c == '\t') {
            ps_grow_add(g, "\\t", 2);
        } else if (c < 0x20) {
            /* The `\u00XX` control forms: the C0 range. Both modes keep
               them escaped, the way CPython does. */
            char tmp[7];
            snprintf(tmp, sizeof tmp, "\\u%04x", c);
            ps_grow_add(g, tmp, 6);
        } else if (raw && c >= 0x80) {
            /* Raw form: the UTF-8 lead byte and its continuation bytes go
               out untouched; the loop skips the continuations so no byte
               is visited twice. */
            int width = ps_utf8_len(c);
            int64_t end = i + width <= buf.len ? i + width : buf.len;
            for (int64_t k = i; k < end; k++) {
                ps_grow_byte(g, (unsigned char)buf.data[k]);
            }
            i = end - 1;
        } else if (c == 0x7f) {
            /* DEL: a control code point, not a non-ASCII one. The default
               escapes it as `\u007f`; the raw form keeps it as the byte
               it is, the way CPython's ensure_ascii=False does. */
            if (raw) {
                ps_grow_byte(g, c);
            } else {
                ps_grow_add(g, "\\u007f", 6);
            }
        } else if (c < 0x80) {
            ps_grow_byte(g, c);
        } else {
            /* Escaped form: decode the code point, write it as `\uXXXX`,
               or as the surrogate pair when it sits above the BMP. */
            int width = ps_utf8_len(c);
            uint32_t cp = 0;
            switch (width) {
            case 2:
                cp = (uint32_t)(c & 0x1F);
                break;
            case 3:
                cp = (uint32_t)(c & 0x0F);
                break;
            default:
                cp = (uint32_t)(c & 0x07);
                break;
            }
            for (int k = 1; k < width && i + k < buf.len; k++) {
                cp = (cp << 6) | (uint32_t)((unsigned char)buf.data[i + k] & 0x3F);
            }
            i += width - 1;
            char tmp[13];
            int wrote;
            if (cp < 0x10000) {
                wrote = snprintf(tmp, sizeof tmp, "\\u%04x", cp);
                ps_grow_add(g, tmp, wrote);
            } else {
                uint32_t hi = 0xD800 + ((cp - 0x10000) >> 10);
                uint32_t lo = 0xDC00 + ((cp - 0x10000) & 0x3FF);
                wrote = snprintf(tmp, sizeof tmp, "\\u%04x\\u%04x", hi, lo);
                ps_grow_add(g, tmp, wrote);
            }
        }
    }
    ps_grow_byte(g, '"');
}

/* CPython float repr: shortest round-trip digits, fixed notation when the
   decimal exponent is in [-4, 15], else d[.ddd]e+-XX with a signed exponent
   of at least two digits. JSON writes nan/inf as the NaN/Infinity literals. */
static void ps_dump_float(double v, PsGrow *g) {
    if (isnan(v)) {
        ps_grow_add(g, "NaN", 3);
        return;
    }
    if (isinf(v)) {
        if (signbit(v)) {
            ps_grow_add(g, "-Infinity", 9);
        } else {
            ps_grow_add(g, "Infinity", 8);
        }
        return;
    }
    if (v == 0.0) {
        ps_grow_add(g, signbit(v) ? "-0.0" : "0.0", signbit(v) ? 4 : 3);
        return;
    }
    char sci[32];
    for (int prec = 0; prec < 17; prec++) {
        snprintf(sci, sizeof sci, "%.*e", prec, v);
        char *end = NULL;
        double back = strtod(sci, &end);
        if (end != sci && *end == '\0' && back == v) {
            break;
        }
    }
    char digits[32];
    int ndigits = 0;
    char *cur = sci;
    if (*cur == '-') {
        cur++;
    }
    for (; *cur != 'e' && *cur != 'E'; cur++) {
        if (*cur != '.') {
            digits[ndigits++] = *cur;
        }
    }
    digits[ndigits] = '\0';
    int exp10 = atoi(cur + 1);
    if (v < 0) {
        ps_grow_byte(g, '-');
    }
    if (exp10 >= -4 && exp10 <= 15) {
        if (exp10 < 0) {
            ps_grow_add(g, "0.", 2);
            for (int k = -exp10 - 1; k > 0; k--) {
                ps_grow_byte(g, '0');
            }
            ps_grow_add(g, digits, ndigits);
        } else if (ndigits > exp10 + 1) {
            ps_grow_add(g, digits, exp10 + 1);
            ps_grow_byte(g, '.');
            ps_grow_add(g, digits + exp10 + 1, ndigits - exp10 - 1);
        } else {
            ps_grow_add(g, digits, ndigits);
            for (int k = exp10 + 1 - ndigits; k > 0; k--) {
                ps_grow_byte(g, '0');
            }
            ps_grow_add(g, ".0", 2);
        }
        return;
    }
    char head[40];
    int wrote;
    if (ndigits > 1) {
        wrote = snprintf(head, sizeof head, "%c.%s", digits[0], digits + 1);
    } else {
        wrote = snprintf(head, sizeof head, "%c", digits[0]);
    }
    ps_grow_add(g, head, wrote);
    char tail[12];
    wrote = snprintf(tail, sizeof tail, "e%c%02d", exp10 < 0 ? '-' : '+', exp10 < 0 ? -exp10 : exp10);
    ps_grow_add(g, tail, wrote);
}

static void ps_dump(const PsType *types, int32_t idx, const void *value, PsGrow *g);

/* The dumps options: bit 0 sorts the dict keys, bits 8-15 hold the
   indent width (0 keeps the compact form), bit 16 drops the space after
   the separators (the orjson form), bit 17 writes non-ASCII text raw
   (`ensure_ascii=False`) where the default escapes it, and bit 18 keeps
   the colon compact even under an indent (json.dumps's explicit compact
   separators, as distinct from its default indent spelling). */
#define PS_JSON_SORT_KEYS 1
#define PS_JSON_COMPACT 0x10000
#define PS_JSON_COMPACT_COLON 0x40000
#define PS_JSON_RAW_UTF8 0x20000
/* The exclude_none bit of the writer flag word: an optional field holding
   null drops out of the object entirely instead of writing the null, the
   model_dump(exclude_none=True) shape. Recursive by construction since the
   flag word threads every nested writer. */
#define PS_JSON_EXCLUDE_NONE 0x80000

/* ps_dump_fmt writes one value. `indent` is the pad width per level and
   `level` the current depth; a positive indent puts every item on its
   own line, the way `json.dumps(indent=n)` does. */
static void ps_dump_fmt(const PsType *types, int32_t idx, const void *value, PsGrow *g, int32_t indent, int32_t level, int32_t sort_keys, int32_t compact, int32_t compact_colon, int32_t raw);

/* The dynamic arm's writer (issue #1267): the tagged tree walks itself. */
static void ps_dump_dyn_cell(const PsDyn *v, PsGrow *g, int32_t indent, int32_t level, int32_t sort_keys, int32_t compact, int32_t compact_colon, int32_t raw);

static void ps_dump(const PsType *types, int32_t idx, const void *value, PsGrow *g) {
    ps_dump_fmt(types, idx, value, g, 0, 0, 0, 0, 0, 0);
}

/* The newline and pad an indented item carries. */
static void ps_dump_pad(PsGrow *g, int32_t indent, int32_t level) {
    ps_grow_byte(g, '\n');
    for (int32_t i = 0; i < level * indent; i++) {
        ps_grow_byte(g, ' ');
    }
}

static void ps_dump_fmt(const PsType *types, int32_t idx, const void *value, PsGrow *g, int32_t indent, int32_t level, int32_t sort_keys, int32_t compact, int32_t compact_colon, int32_t raw) {
    PsType typ = types[idx];
    if (typ.kind == PS_JSON_INT) {
        int64_t v = 0;
        memcpy(&v, value, 8);
        char tmp[32];
        int wrote = snprintf(tmp, sizeof tmp, "%lld", (long long)v);
        if (wrote < 0) {
            ps_json_fail("cannot format JSON integer");
        }
        ps_grow_add(g, tmp, wrote);
        return;
    }
    if (typ.kind == PS_JSON_BOOL) {
        int32_t v = 0;
        memcpy(&v, value, 4);
        if (v) {
            ps_grow_add(g, "true", 4);
        } else {
            ps_grow_add(g, "false", 5);
        }
        return;
    }
    if (typ.kind == PS_JSON_FLOAT) {
        double v = 0.0;
        memcpy(&v, value, 8);
        ps_dump_float(v, g);
        return;
    }
    if (typ.kind == PS_JSON_OPT) {
        char *cell = NULL;
        memcpy(&cell, value, 8);
        if (cell[8] == 0) {
            ps_grow_add(g, "null", 4);
            return;
        }
        PsType child = types[typ.child];
        ps_dump_fmt(types, typ.child, cell + ps_opt_off(child.kind), g, indent, level, sort_keys, compact, compact_colon, raw);
        return;
    }
    if (typ.kind == PS_JSON_DYN) {
        /* The dynamic slot (issue #1267): the tagged cell is the value and
           the slot carries its pointer. */
        PsDyn *v = NULL;
        memcpy(&v, value, sizeof v);
        ps_dump_dyn_cell(v, g, indent, level, sort_keys, compact, compact_colon, raw);
        return;
    }
    if (typ.kind == PS_JSON_STR) {
        PsBuf buf;
        memcpy(&buf, value, 16);
        ps_dump_str_raw(buf, g, raw);
        return;
    }
    if (typ.kind == PS_JSON_LIST) {
        PsSeq *seq = NULL;
        memcpy(&seq, value, 8);
        ps_grow_byte(g, '[');
        if (seq->len == 0) {
            ps_grow_byte(g, ']');
            return;
        }
        for (int64_t i = 0; i < seq->len; i++) {
            if (i > 0) {
                ps_grow_byte(g, ',');
                if (!indent && !compact) {
                    ps_grow_byte(g, ' ');
                }
            }
            if (indent) {
                ps_dump_pad(g, indent, level + 1);
            }
            ps_dump_fmt(types, typ.child, (char *)seq->data + (size_t)i * (size_t)seq->elem, g, indent, level + 1, sort_keys, compact, compact_colon, raw);
        }
        if (indent) {
            ps_dump_pad(g, indent, level);
        }
        ps_grow_byte(g, ']');
        return;
    }
    if (typ.kind == PS_JSON_DICT) {
        PsMap *map = NULL;
        memcpy(&map, value, 8);
        int64_t n = ps_map_len(map);
        /* The key order the map carries, or the sorted order when the
           caller asked for sorted keys. */
        int64_t *order = NULL;
        if (sort_keys && n > 1) {
            order = malloc((size_t)n * sizeof(int64_t));
            if (order == NULL) {
                abort();
            }
            for (int64_t i = 0; i < n; i++) {
                order[i] = i;
            }
            for (int64_t i = 1; i < n; i++) {
                int64_t take = order[i];
                int64_t j = i - 1;
                PsBuf key;
                ps_map_key_at(map, take, &key);
                while (j >= 0) {
                    PsBuf prev;
                    ps_map_key_at(map, order[j], &prev);
                    size_t cmp_len = (size_t)(key.len < prev.len ? key.len : prev.len);
                    int cmp = memcmp(key.data, prev.data, cmp_len);
                    if (cmp > 0 || (cmp == 0 && key.len >= prev.len)) {
                        break;
                    }
                    order[j + 1] = order[j];
                    j -= 1;
                }
                order[j + 1] = take;
            }
        }
        ps_grow_byte(g, '{');
        if (n == 0) {
            ps_grow_byte(g, '}');
            free(order);
            return;
        }
        for (int64_t i = 0; i < n; i++) {
            int64_t at = order ? order[i] : i;
            if (i > 0) {
                ps_grow_byte(g, ',');
                if (!indent && !compact) {
                    ps_grow_byte(g, ' ');
                }
            }
            if (indent) {
                ps_dump_pad(g, indent, level + 1);
            }
            PsBuf key;
            ps_map_key_at(map, at, &key);
            ps_dump_str_raw(key, g, raw);
            ps_grow_byte(g, ':');
            /* The default indented forms keep the space after the colon, the
               way json.dumps(indent=n) and orjson's OPT_INDENT_2 do; an
               explicit compact separators tuple does not. */
            if (!compact || (indent && !compact_colon)) {
                ps_grow_byte(g, ' ');
            }
            unsigned char slot[16];
            memset(slot, 0, sizeof slot);
            ps_map_val_at(map, at, slot);
            ps_dump_fmt(types, typ.child, slot, g, indent, level + 1, sort_keys, compact, compact_colon, raw);
        }
        if (indent) {
            ps_dump_pad(g, indent, level);
        }
        ps_grow_byte(g, '}');
        free(order);
        return;
    }
    ps_json_fail("JSON type is not lowered");
}

void ps_json_dumps_opts(const PsType *types, int32_t root, void *value, int32_t flags, PsBuf *out);

void ps_json_dumps(const PsType *types, int32_t root, void *value, PsBuf *out) {
    ps_json_dumps_opts(types, root, value, 0, out);
}

void ps_json_dumps_opts(const PsType *types, int32_t root, void *value, int32_t flags, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    int32_t indent = (flags >> 8) & 0xff;
    int32_t sort_keys = flags & PS_JSON_SORT_KEYS;
    int32_t compact = flags & PS_JSON_COMPACT;
    int32_t compact_colon = flags & PS_JSON_COMPACT_COLON;
    int32_t raw = flags & PS_JSON_RAW_UTF8;
    ps_dump_fmt(types, root, value, &g, indent, 0, sort_keys, compact, compact_colon, raw);
    ps_grow_finish_str(&g, out);
}

/* ---- the typed-parse model writer (issue #1666, the dumps slice) ------

   The mirror of the model parse: the struct serializes straight off the
   compile-time field table, no dynval tree and no intermediate map. The
   spelling is CPython's default `json.dumps` of the equivalent dict -
   ", " between items, ": " after the key, ASCII-escaped strings. Keys
   are class field names, which the class declaration already forces to
   identifiers, so they never need escaping. */

static void ps_dump_model_scalar(int kind, const char *slot, PsGrow *g, int32_t flags) {
    if (kind == PS_JSON_INT) {
        int64_t v = 0;
        memcpy(&v, slot, 8);
        char tmp[32];
        int wrote = snprintf(tmp, sizeof tmp, "%lld", (long long)v);
        if (wrote < 0) {
            ps_json_fail("cannot format JSON integer");
        }
        ps_grow_add(g, tmp, wrote);
        return;
    }
    if (kind == PS_JSON_BOOL) {
        if (slot[0]) {
            ps_grow_add(g, "true", 4);
        } else {
            ps_grow_add(g, "false", 5);
        }
        return;
    }
    if (kind == PS_JSON_FLOAT) {
        double v = 0.0;
        memcpy(&v, slot, 8);
        ps_dump_float(v, g);
        return;
    }
    if (kind == PS_JSON_STR) {
        PsBuf buf;
        memcpy(&buf, slot, 16);
        /* The raw bit of the writer flag word (0x20000): orjson writes the
           non-ASCII text raw where json.dumps escapes it. */
        ps_dump_str_raw(buf, g, (flags & 0x20000) ? 1 : 0);
        return;
    }
    ps_json_fail("JSON type is not lowered");
}

static void ps_dump_model_obj(const PsJsonModel *model, char *obj, PsGrow *g, int32_t flags) {
    int compact = (flags & 0x10000) != 0;
    int exclude_none = (flags & PS_JSON_EXCLUDE_NONE) != 0;
    ps_grow_byte(g, '{');
    int wrote = 0;
    for (int32_t f = 0; f < model->nfields; f++) {
        const PsJsonField *field = model->fields + f;
        int kind = field->kind;
        char *slot = obj + field->off;
        int isnull = 0;
        if (field->isopt) {
            char *cell = NULL;
            memcpy(&cell, slot, 8);
            if (cell == NULL || cell[8] == 0) {
                if (exclude_none) {
                    /* The field drops out whole; the separator counter
                       below never advances, so the commas stay correct
                       however many fields skip. */
                    continue;
                }
                isnull = 1;
            } else {
                slot = cell + ps_opt_off(kind);
            }
        }
        if (wrote > 0) {
            if (compact) {
                ps_grow_byte(g, ',');
            } else {
                ps_grow_add(g, ", ", 2);
            }
        }
        ps_grow_byte(g, '"');
        ps_grow_add(g, field->name, field->len);
        if (compact) {
            ps_grow_add(g, "\":", 2);
        } else {
            ps_grow_add(g, "\": ", 3);
        }
        wrote++;
        if (field->isopt && isnull) {
            ps_grow_add(g, "null", 4);
            continue;
        }
        if (kind & 0x80) {
            /* The union field: the cell carries the arm index at the head
               and the payload pointer behind it, so the dump is the arm
               table's writer on the payload (issue #1677 slice 2). */
            char *ucell = NULL;
            memcpy(&ucell, slot, 8);
            int64_t tag = 0;
            memcpy(&tag, ucell + 8, 8);
            char *payload = NULL;
            memcpy(&payload, ucell + 16, 8);
            const PsJsonUnion *u = (const PsJsonUnion *)(uintptr_t)field->defbits;
            if (tag >= 0 && tag < u->narms) {
                ps_dump_model_obj(u->arms[tag].model, payload, g, flags);
            } else {
                ps_grow_add(g, "null", 4);
            }
            continue;
        }
        if (kind & 0x20) {
            char *child = NULL;
            memcpy(&child, slot, 8);
            ps_dump_model_obj((const PsJsonModel *)(uintptr_t)field->defbits, child, g, flags);
            continue;
        }
        if (kind & 0x10) {
            int64_t elemkind = kind & 0xF;
            PsSeq *seq = NULL;
            memcpy(&seq, slot, 8);
            ps_grow_byte(g, '[');
            int64_t len = seq ? ps_seq_len(seq) : 0;
            for (int64_t i = 0; i < len; i++) {
                if (i > 0) {
                    if (compact) {
                        ps_grow_byte(g, ',');
                    } else {
                        ps_grow_add(g, ", ", 2);
                    }
                }
                unsigned char tmp[16];
                memset(tmp, 0, sizeof tmp);
                ps_seq_get(seq, i, tmp);
                if (field->kind & 0x40) {
                    /* The list-of-model element: the seq entry is the
                       child struct pointer, serialized through the same
                       table the parse walks. */
                    char *child = NULL;
                    memcpy(&child, tmp, 8);
                    ps_dump_model_obj((const PsJsonModel *)(uintptr_t)field->defbits, child, g, flags);
                } else {
                    ps_dump_model_scalar((int)elemkind, (const char *)tmp, g, flags);
                }
            }
            ps_grow_byte(g, ']');
            continue;
        }
        ps_dump_model_scalar(kind, slot, g, flags);
    }
    ps_grow_byte(g, '}');
}

void ps_json_dumps_model(const PsJsonModel *model, char *obj, int32_t flags, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    ps_dump_model_obj(model, obj, &g, flags);
    ps_grow_finish_str(&g, out);
}

/* The root list-of-models dump: `[obj, ...]` off the seq of struct
   pointers, every element through the same table writer the field arm
   uses. The separators follow the compact flag exactly like the object
   writer's own list fields. */
void ps_json_dumps_model_list(const PsJsonModel *model, char *seqptr, int32_t flags, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    int32_t compact = flags & PS_JSON_COMPACT;
    PsSeq *seq = (PsSeq *)seqptr;
    ps_grow_byte(&g, '[');
    int64_t len = seq ? ps_seq_len(seq) : 0;
    for (int64_t i = 0; i < len; i++) {
        if (i > 0) {
            if (compact) {
                ps_grow_byte(&g, ',');
            } else {
                ps_grow_add(&g, ", ", 2);
            }
        }
        char *child = NULL;
        ps_seq_get(seq, i, &child);
        ps_dump_model_obj(model, child, &g, flags);
    }
    ps_grow_byte(&g, ']');
    ps_grow_finish_str(&g, out);
}


/* ---- the dynamic value path (issue #1267) ---------------------------- */

/* json.loads over a dynamic annotation builds the tagged cells directly:
   the value's shape is a run-time fact (the tag names the arm), so the
   parser assigns the tag instead of checking one. The arms are the ones
   ps_dyn.c spells: null -> None, true/false -> bool, an integral literal
   -> int, a real -> float, a string -> str, an array -> list of cells,
   an object -> a str-keyed map of cells (PsBuf keys, PsDyn* values). */

static void ps_parse_dyn(PsJson *j, PsDyn **out);

static void ps_parse_dyn_number(PsJson *j, PsDyn **out) {
    int is_float = 0;
    int64_t start = ps_scan_number(j, &is_float);
    /* The literal starts here, sign included: the float fallback below
       reads the text as it was written. */
    int64_t text_start = start;
    if (!is_float) {
        int neg = 0;
        if (j->p[start] == '-') {
            neg = 1;
            start++;
        }
        uint64_t mag = 0;
        int64_t cur = start;
        int over = 0;
        while (cur < j->i) {
            int digit = j->p[cur] - '0';
            if (mag > (UINT64_MAX - (uint64_t)digit) / 10) {
                over = 1;
                break;
            }
            mag = mag * 10 + (uint64_t)digit;
            cur++;
        }
        if (!over) {
            if (!neg && mag <= (uint64_t)INT64_MAX) {
                *out = ps_dyn_new_int((int64_t)mag);
                return;
            }
            if (neg && mag <= (uint64_t)INT64_MAX + 1) {
                *out = ps_dyn_new_int(mag == (uint64_t)INT64_MAX + 1 ? INT64_MIN : -(int64_t)mag);
                return;
            }
        }
        /* CPython's json makes a too-wide integer a float through its
           parse_float default; the dyn parser does the same. */
    }
    double v = ps_json_strtod(j->p, text_start, j->i - text_start);
    *out = ps_dyn_new_float(v);
}

static void ps_parse_dyn(PsJson *j, PsDyn **out) {
    int c = ps_peek(j);
    if (c < 0) {
        ps_json_fail_at(j, "Expecting value", j->i);
    }
    if (c == 'n' && j->i + 4 <= j->n && memcmp(j->p + j->i, "null", 4) == 0) {
        j->i += 4;
        *out = ps_dyn_new_none();
        return;
    }
    if (j->i + 4 <= j->n && memcmp(j->p + j->i, "true", 4) == 0) {
        j->i += 4;
        *out = ps_dyn_new_bool(1);
        return;
    }
    if (j->i + 5 <= j->n && memcmp(j->p + j->i, "false", 5) == 0) {
        j->i += 5;
        *out = ps_dyn_new_bool(0);
        return;
    }
    /* CPython's decoder accepts the three non-numbers by default; the dyn
       arm reads them as the float values they spell. */
    if (c == 'N' && j->i + 3 <= j->n && memcmp(j->p + j->i, "NaN", 3) == 0) {
        j->i += 3;
        *out = ps_dyn_new_float(NAN);
        return;
    }
    if (c == 'I' && j->i + 8 <= j->n && memcmp(j->p + j->i, "Infinity", 8) == 0) {
        j->i += 8;
        *out = ps_dyn_new_float(INFINITY);
        return;
    }
    if (c == '-' && j->i + 9 <= j->n && memcmp(j->p + j->i, "-Infinity", 9) == 0) {
        j->i += 9;
        *out = ps_dyn_new_float(-INFINITY);
        return;
    }
    if (c == '"') {
        PsBuf buf;
        ps_parse_string(j, &buf);
        *out = ps_dyn_new_str(buf.len, buf.data);
        ps_rt_str_release(buf.data);
        return;
    }
    if (c == '[') {
        j->i++;
        PsSeq *seq = ps_seq_new(8, 0);
        ps_skip(j);
        if (j->i < j->n && j->p[j->i] == ']') {
            j->i++;
            *out = ps_dyn_new_list(seq);
            return;
        }
        for (;;) {
            PsDyn *item = NULL;
            ps_parse_dyn(j, &item);
            ps_seq_push(seq, &item);
            ps_skip(j);
            if (j->i >= j->n || (j->p[j->i] != ',' && j->p[j->i] != ']')) {
                ps_json_fail_at(j, "Expecting ',' delimiter", j->i);
            }
            if (j->p[j->i] == ']') {
                j->i++;
                break;
            }
            int64_t comma = j->i;
            j->i++;
            ps_skip(j);
            if (j->i < j->n && j->p[j->i] == ']') {
                ps_json_fail_at(j, "Illegal trailing comma before end of array", comma);
            }
        }
        *out = ps_dyn_new_list(seq);
        return;
    }
    if (c == '{') {
        j->i++;
        PsMap *map = ps_map_new(2, 16, 8, 0);
        ps_skip(j);
        if (j->i < j->n && j->p[j->i] == '}') {
            j->i++;
            *out = ps_dyn_new_dict(map);
            return;
        }
        for (;;) {
            ps_skip(j);
            if (j->i >= j->n || j->p[j->i] != '"') {
                ps_json_fail_at(j, "Expecting property name enclosed in double quotes", j->i);
            }
            PsBuf key;
            ps_parse_string(j, &key);
            ps_skip(j);
            if (j->i >= j->n || j->p[j->i] != ':') {
                ps_json_fail_at(j, "Expecting ':' delimiter", j->i);
            }
            j->i++;
            PsDyn *item = NULL;
            ps_parse_dyn(j, &item);
            ps_map_put(map, &key, &item);
            ps_skip(j);
            if (j->i >= j->n || (j->p[j->i] != ',' && j->p[j->i] != '}')) {
                ps_json_fail_at(j, "Expecting ',' delimiter", j->i);
            }
            if (j->p[j->i] == '}') {
                j->i++;
                break;
            }
            int64_t comma = j->i;
            j->i++;
            ps_skip(j);
            if (j->i < j->n && j->p[j->i] == '}') {
                ps_json_fail_at(j, "Illegal trailing comma before end of object", comma);
            }
        }
        *out = ps_dyn_new_dict(map);
        return;
    }
    if (c == '-' || (c >= '0' && c <= '9')) {
        ps_parse_dyn_number(j, out);
        return;
    }
    ps_json_fail_at(j, "Expecting value", j->i);
}

void ps_json_loads_dyn(int64_t n, char *p, void *out) {
    PsJson j = {p, n, 0, NULL};
    PsDyn *v = NULL;
    ps_parse_dyn(&j, &v);
    ps_skip(&j);
    if (j.i != j.n) {
        ps_json_fail_at(&j, "Extra data", j.i);
    }
    memcpy(out, &v, sizeof v);
}

/* The dump side walks the tagged tree and writes each arm by its tag, so
   json.dumps of a dynamic value round-trips what loads built. The float
   arm rides the same repr writer the typed path uses, and the flag word is
   the typed writer's (sort keys, indent width, compact). The sorted order
   is the same insertion sort over the map's dense rows the typed dict arm
   runs. */

static void ps_dump_dyn_cell(const PsDyn *v, PsGrow *g, int32_t indent, int32_t level, int32_t sort_keys, int32_t compact, int32_t compact_colon, int32_t raw) {
    if (v == NULL || v->tag == PS_DYN_NONE) {
        ps_grow_add(g, "null", 4);
        return;
    }
    if (v->tag == PS_DYN_BOOL) {
        if (v->i) {
            ps_grow_add(g, "true", 4);
        } else {
            ps_grow_add(g, "false", 5);
        }
        return;
    }
    if (v->tag == PS_DYN_INT) {
        char tmp[32];
        int wrote = snprintf(tmp, sizeof tmp, "%lld", (long long)v->i);
        if (wrote < 0) {
            ps_json_fail("cannot format JSON integer");
        }
        ps_grow_add(g, tmp, wrote);
        return;
    }
    if (v->tag == PS_DYN_FLOAT) {
        double f;
        memcpy(&f, &v->i, sizeof f);
        ps_dump_float(f, g);
        return;
    }
    if (v->tag == PS_DYN_STR) {
        ps_dump_str_raw(v->b, g, raw);
        return;
    }
    if (v->tag == PS_DYN_LIST) {
        PsSeq *seq = (PsSeq *)v->p;
        ps_grow_byte(g, '[');
        if (seq->len == 0) {
            ps_grow_byte(g, ']');
            return;
        }
        for (int64_t i = 0; i < seq->len; i++) {
            if (i > 0) {
                ps_grow_byte(g, ',');
                if (!indent && !compact) {
                    ps_grow_byte(g, ' ');
                }
            }
            if (indent) {
                ps_dump_pad(g, indent, level + 1);
            }
            PsDyn *item = NULL;
            memcpy(&item, (char *)seq->data + (size_t)i * (size_t)seq->elem, sizeof item);
            ps_dump_dyn_cell(item, g, indent, level + 1, sort_keys, compact, compact_colon, raw);
        }
        if (indent) {
            ps_dump_pad(g, indent, level);
        }
        ps_grow_byte(g, ']');
        return;
    }
    if (v->tag == PS_DYN_DICT) {
        PsMap *map = (PsMap *)v->p;
        int64_t n = ps_map_len(map);
        int64_t *order = NULL;
        if (sort_keys && n > 1) {
            order = malloc((size_t)n * sizeof(int64_t));
            if (order == NULL) {
                abort();
            }
            for (int64_t i = 0; i < n; i++) {
                order[i] = i;
            }
            for (int64_t i = 1; i < n; i++) {
                int64_t take = order[i];
                int64_t j = i - 1;
                PsBuf key;
                ps_map_key_at(map, take, &key);
                while (j >= 0) {
                    PsBuf prev;
                    ps_map_key_at(map, order[j], &prev);
                    size_t cmp_len = (size_t)(key.len < prev.len ? key.len : prev.len);
                    int cmp = memcmp(key.data, prev.data, cmp_len);
                    if (cmp > 0 || (cmp == 0 && key.len >= prev.len)) {
                        break;
                    }
                    order[j + 1] = order[j];
                    j -= 1;
                }
                order[j + 1] = take;
            }
        }
        ps_grow_byte(g, '{');
        if (n == 0) {
            ps_grow_byte(g, '}');
            free(order);
            return;
        }
        char *key = malloc((size_t)map->key_size);
        if (key == NULL) {
            abort();
        }
        for (int64_t i = 0; i < n; i++) {
            int64_t at = order ? order[i] : i;
            if (i > 0) {
                ps_grow_byte(g, ',');
                if (!indent && !compact) {
                    ps_grow_byte(g, ' ');
                }
            }
            if (indent) {
                ps_dump_pad(g, indent, level + 1);
            }
            ps_map_key_at(map, at, key);
            PsBuf kb;
            memcpy(&kb, key, sizeof kb);
            ps_dump_str_raw(kb, g, raw);
            ps_grow_byte(g, ':');
            if (!compact || (indent && !compact_colon)) {
                ps_grow_byte(g, ' ');
            }
            PsDyn *item = NULL;
            ps_map_val_at(map, at, &item);
            ps_dump_dyn_cell(item, g, indent, level + 1, sort_keys, compact, compact_colon, raw);
        }
        free(key);
        if (indent) {
            ps_dump_pad(g, indent, level);
        }
        ps_grow_byte(g, '}');
        free(order);
        return;
    }
    ps_json_fail("JSON type is not lowered");
}

void ps_json_dumps_dyn_opts(const PsDyn *v, int32_t flags, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    int32_t indent = (flags >> 8) & 0xff;
    int32_t sort_keys = flags & PS_JSON_SORT_KEYS;
    int32_t compact = flags & PS_JSON_COMPACT;
    int32_t compact_colon = flags & PS_JSON_COMPACT_COLON;
    int32_t raw = flags & PS_JSON_RAW_UTF8;
    ps_dump_dyn_cell(v, &g, indent, 0, sort_keys, compact, compact_colon, raw);
    ps_grow_finish_str(&g, out);
}

void ps_json_dumps_dyn(const PsDyn *v, PsBuf *out) {
    ps_json_dumps_dyn_opts(v, 0, out);
}
