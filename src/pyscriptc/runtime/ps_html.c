/* html.unescape: the HTML5 character-reference expansion.

The scan mirrors CPython's html/__init__.py exactly: the reference regex is
`&(#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[^\t\n\f <&#;]{1,32};?)`, a named reference
first looks up the whole match and then its longest prefix in the html5
table, and a numeric reference maps through the standard's invalid-charref
and invalid-codepoint rules before it encodes as UTF-8.
*/

#include "ps_rt.h"

#include <stdint.h>
#include <string.h>

typedef struct {
    const char *name;
    uint8_t nlen;
    const char *utf8;
    uint8_t ulen;
} PsHtmlEnt;

#include "ps_html_entities.h"

/* Names are ASCII and the table sorts byte-wise, so binary search answers
   exact lookups; the caller probes prefixes for the longest-match rule. */
static const PsHtmlEnt *html_lookup(const char *name, int len) {
    int lo = 0;
    int hi = PS_HTML5_COUNT - 1;
    while (lo <= hi) {
        int mid = lo + (hi - lo) / 2;
        const PsHtmlEnt *ent = &PS_HTML5[mid];
        int n = len < ent->nlen ? len : ent->nlen;
        int cmp = memcmp(name, ent->name, n);
        if (cmp == 0) {
            cmp = len - ent->nlen;
        }
        if (cmp == 0) {
            return ent;
        }
        if (cmp < 0) {
            hi = mid - 1;
        } else {
            lo = mid + 1;
        }
    }
    return 0;
}

static void grow_cp(PsGrow *g, unsigned int cp) {
    if (cp < 0x80) {
        ps_grow_byte(g, (unsigned char)cp);
    } else if (cp < 0x800) {
        ps_grow_byte(g, (unsigned char)(0xC0 | (cp >> 6)));
        ps_grow_byte(g, (unsigned char)(0x80 | (cp & 0x3F)));
    } else if (cp < 0x10000) {
        ps_grow_byte(g, (unsigned char)(0xE0 | (cp >> 12)));
        ps_grow_byte(g, (unsigned char)(0x80 | ((cp >> 6) & 0x3F)));
        ps_grow_byte(g, (unsigned char)(0x80 | (cp & 0x3F)));
    } else {
        ps_grow_byte(g, (unsigned char)(0xF0 | (cp >> 18)));
        ps_grow_byte(g, (unsigned char)(0x80 | ((cp >> 12) & 0x3F)));
        ps_grow_byte(g, (unsigned char)(0x80 | ((cp >> 6) & 0x3F)));
        ps_grow_byte(g, (unsigned char)(0x80 | (cp & 0x3F)));
    }
}

/* The standard's replacement table for the C0/C1 numeric references. -1
   entries have no override and fall through to the codepoint rules. */
static int invalid_charref(unsigned int num) {
    static const int c1[32] = {
        0x20AC, 0x81, 0x201A, 0x0192, 0x201E, 0x2026, 0x2020, 0x2021,
        0x02C6, 0x2030, 0x0160, 0x2039, 0x0152, 0x8D, 0x017D, 0x8F,
        0x90, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2013, 0x2014,
        0x02DC, 0x2122, 0x0161, 0x203A, 0x0153, 0x9D, 0x017E, 0x0178,
    };
    if (num == 0x00) {
        return 0xFFFD;
    }
    if (num == 0x0D) {
        return 0x0D;
    }
    if (num >= 0x80 && num <= 0x9F) {
        return c1[num - 0x80];
    }
    return -1;
}

static int invalid_codepoint(unsigned int num) {
    if (num >= 0x1 && num <= 0x8) {
        return 1;
    }
    if (num >= 0xE && num <= 0x1F) {
        return 1;
    }
    if (num >= 0x7F && num <= 0x9F) {
        return 1;
    }
    if (num >= 0xFDD0 && num <= 0xFDEF) {
        return 1;
    }
    if (num == 0xB) {
        return 1;
    }
    if ((num & 0xFFFE) == 0xFFFE && num <= 0x10FFFF) {
        /* 0xFFFE/0xFFFF of every plane, the pair the standard names. */
        return 1;
    }
    return 0;
}

static void replace_numeric(PsGrow *g, const char *s, int len) {
    /* s is the matched reference text without the '&': '#' digits, or '#x'
       hex digits, with the optional trailing semicolon still on. */
    int i = 1;
    int base = 10;
    if (i < len && (s[i] == 'x' || s[i] == 'X')) {
        base = 16;
        i++;
    }
    unsigned int num = 0;
    for (; i < len; i++) {
        char c = s[i];
        if (c == ';') {
            continue;
        }
        int digit;
        if (c >= '0' && c <= '9') {
            digit = c - '0';
        } else if (c >= 'a' && c <= 'f') {
            digit = c - 'a' + 10;
        } else {
            digit = c - 'A' + 10;
        }
        /* Past the Unicode ceiling every answer is U+FFFD, so the parse
           saturates instead of overflowing. */
        if (num <= 0x110000) {
            num = num * base + (unsigned int)digit;
            if (num > 0x110000) {
                num = 0x110001;
            }
        }
    }
    int mapped = invalid_charref(num);
    if (mapped >= 0) {
        grow_cp(g, (unsigned int)mapped);
        return;
    }
    if ((num >= 0xD800 && num <= 0xDFFF) || num > 0x10FFFF) {
        grow_cp(g, 0xFFFD);
        return;
    }
    if (invalid_codepoint(num)) {
        return;
    }
    grow_cp(g, num);
}

static int named_char(int c) {
    /* The reference body character class: anything but these. */
    return c != '\t' && c != '\n' && c != '\f' && c != ' ' && c != '<' && c != '&' && c != '#'
        && c != ';';
}

static int hex_digit(int c) {
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
}

/* The reference at `at` (the byte after '&'), or 0 when none matches. On a
   match the return is the byte count of the reference text; `kind` answers
   1 for numeric and 0 for named, mirroring the regex alternation. */
static int match_ref(const char *at, int64_t avail, int *kind) {
    if (avail >= 2 && at[0] == '#') {
        int i = 1;
        if (i < avail && (at[i] == 'x' || at[i] == 'X')) {
            i++;
            int start = i;
            while (i < avail && hex_digit(at[i])) {
                i++;
            }
            if (i == start) {
                return 0;
            }
        } else {
            int start = i;
            while (i < avail && at[i] >= '0' && at[i] <= '9') {
                i++;
            }
            if (i == start) {
                return 0;
            }
        }
        if (i < avail && at[i] == ';') {
            i++;
        }
        *kind = 1;
        return i;
    }
    int i = 0;
    while (i < avail && i < 32 && named_char((unsigned char)at[i])) {
        i++;
    }
    if (i == 0) {
        return 0;
    }
    if (i < avail && at[i] == ';') {
        i++;
    }
    *kind = 0;
    return i;
}

void ps_html_unescape(int64_t len, const char *data, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    int64_t i = 0;
    while (i < len) {
        const char *amp = memchr(data + i, '&', len - i);
        if (amp == 0) {
            ps_grow_add(&g, data + i, len - i);
            break;
        }
        int64_t pos = amp - data;
        ps_grow_add(&g, data + i, pos - i);
        int kind = 0;
        int rlen = match_ref(amp + 1, len - pos - 1, &kind);
        if (rlen == 0) {
            ps_grow_byte(&g, '&');
            i = pos + 1;
            continue;
        }
        const char *ref = amp + 1;
        if (kind == 1) {
            replace_numeric(&g, ref, rlen);
        } else {
            const PsHtmlEnt *ent = html_lookup(ref, rlen);
            if (ent != 0) {
                ps_grow_add(&g, ent->utf8, ent->ulen);
            } else {
                /* The longest prefix in the table wins the expansion and the
                   remainder of the reference passes through literally. */
                int x;
                for (x = rlen - 1; x >= 2; x--) {
                    ent = html_lookup(ref, x);
                    if (ent != 0) {
                        break;
                    }
                }
                if (ent != 0 && x >= 2) {
                    ps_grow_add(&g, ent->utf8, ent->ulen);
                    ps_grow_add(&g, ref + x, rlen - x);
                } else {
                    ps_grow_byte(&g, '&');
                    ps_grow_add(&g, ref, rlen);
                }
            }
        }
        i = pos + 1 + rlen;
    }
    ps_grow_finish_str(&g, out);
}
