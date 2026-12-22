/* datetime.date, datetime.datetime, datetime.time, and timedelta.

Field order matches the synthetic classes: Date is year, month, day.
DateTime adds hour, minute, second, microsecond. TimeDelta is days, seconds,
microseconds, normalized the way CPython normalizes them.
*/

#include "ps_rt.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    uint64_t rc;
    int64_t year;
    int64_t month;
    int64_t day;
} PsDate;

/* The timezone offset in minutes, PS_TZ_NAIVE when the datetime is naive.
   Valid fixed offsets sit strictly inside +-1440, so the sentinel cannot
   collide with a real offset. Aware arithmetic and comparison semantics
   arrive step by step (issue #1819); the field is representation-only here. */
#define PS_TZ_NAIVE (-10000)

typedef struct {
    uint64_t rc;
    int64_t year;
    int64_t month;
    int64_t day;
    int64_t hour;
    int64_t minute;
    int64_t second;
    int64_t microsecond;
    int64_t tzoff;
} PsDateTime;

typedef struct {
    uint64_t rc;
    int64_t hour;
    int64_t minute;
    int64_t second;
    int64_t microsecond;
} PsTod;

typedef struct {
    uint64_t rc;
    int64_t days;
    int64_t seconds;
    int64_t microseconds;
} PsDelta;

/* datetime.timezone: a fixed offset in minutes. UTC is offset zero; the
   aware arithmetic reads the datetime's own tzoff copy, so the object only
   carries the construction value. */
typedef struct {
    uint64_t rc;
    int64_t offset;
} PsTimeZone;

static const int64_t PS_DAY_US = 86400000000LL;

static int ps_leap(int64_t year) {
    return (year % 4 == 0) && (year % 100 != 0 || year % 400 == 0);
}

static int ps_valid_ymd(int64_t y, int64_t m, int64_t d) {
    static const int mdays[] = {0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    int dim;
    if (y < 1 || y > 9999 || m < 1 || m > 12 || d < 1) {
        return 0;
    }
    dim = mdays[m];
    if (m == 2 && ps_leap(y)) {
        dim = 29;
    }
    return d <= dim;
}

static int64_t ps_ymd_ord(int64_t y, int64_t m, int64_t d) {
    static const int before[] = {0, 0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334};
    int64_t y1 = y - 1;
    int64_t days = before[m];
    if (m > 2 && ps_leap(y)) {
        days += 1;
    }
    return y1 * 365 + y1 / 4 - y1 / 100 + y1 / 400 + days + d;
}

static void ps_ord_ymd(int64_t ordinal, int64_t *year, int64_t *month, int64_t *day) {
    static const int mdays[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    int64_t n = ordinal - 1;
    int64_t n400 = n / 146097;
    int64_t n100;
    int64_t n4;
    int64_t n1;
    int leap;
    int m;
    n %= 146097;
    n100 = n / 36524;
    n %= 36524;
    n4 = n / 1461;
    n %= 1461;
    n1 = n / 365;
    n %= 365;
    *year = n400 * 400 + n100 * 100 + n4 * 4 + n1 + 1;
    if (n1 == 4 || n100 == 4) {
        *year -= 1;
        *month = 12;
        *day = 31;
        return;
    }
    leap = n1 == 3 && (n4 != 24 || n100 == 3);
    for (m = 1; m <= 12; m++) {
        int dim = mdays[m - 1];
        if (m == 2 && leap) {
            dim += 1;
        }
        if (n < dim) {
            *month = m;
            *day = n + 1;
            return;
        }
        n -= dim;
    }
    ps_raise_cstr(PS_VALUE, "date out of range");
}

static void ps_put_ord(int64_t ordinal, PsDate *out) {
    int64_t max_ord = ps_ymd_ord(9999, 12, 31);
    if (ordinal < 1 || ordinal > max_ord) {
        ps_raise_cstr(PS_VALUE, "date out of range");
    }
    ps_ord_ymd(ordinal, &out->year, &out->month, &out->day);
}

static void ps_pad(char *dst, int width, int64_t value) {
    int i;
    for (i = width - 1; i >= 0; i--) {
        dst[i] = (char)('0' + (value % 10));
        value /= 10;
    }
}

static void ps_iso_date(int64_t y, int64_t m, int64_t d, PsBuf *out) {
    char buf[16];
    ps_pad(buf, 4, y);
    buf[4] = '-';
    ps_pad(buf + 5, 2, m);
    buf[7] = '-';
    ps_pad(buf + 8, 2, d);
    ps_buf_copy(out, buf, 10);
}

static void ps_iso_tod(int64_t h, int64_t m, int64_t s, int64_t us, PsBuf *out) {
    char buf[24];
    int n = 8;
    ps_pad(buf, 2, h);
    buf[2] = ':';
    ps_pad(buf + 3, 2, m);
    buf[5] = ':';
    ps_pad(buf + 6, 2, s);
    if (us != 0) {
        buf[8] = '.';
        ps_pad(buf + 9, 6, us);
        n = 15;
    }
    ps_buf_copy(out, buf, n);
}

static int ps_digits(const char *s, int64_t n, int64_t at, int width, int64_t *out) {
    int64_t value = 0;
    int i;
    if (at + width > n) {
        return 0;
    }
    for (i = 0; i < width; i++) {
        char c = s[at + i];
        if (c < '0' || c > '9') {
            return 0;
        }
        value = value * 10 + (c - '0');
    }
    *out = value;
    return 1;
}

static void ps_delta_norm(__int128 us, PsDelta *out) {
    __int128 day;
    __int128 rem;
    day = us / PS_DAY_US;
    rem = us - day * PS_DAY_US;
    if (rem < 0) {
        rem += PS_DAY_US;
        day -= 1;
    }
    if (day > INT64_MAX || day < INT64_MIN) {
        ps_raise_cstr(PS_OVERFLOW, "timedelta out of range");
    }
    out->days = (int64_t)day;
    out->seconds = (int64_t)(rem / 1000000);
    out->microseconds = (int64_t)(rem % 1000000);
}

static __int128 ps_delta_us(const PsDelta *d) {
    return (__int128)d->days * PS_DAY_US + (__int128)d->seconds * 1000000 + d->microseconds;
}

void ps_date_ymd(int64_t y, int64_t m, int64_t d, PsDate *out) {
    if (!ps_valid_ymd(y, m, d)) {
        ps_raise_cstr(PS_VALUE, "date out of range");
    }
    out->year = y;
    out->month = m;
    out->day = d;
}

void ps_date_today(PsDate *out) {
    /* Filled by ps_time via a local date. Implemented here with time.h. */
    extern void ps_date_today_fill(PsDate *out);
    ps_date_today_fill(out);
}

void ps_date_fromiso(int64_t n, const char *s, PsDate *out) {
    int64_t y, m, d;
    if (n != 10 || s[4] != '-' || s[7] != '-' || !ps_digits(s, n, 0, 4, &y) || !ps_digits(s, n, 5, 2, &m) ||
        !ps_digits(s, n, 8, 2, &d)) {
        ps_raise_cstr(PS_VALUE, "invalid isoformat date");
    }
    ps_date_ymd(y, m, d, out);
}

void ps_date_fromord(int64_t ordinal, PsDate *out) { ps_put_ord(ordinal, out); }

void ps_date_iso(PsDate *d, PsBuf *out) { ps_iso_date(d->year, d->month, d->day, out); }

int64_t ps_date_ord(PsDate *d) { return ps_ymd_ord(d->year, d->month, d->day); }

int64_t ps_date_weekday(PsDate *d) { return (ps_ymd_ord(d->year, d->month, d->day) + 6) % 7; }

int32_t ps_calendar_isleap(int64_t year) {
    return ((year % 4 == 0) && (year % 100 != 0 || year % 400 == 0)) ? 1 : 0;
}

int64_t ps_calendar_leapdays(int64_t y1, int64_t y2) {
    y1--;
    y2--;
    return (y2 / 4 - y1 / 4) - (y2 / 100 - y1 / 100) + (y2 / 400 - y1 / 400);
}

int64_t ps_calendar_weekday(int64_t year, int64_t month, int64_t day) {
    return (ps_ymd_ord(year, month, day) + 6) % 7;
}

void ps_date_add(PsDate *d, PsDelta *delta, int32_t sign, PsDate *out) {
    int64_t ord = ps_ymd_ord(d->year, d->month, d->day);
    __int128 days = delta->days;
    __int128 sum;
    if (sign < 0) {
        days = -days;
    }
    sum = (__int128)ord + days;
    if (sum < 1 || sum > ps_ymd_ord(9999, 12, 31)) {
        ps_raise_cstr(PS_VALUE, "date out of range");
    }
    ps_put_ord((int64_t)sum, out);
}

void ps_date_diff(PsDate *a, PsDate *b, PsDelta *out) {
    out->days = ps_ymd_ord(a->year, a->month, a->day) - ps_ymd_ord(b->year, b->month, b->day);
    out->seconds = 0;
    out->microseconds = 0;
}

static void ps_check_tod(int64_t h, int64_t mi, int64_t s, int64_t us) {
    if (h < 0 || h > 23 || mi < 0 || mi > 59 || s < 0 || s > 59 || us < 0 || us > 999999) {
        ps_raise_cstr(PS_VALUE, "time out of range");
    }
}

void ps_dt_new(int64_t y, int64_t m, int64_t d, int64_t h, int64_t mi, int64_t s, int64_t us, PsDateTime *out) {
    if (!ps_valid_ymd(y, m, d)) {
        ps_raise_cstr(PS_VALUE, "date out of range");
    }
    ps_check_tod(h, mi, s, us);
    out->year = y;
    out->month = m;
    out->day = d;
    out->hour = h;
    out->minute = mi;
    out->second = s;
    out->microsecond = us;
    out->tzoff = PS_TZ_NAIVE;
}

void ps_dt_now_tz(PsTimeZone *tz, PsDateTime *out) {
    extern void ps_dt_now_tz_fill(int64_t offset, PsDateTime *out);
    ps_dt_now_tz_fill(tz->offset, out);
}

void ps_dt_now(PsDateTime *out) {
    extern void ps_dt_now_fill(PsDateTime *out);
    ps_dt_now_fill(out);
}

void ps_dt_utcnow(PsDateTime *out) {
    extern void ps_dt_utcnow_fill(PsDateTime *out);
    ps_dt_utcnow_fill(out);
}

void ps_dt_fromtimestamp(double ts, PsDateTime *out) {
    extern void ps_dt_fromtimestamp_fill(double ts, PsDateTime *out);
    ps_dt_fromtimestamp_fill(ts, out);
}

void ps_dt_fromtimestamp_tz(double ts, PsTimeZone *tz, PsDateTime *out) {
    extern void ps_dt_fromtimestamp_tz_fill(double ts, int64_t offset, PsDateTime *out);
    ps_dt_fromtimestamp_tz_fill(ts, tz->offset, out);
}

void ps_date_fromtimestamp(double ts, PsDate *out) {
    extern void ps_date_fromtimestamp_fill(double ts, PsDate *out);
    ps_date_fromtimestamp_fill(ts, out);
}

void ps_dt_fromiso(int64_t n, const char *s, PsDateTime *out) {
    int64_t y, m, d, h = 0, mi = 0, sec = 0, us = 0;
    int64_t base = n;
    int64_t tzoff = PS_TZ_NAIVE;
    /* The aware shapes (issue #1819): a `Z` or a +-HH:MM suffix after the
       19- or 26-character wall reading. CPython accepts both since 3.11. */
    if (n > 19 && s[n - 1] == 'Z') {
        tzoff = 0;
        base = n - 1;
    } else if (n == 25 || n == 32) {
        int64_t oh, om;
        char signc = s[n - 6];
        if ((signc == '+' || signc == '-') && s[n - 3] == ':' && ps_digits(s, n, n - 5, 2, &oh) &&
            ps_digits(s, n, n - 2, 2, &om)) {
            tzoff = oh * 60 + om;
            if (signc == '-') {
                tzoff = -tzoff;
            }
            base = n - 6;
        }
    }
    n = base;
    if (n != 10 && n != 19 && n != 26) {
        ps_raise_cstr(PS_VALUE, "invalid isoformat datetime");
    }
    if (s[4] != '-' || s[7] != '-' || !ps_digits(s, n, 0, 4, &y) || !ps_digits(s, n, 5, 2, &m) ||
        !ps_digits(s, n, 8, 2, &d)) {
        ps_raise_cstr(PS_VALUE, "invalid isoformat datetime");
    }
    if (n >= 19) {
        if ((s[10] != 'T' && s[10] != ' ') || s[13] != ':' || s[16] != ':' || !ps_digits(s, n, 11, 2, &h) ||
            !ps_digits(s, n, 14, 2, &mi) || !ps_digits(s, n, 17, 2, &sec)) {
            ps_raise_cstr(PS_VALUE, "invalid isoformat datetime");
        }
    }
    if (n == 26) {
        if (s[19] != '.' || !ps_digits(s, n, 20, 6, &us)) {
            ps_raise_cstr(PS_VALUE, "invalid isoformat datetime");
        }
    }
    ps_dt_new(y, m, d, h, mi, sec, us, out);
    out->tzoff = tzoff;
}

static void ps_dt_iso_sep(PsDateTime *d, char sep, PsBuf *out) {
    char buf[40];
    int n = 19;
    ps_pad(buf, 4, d->year);
    buf[4] = '-';
    ps_pad(buf + 5, 2, d->month);
    buf[7] = '-';
    ps_pad(buf + 8, 2, d->day);
    buf[10] = sep;
    ps_pad(buf + 11, 2, d->hour);
    buf[13] = ':';
    ps_pad(buf + 14, 2, d->minute);
    buf[16] = ':';
    ps_pad(buf + 17, 2, d->second);
    if (d->microsecond != 0) {
        buf[19] = '.';
        ps_pad(buf + 20, 6, d->microsecond);
        n = 26;
    }
    if (d->tzoff != PS_TZ_NAIVE) {
        /* CPython writes the fixed offset as +HH:MM; aware isoformat keeps
           it even when the offset is zero (+00:00 for UTC, issue #1819). */
        int64_t off = d->tzoff;
        char signc = '+';
        if (off < 0) {
            signc = '-';
            off = -off;
        }
        buf[n] = signc;
        ps_pad(buf + n + 1, 2, off / 60);
        buf[n + 3] = ':';
        ps_pad(buf + n + 4, 2, off % 60);
        n += 6;
    }
    ps_buf_copy(out, buf, n);
}

void ps_dt_iso(PsDateTime *d, PsBuf *out) { ps_dt_iso_sep(d, 'T', out); }

/* str(datetime) is the isoformat with a space separator, per CPython. */
void ps_dt_str(PsDateTime *d, PsBuf *out) { ps_dt_iso_sep(d, ' ', out); }

/* str(timedelta): CPython's `[+]D day[s], H:MM:SS[.ffffff]` spelling, days
   plural unless exactly 1 or -1, the clock fields zero-padded, the
   microseconds appended as six digits only when nonzero. The normalized
   representation (floor division, seconds and microseconds non-negative)
   does the sign work already: a negative duration is a negative day count
   plus a positive remainder. */
void ps_td_str(PsDelta *d, PsBuf *out) {
    char buf[80];
    int n = 0;
    int64_t days = d->days;
    int64_t rem;
    int64_t h;
    int64_t m;
    int64_t s;
    if (days != 0) {
        int64_t v = days;
        char tmp[24];
        int tn = 0;
        int neg = 0;
        if (v < 0) {
            neg = 1;
            v = -v;
        }
        while (v != 0 || tn == 0) {
            tmp[tn++] = (char)('0' + (v % 10));
            v /= 10;
        }
        if (neg) {
            buf[n++] = '-';
        }
        while (tn > 0) {
            buf[n++] = tmp[--tn];
        }
        buf[n++] = ' ';
        buf[n++] = 'd';
        buf[n++] = 'a';
        buf[n++] = 'y';
        if (days != 1 && days != -1) {
            buf[n++] = 's';
        }
        buf[n++] = ',';
        buf[n++] = ' ';
    }
    rem = d->seconds;
    h = rem / 3600;
    m = (rem / 60) % 60;
    s = rem % 60;
    /* The hours are not zero-padded in CPython's spelling, only the
       minutes and seconds are. */
    if (h >= 10) {
        buf[n++] = (char)('0' + (h / 10) % 10);
    }
    buf[n++] = (char)('0' + (h % 10));
    buf[n++] = ':';
    ps_pad(buf + n, 2, m);
    n += 2;
    buf[n++] = ':';
    ps_pad(buf + n, 2, s);
    n += 2;
    if (d->microseconds != 0) {
        buf[n++] = '.';
        ps_pad(buf + n, 6, d->microseconds);
        n += 6;
    }
    ps_buf_copy(out, buf, n);
}

void ps_dt_date(PsDateTime *d, PsDate *out) { ps_date_ymd(d->year, d->month, d->day, out); }

void ps_date_min(PsDate *out) {
    out->year = 1;
    out->month = 1;
    out->day = 1;
}

void ps_date_max(PsDate *out) {
    out->year = 9999;
    out->month = 12;
    out->day = 31;
}

void ps_dt_min(PsDateTime *out) {
    out->year = 1;
    out->month = 1;
    out->day = 1;
    out->hour = 0;
    out->minute = 0;
    out->second = 0;
    out->microsecond = 0;
    out->tzoff = PS_TZ_NAIVE;
}

void ps_dt_max(PsDateTime *out) {
    out->year = 9999;
    out->month = 12;
    out->day = 31;
    out->hour = 23;
    out->minute = 59;
    out->second = 59;
    out->microsecond = 999999;
    out->tzoff = PS_TZ_NAIVE;
}

/* The fixed-offset constructor: CPython bounds the offset strictly inside
   +-24 hours. The timedelta carries microseconds; whole minutes are the
   floor of the subset (CPython allows seconds too, but the representation
   here is minutes - a sub-minute offset fences at construction). */
void ps_tz_new(PsDelta *delta, PsTimeZone *out) {
    __int128 us = ps_delta_us(delta);
    int64_t minutes;
    if (us % (60 * 1000000) != 0) {
        ps_raise_cstr(PS_VALUE, "timezone offset must be a whole number of minutes");
    }
    minutes = (int64_t)(us / (60 * 1000000));
    if (minutes <= -1440 || minutes >= 1440) {
        ps_raise_cstr(PS_VALUE, "timezone offset must be strictly between -24 and +24 hours");
    }
    out->offset = minutes;
}

void ps_tz_utc(PsTimeZone *out) { out->offset = 0; }

/* str(timezone): `UTC` for the zero offset, else `UTC+HH:MM[:SS]` with the
   sign of the offset and the seconds field only when nonzero - CPython's
   spelling exactly. */
void ps_tz_str(PsTimeZone *tz, PsBuf *out) {
    char buf[32];
    int n = 0;
    int64_t off = tz->offset;
    int64_t h;
    int64_t m;
    int64_t s;
    buf[n++] = 'U';
    buf[n++] = 'T';
    buf[n++] = 'C';
    if (off == 0) {
        ps_buf_copy(out, buf, n);
        return;
    }
    if (off < 0) {
        buf[n++] = '-';
        off = -off;
    } else {
        buf[n++] = '+';
    }
    /* The record carries minutes (ps_tz_new raises for a sub-minute
       offset); widening it to seconds later turns the seconds field on
       without a format change. */
    off = off * 60;
    h = off / 3600;
    m = (off / 60) % 60;
    s = off % 60;
    ps_pad(buf + n, 2, h);
    n += 2;
    buf[n++] = ':';
    ps_pad(buf + n, 2, m);
    n += 2;
    if (s != 0) {
        buf[n++] = ':';
        ps_pad(buf + n, 2, s);
        n += 2;
    }
    ps_buf_copy(out, buf, n);
}

void ps_dt_combine(PsDate *d, PsTod *t, PsDateTime *out) {
    ps_dt_new(d->year, d->month, d->day, t->hour, t->minute, t->second, t->microsecond, out);
}

/* ps_dtparse.c owns the parser; the entry point keeps the ABI shape: the
   text comes first, the format second, like the Python call. */
void ps_dt_strptime(int64_t flen, const char *fmt, int64_t n, const char *text, PsDateTime *out);

void ps_dt_strptime_entry(int64_t n, const char *text, int64_t flen, const char *fmt, PsDateTime *out) {
    ps_dt_strptime(flen, fmt, n, text, out);
}

double ps_dt_timestamp(PsDateTime *d) {
    /* A naive datetime is read as local time, like CPython. An aware one
       carries the wall reading of its fixed offset: the POSIX stamp is the
       UTC calendar reading minus the offset, and no local-time question is
       asked at all (issue #1819). */
    struct tm tm;
    time_t t;
    tm.tm_year = (int)(d->year - 1900);
    tm.tm_mon = (int)(d->month - 1);
    tm.tm_mday = (int)d->day;
    tm.tm_hour = (int)d->hour;
    tm.tm_min = (int)d->minute;
    tm.tm_sec = (int)d->second;
    tm.tm_isdst = -1;
    if (d->tzoff != PS_TZ_NAIVE) {
        int64_t ord = ps_ymd_ord(d->year, d->month, d->day) - ps_ymd_ord(1970, 1, 1);
        double secs = (double)ord * 86400.0 + (double)(d->hour * 3600 + d->minute * 60 + d->second)
                      - (double)d->tzoff * 60.0;
        return secs + (double)d->microsecond / 1000000.0;
    }
    t = mktime(&tm);
    if (t == (time_t)-1) {
        ps_raise_cstr(PS_VALUE, "timestamp out of range");
    }
    return (double)t + (double)d->microsecond / 1000000.0;
}

/* datetime.replace: a copy with the keyword fields overridden (issue
   #1819). A negative override keeps the receiver's field - every valid
   field value is non-negative, so the sentinel cannot collide. The tzoff
   question is the lowering's: it picks the keep, strip or set symbol. */
static void ps_dt_replace_fields(PsDateTime *d, int64_t y, int64_t m, int64_t dd, int64_t h, int64_t mi,
                                 int64_t s, int64_t us, PsDateTime *out) {
    *out = *d;
    if (y >= 0) out->year = y;
    if (m >= 0) out->month = m;
    if (dd >= 0) out->day = dd;
    if (h >= 0) out->hour = h;
    if (mi >= 0) out->minute = mi;
    if (s >= 0) out->second = s;
    if (us >= 0) out->microsecond = us;
    /* CPython validates the overridden combination, same as construction. */
    if (!ps_valid_ymd(out->year, out->month, out->day)) {
        ps_raise_cstr(PS_VALUE, "date out of range");
    }
    ps_check_tod(out->hour, out->minute, out->second, out->microsecond);
}

void ps_dt_replace(PsDateTime *d, int64_t y, int64_t m, int64_t dd, int64_t h, int64_t mi, int64_t s,
                   int64_t us, PsDateTime *out) {
    ps_dt_replace_fields(d, y, m, dd, h, mi, s, us, out);
}

void ps_dt_replace_strip(PsDateTime *d, int64_t y, int64_t m, int64_t dd, int64_t h, int64_t mi, int64_t s,
                         int64_t us, PsDateTime *out) {
    ps_dt_replace_fields(d, y, m, dd, h, mi, s, us, out);
    out->tzoff = PS_TZ_NAIVE;
}

void ps_dt_replace_tz(PsDateTime *d, int64_t y, int64_t m, int64_t dd, int64_t h, int64_t mi, int64_t s,
                      int64_t us, PsTimeZone *tz, PsDateTime *out) {
    ps_dt_replace_fields(d, y, m, dd, h, mi, s, us, out);
    out->tzoff = tz->offset;
}

/* astimezone renders the same instant in the target fixed offset (issue
   #1819). The stamp question is timestamp()'s - local time for naive, the
   offset arithmetic for aware - and the wall reading is the gm split of the
   stamp shifted into the target offset. */
void ps_dt_astimezone(PsDateTime *d, PsTimeZone *tz, PsDateTime *out) {
    extern void ps_dt_fromstamp_tz_fill(double stamp, int64_t offset, PsDateTime *out);
    ps_dt_fromstamp_tz_fill(ps_dt_timestamp(d), tz->offset, out);
}

void ps_dt_time(PsDateTime *d, PsTod *out) {
    ps_check_tod(d->hour, d->minute, d->second, d->microsecond);
    out->hour = d->hour;
    out->minute = d->minute;
    out->second = d->second;
    out->microsecond = d->microsecond;
}

static void ps_dt_parts(const PsDateTime *a, int64_t *ord, __int128 *us) {
    *ord = ps_ymd_ord(a->year, a->month, a->day);
    *us = (((__int128)a->hour * 3600 + a->minute * 60 + a->second) * 1000000) + a->microsecond;
}

void ps_dt_add(PsDateTime *a, PsDelta *delta, int32_t sign, PsDateTime *out) {
    int64_t ord;
    __int128 us;
    __int128 extra;
    __int128 rem;
    __int128 add = ps_delta_us(delta);
    if (sign < 0) {
        add = -add;
    }
    ps_dt_parts(a, &ord, &us);
    us += add;
    extra = us / PS_DAY_US;
    rem = us - extra * PS_DAY_US;
    if (rem < 0) {
        rem += PS_DAY_US;
        extra -= 1;
    }
    if (extra > INT64_MAX || extra < INT64_MIN || (extra > 0 && ord > INT64_MAX - (int64_t)extra) ||
        (extra < 0 && ord < (int64_t)(-extra))) {
        ps_raise_cstr(PS_VALUE, "datetime out of range");
    }
    ps_put_ord(ord + (int64_t)extra, (PsDate *)out);
    out->hour = (int64_t)(rem / 3600000000LL);
    rem %= 3600000000LL;
    out->minute = (int64_t)(rem / 60000000LL);
    rem %= 60000000LL;
    out->second = (int64_t)(rem / 1000000LL);
    out->microsecond = (int64_t)(rem % 1000000LL);
    out->tzoff = a->tzoff;
}

/* The instant of a datetime in microseconds on the ordinal scale: the wall
   reading shifted back by its fixed offset for aware values (issue #1819).
   The offset shift can cross midnight; the unnormalized sum stays monotonic
   because the ordinal term absorbs it. */
static int64_t ps_dt_instant_us(PsDateTime *d) {
    int64_t ord = ps_ymd_ord(d->year, d->month, d->day);
    int64_t us = ((int64_t)d->hour * 3600 + d->minute * 60 + d->second) * 1000000 + d->microsecond;
    if (d->tzoff != PS_TZ_NAIVE) {
        us -= d->tzoff * 60 * 1000000;
    }
    return ord * 86400000000LL + us;
}

/* CPython comparison semantics (issue #1819). Ordering comparisons of a
   naive and an aware datetime raise TypeError; equality between them is
   simply false, never an error. */
int32_t ps_dt_cmp(PsDateTime *a, PsDateTime *b) {
    int a_naive = a->tzoff == PS_TZ_NAIVE;
    int b_naive = b->tzoff == PS_TZ_NAIVE;
    int64_t ai, bi;
    if (a_naive != b_naive) {
        ps_raise_cstr(PS_TYPEERROR, "can't compare offset-naive and offset-aware datetimes");
    }
    ai = ps_dt_instant_us(a);
    bi = ps_dt_instant_us(b);
    if (ai < bi) {
        return -1;
    }
    if (ai > bi) {
        return 1;
    }
    return 0;
}

int32_t ps_dt_eqcmp(PsDateTime *a, PsDateTime *b) {
    int a_naive = a->tzoff == PS_TZ_NAIVE;
    int b_naive = b->tzoff == PS_TZ_NAIVE;
    int64_t ai, bi;
    if (a_naive != b_naive) {
        return 1;
    }
    ai = ps_dt_instant_us(a);
    bi = ps_dt_instant_us(b);
    if (ai < bi) {
        return -1;
    }
    if (ai > bi) {
        return 1;
    }
    return 0;
}

void ps_dt_diff(PsDateTime *a, PsDateTime *b, PsDelta *out) {
    int a_naive = a->tzoff == PS_TZ_NAIVE;
    int b_naive = b->tzoff == PS_TZ_NAIVE;
    int64_t oa, ob;
    __int128 ua, ub;
    if (a_naive != b_naive) {
        ps_raise_cstr(PS_TYPEERROR, "can't subtract offset-naive and offset-aware datetimes");
    }
    ps_dt_parts(a, &oa, &ua);
    ps_dt_parts(b, &ob, &ub);
    if (!a_naive) {
        ua -= (__int128)a->tzoff * 60 * 1000000;
        ub -= (__int128)b->tzoff * 60 * 1000000;
    }
    ps_delta_norm(((__int128)oa - ob) * PS_DAY_US + (ua - ub), out);
}

void ps_tod_new(int64_t h, int64_t mi, int64_t s, int64_t us, PsTod *out) {
    ps_check_tod(h, mi, s, us);
    out->hour = h;
    out->minute = mi;
    out->second = s;
    out->microsecond = us;
}

void ps_tod_iso(PsTod *t, PsBuf *out) { ps_iso_tod(t->hour, t->minute, t->second, t->microsecond, out); }

void ps_delta_new(int64_t days, int64_t seconds, int64_t microseconds, PsDelta *out) {
    ps_delta_norm((__int128)days * PS_DAY_US + (__int128)seconds * 1000000 + microseconds, out);
}

void ps_delta_neg(PsDelta *d, PsDelta *out) { ps_delta_norm(-ps_delta_us(d), out); }

void ps_delta_add(PsDelta *a, PsDelta *b, int32_t sign, PsDelta *out) {
    __int128 add = ps_delta_us(b);
    if (sign < 0) {
        add = -add;
    }
    ps_delta_norm(ps_delta_us(a) + add, out);
}

double ps_delta_total(PsDelta *d) { return (double)ps_delta_us(d) / 1000000.0; }

/* strftime — the CPython _wrap_strftime shape: the format walks directive
   by directive, the calendar codes delegate to libc strftime with a struct
   tm carrying correct tm_yday/tm_wday (glibc derives %U/%W/%A/%a/%c from
   them), and the six codes libc cannot answer — %f, %z, %Z, %G, %V, %u —
   compute here. Naive datetimes answer empty for %z/%Z, matching CPython.
   date.strftime is the same walk with the time fields zeroed — CPython
   zero-fills them identically. */

typedef struct {
    int64_t year;
    int64_t month;
    int64_t day;
    int64_t hour;
    int64_t minute;
    int64_t second;
    int64_t microsecond;
} PsStrftimeFields;

static void ps_iso_cal(int64_t ordinal, int64_t *iso_year, int64_t *iso_week) {
    /* ISO 8601: week 1 holds the year's first Thursday; equivalently the
       week whose Monday is nearest to January 4th. */
    int64_t y, jan4, jan4_wd, week1;
    int64_t yy, mm, dd;
    ps_ord_ymd(ordinal, &yy, &mm, &dd);
    y = yy;
    jan4 = ps_ymd_ord(y, 1, 4);
    jan4_wd = ((jan4 - 1) % 7) + 1;
    week1 = jan4 - (jan4_wd - 1);
    if (ordinal < week1) {
        y -= 1;
        jan4 = ps_ymd_ord(y, 1, 4);
        jan4_wd = ((jan4 - 1) % 7) + 1;
        week1 = jan4 - (jan4_wd - 1);
    } else {
        int64_t next_jan4 = ps_ymd_ord(y + 1, 1, 4);
        int64_t next_wd = ((next_jan4 - 1) % 7) + 1;
        int64_t next_week1 = next_jan4 - (next_wd - 1);
        if (ordinal >= next_week1) {
            y += 1;
            week1 = next_week1;
        }
    }
    *iso_year = y;
    *iso_week = (ordinal - week1) / 7 + 1;
}

static void ps_strftime_acc(char **buf, int64_t *len, int64_t *cap, const char *piece, int64_t n) {
    if (*len + n + 1 > *cap) {
        int64_t ncap = (*cap) * 2 + n + 64;
        char *nb = malloc((size_t)ncap);
        if (nb == NULL) {
            abort();
        }
        memcpy(nb, *buf, (size_t)*len);
        free(*buf);
        *buf = nb;
        *cap = ncap;
    }
    memcpy(*buf + *len, piece, (size_t)n);
    *len += n;
}

static void ps_strftime_walk(int64_t fmtn, const char *fmt, PsStrftimeFields *f, PsBuf *out) {
    struct tm tm;
    int64_t ordinal = ps_ymd_ord(f->year, f->month, f->day);
    int64_t isowd = ((ordinal - 1) % 7) + 1;
    int64_t cap = 128, len = 0, i = 0;
    char *buf = malloc((size_t)cap);
    if (buf == NULL) {
        abort();
    }
    memset(&tm, 0, sizeof tm);
    tm.tm_year = (int)(f->year - 1900);
    tm.tm_mon = (int)(f->month - 1);
    tm.tm_mday = (int)f->day;
    tm.tm_hour = (int)f->hour;
    tm.tm_min = (int)f->minute;
    tm.tm_sec = (int)f->second;
    tm.tm_yday = (int)(ordinal - ps_ymd_ord(f->year, 1, 1));
    tm.tm_wday = (int)(isowd % 7);
    tm.tm_isdst = -1;
    while (i < fmtn) {
        if (fmt[i] != '%') {
            int64_t start = i;
            while (i < fmtn && fmt[i] != '%') {
                i += 1;
            }
            ps_strftime_acc(&buf, &len, &cap, fmt + start, i - start);
            continue;
        }
        /* One directive: %, optional -/0/_ flags or E/O modifiers, then the
           conversion character. A trailing bare % passes to libc, which
           reproduces the oracle's platform behavior exactly. */
        int64_t start = i;
        char conv = '\0';
        i += 1;
        while (i < fmtn && (fmt[i] == '-' || fmt[i] == '0' || fmt[i] == '_' || fmt[i] == 'E' || fmt[i] == 'O')) {
            i += 1;
        }
        if (i < fmtn) {
            conv = fmt[i];
            i += 1;
        }
        int64_t dlen = i - start;
        if (conv == 'f' && dlen == 2) {
            char digits[7];
            ps_pad(digits, 6, f->microsecond);
            digits[6] = '\0';
            ps_strftime_acc(&buf, &len, &cap, digits, 6);
            continue;
        }
        if ((conv == 'z' || conv == 'Z') && dlen == 2) {
            /* Naive: empty, matching CPython. Aware offsets arrive with
               the timezone substrate. */
            continue;
        }
        if (conv == 'Y' && dlen == 2) {
            /* Python 3.13+ zero-pads the bare %Y to four digits regardless
               of the platform strftime — flagged spellings still delegate. */
            char digits[8];
            int64_t n = 0;
            int64_t v = f->year;
            char rev[12];
            int64_t rn = 0;
            while (v > 0) {
                rev[rn] = (char)('0' + v % 10);
                rn += 1;
                v /= 10;
            }
            while (rn < 4) {
                rev[rn] = '0';
                rn += 1;
            }
            while (rn > 0) {
                rn -= 1;
                digits[n] = rev[rn];
                n += 1;
            }
            ps_strftime_acc(&buf, &len, &cap, digits, n);
            continue;
        }
        if (dlen == 2 && (conv == 'G' || conv == 'V' || conv == 'u')) {
            int64_t iso_year, iso_week;
            char digits[8];
            int64_t n;
            ps_iso_cal(ordinal, &iso_year, &iso_week);
            if (conv == 'G') {
                /* The ISO year zero-pads to four digits exactly like %Y —
                   oracle-verified on 3.14. */
                int64_t v = iso_year;
                char rev[12];
                int64_t rn = 0;
                n = 0;
                while (v > 0) {
                    rev[rn] = (char)('0' + v % 10);
                    rn += 1;
                    v /= 10;
                }
                while (rn < 4) {
                    rev[rn] = '0';
                    rn += 1;
                }
                while (rn > 0) {
                    rn -= 1;
                    digits[n] = rev[rn];
                    n += 1;
                }
            } else if (conv == 'V') {
                ps_pad(digits, 2, iso_week);
                n = 2;
            } else {
                digits[0] = (char)('0' + isowd);
                n = 1;
            }
            ps_strftime_acc(&buf, &len, &cap, digits, n);
            continue;
        }
        {
            char piece[256];
            char directive[8];
            size_t wrote;
            if (dlen > 6) {
                free(buf);
                ps_raise_cstr(PS_VALUE, "strftime directive is too long");
            }
            memcpy(directive, fmt + start, (size_t)dlen);
            directive[dlen] = '\0';
            wrote = strftime(piece, sizeof piece, directive, &tm);
            ps_strftime_acc(&buf, &len, &cap, piece, (int64_t)wrote);
        }
    }
    ps_buf_copy(out, buf, len);
    free(buf);
}

void ps_dt_strftime(PsDateTime *d, int64_t fmtn, const char *fmt, PsBuf *out) {
    PsStrftimeFields f;
    f.year = d->year;
    f.month = d->month;
    f.day = d->day;
    f.hour = d->hour;
    f.minute = d->minute;
    f.second = d->second;
    f.microsecond = d->microsecond;
    ps_strftime_walk(fmtn, fmt, &f, out);
}

void ps_tod_strftime(PsTod *t, int64_t fmtn, const char *fmt, PsBuf *out) {
    /* time.strftime formats against the 1900-01-01 date, like CPython. */
    PsStrftimeFields f;
    f.year = 1900;
    f.month = 1;
    f.day = 1;
    f.hour = t->hour;
    f.minute = t->minute;
    f.second = t->second;
    f.microsecond = t->microsecond;
    ps_strftime_walk(fmtn, fmt, &f, out);
}

void ps_date_strftime(PsDate *d, int64_t fmtn, const char *fmt, PsBuf *out) {
    PsStrftimeFields f;
    f.year = d->year;
    f.month = d->month;
    f.day = d->day;
    f.hour = 0;
    f.minute = 0;
    f.second = 0;
    f.microsecond = 0;
    ps_strftime_walk(fmtn, fmt, &f, out);
}
